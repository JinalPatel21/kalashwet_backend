"""Email the customer when a shop (ERP) order is booked.

The email says: your order number, the advance you paid, and an estimate for
each piece (photo, weight, purity, diamonds and the approximate price).
"""
import logging
import mimetypes
from datetime import datetime
from decimal import Decimal, InvalidOperation
from email.mime.image import MIMEImage

from django.conf import settings
from django.contrib.staticfiles import finders
from django.core.files.storage import default_storage
from django.core.mail import EmailMultiAlternatives, get_connection
from django.template.loader import render_to_string
from django.utils import timezone

logger = logging.getLogger(__name__)

MAX_PHOTO_BYTES = 3 * 1024 * 1024


def _num(value):
    try:
        return Decimal(str(value if value not in (None, "") else 0))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(0)


def _rupees(value):
    amount = _num(value).quantize(Decimal("1"))
    # Indian grouping: 1,23,456
    sign = "-" if amount < 0 else ""
    digits = str(abs(int(amount)))
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        digits = ",".join(groups + [tail])
    return f"{sign}₹{digits}"


def _grams(value):
    amount = _num(value)
    return f"{amount.normalize():f} g" if amount > 0 else ""


def _pretty_date(raw):
    text = str(raw or "")[:10]
    try:
        return datetime.strptime(text, "%Y-%m-%d").strftime("%d %b %Y")
    except ValueError:
        return text


def _photo_bytes(url):
    """Read an order photo saved under MEDIA_URL so it can travel inside the email."""
    url = str(url or "")
    media_url = settings.MEDIA_URL or "/media/"
    if media_url in url:
        name = url.split(media_url, 1)[1]
    else:
        return None
    try:
        with default_storage.open(name, "rb") as handle:
            data = handle.read(MAX_PHOTO_BYTES + 1)
        return data if data and len(data) <= MAX_PHOTO_BYTES else None
    except Exception:
        logger.info("Order email: could not read photo %s", name)
        return None


def _connection():
    """Use the SMTP account saved in ERP Settings if there is one, else the server's own."""
    try:
        from core.services.settings import get_settings_data

        integrations = get_settings_data().get("integrations") or {}
    except Exception:
        integrations = {}
    if integrations.get("smtpHost") and integrations.get("smtpUser"):
        conn = get_connection(
            host=integrations.get("smtpHost"),
            port=int(integrations.get("smtpPort") or 587),
            username=integrations.get("smtpUser"),
            password=integrations.get("smtpPassword") or "",
            use_tls=bool(integrations.get("smtpUseTls", True)),
            timeout=15,
        )
        return conn, integrations.get("smtpFrom") or integrations.get("smtpUser")
    return get_connection(timeout=15), settings.DEFAULT_FROM_EMAIL


def order_recipient(order):
    meta = order.metadata or {}
    return (order.customer_email or (meta.get("customer") or {}).get("email") or "").strip()


