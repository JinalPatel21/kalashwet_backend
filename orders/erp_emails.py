"""Email the customer when a shop (ERP) order is booked.

The email says: your order number, the advance you paid, and an estimate for
each piece (photo, weight, purity, diamonds and the approximate price).
"""
import io
import logging
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from email.mime.image import MIMEImage
from urllib.parse import unquote

from django.conf import settings
from django.contrib.staticfiles import finders
from django.core.exceptions import ValidationError
from django.core.files.storage import default_storage
from django.core.mail import EmailMultiAlternatives, get_connection
from django.core.validators import validate_email
from django.template.loader import render_to_string
from django.utils import timezone

logger = logging.getLogger(__name__)

MAX_PHOTO_BYTES = 15 * 1024 * 1024
PHOTO_SIZE = (600, 600)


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


def _photo_jpeg(url):
    """Read an order photo saved under MEDIA_URL as a small JPEG.

    Some mail programs (Outlook) cannot show WebP, and full photos are heavy.
    """
    url = str(url or "").split("?", 1)[0]
    media_url = settings.MEDIA_URL or "/media/"
    if media_url not in url:
        return None
    name = unquote(url.split(media_url, 1)[1])
    try:
        from PIL import Image, ImageOps

        with default_storage.open(name, "rb") as handle:
            data = handle.read(MAX_PHOTO_BYTES + 1)
        if not data or len(data) > MAX_PHOTO_BYTES:
            return None
        photo = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGBA")
        photo.thumbnail(PHOTO_SIZE)
        flat = Image.new("RGB", photo.size, "white")
        flat.paste(photo, mask=photo.getchannel("A"))
        out = io.BytesIO()
        flat.save(out, "JPEG", quality=82)
        return out.getvalue()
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
    """The email on the order, else the one saved for a customer with the same phone."""
    meta = order.metadata or {}
    email = str(order.customer_email or (meta.get("customer") or {}).get("email") or "").strip()
    if email:
        return email
    phone = re.sub(r"\D", "", order.customer_phone or "")[-10:]
    if len(phone) != 10:
        return ""
    from crm.models import CustomerProfile
    from karigar.models import PartyAccount

    found = set()
    for profile in CustomerProfile.objects.active().filter(phone__endswith=phone).exclude(email=""):
        found.add(profile.email.strip().lower())
    for party in PartyAccount.objects.active().filter(phone__endswith=phone, party_type="CUSTOMER"):
        saved = (party.extra or {}).get("email") or ""
        if saved:
            found.add(str(saved).strip().lower())
    # Two different addresses for one phone: do not guess whose order this is.
    return found.pop() if len(found) == 1 else ""


def _estimate_from_specs(specs, purity):
    """Same sum as the Orders screen when no price was typed:
    gold (net weight) + diamonds + making, at today's rates."""
    from core.services.rates import get_rates_dict
    from core.services.settings import get_settings_data

    from .utils import _purity_rate

    rates = get_rates_dict()
    pricing = get_settings_data().get("pricing") or {}
    net = _num(specs.get("netWeightGrams"))
    gross = _num(specs.get("grossWeightGrams")) or net
    stone = str(specs.get("stonePreference") or "").upper()
    if "NATURAL" in stone:
        stone_rate = rates.get("naturalDiamondPerCarat")
    elif any(word in stone for word in ("CVD", "LAB", "HPHT")):
        stone_rate = rates.get("labGrownPerCarat")
    else:
        stone_rate = rates.get("moissanitePerCarat")
    return (net * _num(_purity_rate(purity, rates))
            + _num(specs.get("diamondCarats")) * _num(stone_rate)
            + gross * _num(pricing.get("quotationLabourRatePerGram")))


def _context(order):
    from core.services.settings import get_settings_data

    from .utils import advance_amount

    meta = order.metadata or {}
    totals = meta.get("totals") or {}
    specs = meta.get("specs") or {}
    company = get_settings_data().get("company") or {}

    financials = meta.get("financials") or {}
    purity = specs.get("purity") or order.purity or ""

    # Quotation orders list their pieces; the New order form keeps one piece in "specs".
    raw_items = [it for it in order.items or [] if isinstance(it, dict)]
    from_form = not raw_items
    if from_form:
        raw_items = [{
            **specs,
            "description": order.title,
            "category": specs.get("category") or meta.get("category"),
            "goldPurity": purity,
            "metalTone": specs.get("color"),
            "stoneType": specs.get("stonePreference"),
        }]

    pieces = []
    photos = []
    for index, raw in enumerate(raw_items):
        photo_url = raw.get("imageUrl") or raw.get("image") or raw.get("referenceImage") or ""
        if not photo_url and len(raw_items) == 1:
            photo_url = meta.get("image") or meta.get("referenceImage") or ""
        cid = ""
        data = _photo_jpeg(photo_url)
        if data:
            cid = f"order-photo-{index}"
            photos.append((cid, data))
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

    estimate = (_num(totals.get("finalAmount")) or _num(totals.get("grandTotal"))
                or _num(order.total_amount) or _num(financials.get("totalAmount")))
    if estimate <= 0:
        estimate = sum((_num(it.get("totalAmount")) for it in raw_items), Decimal(0))
    if estimate <= 0 and from_form:
        estimate = _estimate_from_specs(specs, purity)
    advance = _num(advance_amount(order))
    old_gold = _num(order.old_gold_adjustment)
    balance = max(Decimal(0), estimate - _num(order.paid_amount) - old_gold)
    later_paid = max(Decimal(0), _num(order.paid_amount) - advance)
    gst = _num(totals.get("gstAmount") or meta.get("gstAmount"))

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
        "payment_mode": financials.get("advancePaymentMode") or meta.get("paymentMode") or "",
        "old_gold": _rupees(old_gold) if old_gold > 0 else "",
        "later_paid": _rupees(later_paid) if later_paid > 0 else "",
        "balance": _rupees(balance) if estimate > 0 else "",
    }, photos


def send_order_booked_email(order):
    """Send the booking email. Returns (sent, message) and never raises."""
    try:
        recipient = order_recipient(order)
    except Exception:
        logger.exception("Could not look up the email for order %s.", order.order_number)
        recipient = ""
    if not recipient:
        return False, "No email sent: this customer has no email address."
    try:
        validate_email(recipient)
    except ValidationError:
        return False, f"No email sent: {recipient} is not a valid email address."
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

        logo_path = finders.find("orders/emails/kalashwet-logo.png")
        if logo_path:
            with open(logo_path, "rb") as logo_file:
                logo = MIMEImage(logo_file.read(), _subtype="png")
            logo.add_header("Content-ID", "<kalashwet-logo>")
            logo.add_header("Content-Disposition", "inline", filename="kalashwet-logo.png")
            message.attach(logo)
        for cid, data in photos:
            image = MIMEImage(data, _subtype="jpeg")
            image.add_header("Content-ID", f"<{cid}>")
            image.add_header("Content-Disposition", "inline", filename=f"{cid}.jpg")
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