def _context(order):
    from core.services.settings import get_settings_data

    meta = order.metadata or {}
    totals = meta.get("totals") or {}
    specs = meta.get("specs") or {}
    company = get_settings_data().get("company") or {}

    pieces = []
    photos = []
    for index, raw in enumerate(order.items or []):
        if not isinstance(raw, dict):
            continue
        photo_url = raw.get("imageUrl") or raw.get("image") or raw.get("referenceImage") or ""
        cid = ""
        data = _photo_bytes(photo_url)
        if data:
            cid = f"order-photo-{index}"
            photos.append((cid, data, mimetypes.guess_type(str(photo_url))[0] or "image/jpeg"))
        diamond_ct = _num(raw.get("diamondCarats"))
        diamond_pcs = int(_num(raw.get("diamondPieces")))
        pieces.append({
            "name": raw.get("description") or raw.get("category") or order.title or "Jewellery piece",
            "category": str(raw.get("category") or "").title(),
            "purity": raw.get("goldPurity") or specs.get("purity") or order.purity or "",
            "tone": raw.get("metalTone") or specs.get("color") or "",
            "gross": _grams(raw.get("grossWeightGrams")),
            "net": _grams(raw.get("netWeightGrams")),
            "diamonds": (f"{diamond_ct.normalize():f} ct" + (f" · {diamond_pcs} stones" if diamond_pcs else "")) if diamond_ct > 0 else "",
            "stone": raw.get("stoneType") or raw.get("quality") or specs.get("stonePreference") or "",
            "price": _rupees(raw.get("totalAmount")) if _num(raw.get("totalAmount")) > 0 else "",
            "photo_cid": cid,
        })

    estimate = _num(totals.get("finalAmount") or totals.get("grandTotal") or order.total_amount)
    if estimate <= 0:
        estimate = sum((_num(p.get("totalAmount")) for p in order.items or [] if isinstance(p, dict)), Decimal(0))
    advance = _num(order.paid_amount or meta.get("advancePaid"))
    balance = max(Decimal(0), estimate - advance)
    gst = _num(totals.get("gstAmount") or meta.get("gstAmount"))
    rate = _num(specs.get("goldRatePerGram"))

    customer = meta.get("customer") or {}
    return {
        "shop": company.get("displayName") or company.get("legalName") or "Kalashwet",
        "shop_phone": company.get("phone") or "",
        "shop_email": company.get("email") or "",
        "customer_name": order.customer_name or customer.get("name") or "",
        "order_number": order.order_number,
        "order_date": _pretty_date(order.order_date or timezone.localdate().isoformat()),
        "delivery_date": _pretty_date(meta.get("deliveryDate")),
        "pieces": pieces,
        "estimate": _rupees(estimate) if estimate > 0 else "",
        "gst": _rupees(gst) if gst > 0 else "",
        "advance": _rupees(advance),
        "advance_paid": advance > 0,
        "payment_mode": meta.get("paymentMode") or "",
        "balance": _rupees(balance) if estimate > 0 else "",
        "gold_rate": _rupees(rate) if rate > 0 else "",
        "notes": meta.get("notes") or "",
    }, photos


def send_order_booked_email(order, to=None):
    """Send the booking email. Returns (sent, message) and never raises."""
    recipient = (to or order_recipient(order)).strip()
    if not recipient:
        return False, "This customer has no email address."
    try:
        context, photos = _context(order)
        subject = f"Your order {order.order_number} is booked"
        if context["advance_paid"]:
            subject += f" · advance {context['advance']} received"
        connection, from_email = _connection()
        message = EmailMultiAlternatives(
            subject=subject,
            body=render_to_string("orders/emails/erp_order_booked.txt", context),
            from_email=from_email,
            to=[recipient],
            connection=connection,
        )
        message.attach_alternative(render_to_string("orders/emails/erp_order_booked.html", context), "text/html")
        message.mixed_subtype = "related"

        logo_path = finders.find("orders/emails/kalashwet-logo.png")
        if logo_path:
            with open(logo_path, "rb") as logo_file:
                logo = MIMEImage(logo_file.read(), _subtype="png")
            logo.add_header("Content-ID", "<kalashwet-logo>")
            logo.add_header("Content-Disposition", "inline", filename="kalashwet-logo.png")
            message.attach(logo)
        for cid, data, mime in photos:
            subtype = mime.split("/", 1)[1] if "/" in mime else "jpeg"
            image = MIMEImage(data, _subtype=subtype)
            image.add_header("Content-ID", f"<{cid}>")
            image.add_header("Content-Disposition", "inline", filename=f"{cid}.{subtype}")
            message.attach(image)

        message.send(fail_silently=False)
        _log(order, recipient, True)
        return True, f"Email sent to {recipient}."
    except Exception:
        logger.exception("Could not send booking email for order %s.", order.order_number)
        _log(order, recipient, False)
        return False, "The email could not be sent. Check the email settings and try again."


def _log(order, recipient, ok):
    """Keep a short record on the order of each booking email tried."""
    try:
        meta = dict(order.metadata or {})
        log = list(meta.get("emailLog") or [])[-9:]
        log.append({"type": "BOOKED", "to": recipient, "sent": ok, "at": timezone.now().isoformat()})
        meta["emailLog"] = log
        order.metadata = meta
        order.save(update_fields=["metadata", "updated_at"] if hasattr(order, "updated_at") else ["metadata"])
    except Exception:
        logger.exception("Could not record email log for order %s.", order.order_number)
