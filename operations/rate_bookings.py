"""Gold rate bookings with a supplier.

Book: grams at the rate of that moment (nothing enters stock).
Collect: several bookings of one supplier are received together as ONE
purchase bill: the gold enters the vault as one batch whose cost is the
exact sum of the bookings (average rate), the supplier's dues / khata get
the bill, and any payment made at collection is recorded with it.
"""
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.utils import timezone

from core.base import make_code
from operations.models import Supplier, SupplierRateBooking

TWO = Decimal("0.01")


def _dec(value, default="0"):
    try:
        return Decimal(str(value if value not in (None, "") else default))
    except Exception:  # noqa: BLE001
        return Decimal(default)


def serialize_booking(b):
    return {
        "id": str(b.pk),
        "bookingNumber": b.booking_number,
        "supplierId": str(b.supplier_id or ""),
        "supplierName": b.supplier_name,
        "metalType": b.metal_type,
        "purityPercentage": float(b.purity_percentage),
        "weightGrams": float(b.weight_grams),
        "ratePerGram": float(b.rate_per_gram),
        "amount": float(b.amount),
        "bookedAt": b.booked_at.isoformat(),
        "status": b.status,
        "purchaseId": str(b.purchase_id or ""),
        "purchaseNumber": b.purchase.receipt_number if b.purchase_id else "",
        "notes": b.notes,
    }


def list_bookings(status=None):
    qs = SupplierRateBooking.objects.active().select_related("purchase")
    if status:
        qs = qs.filter(status=status)
    return [serialize_booking(b) for b in qs[:500]]


def create_booking(data):
    supplier = Supplier.objects.active().filter(pk=int(data.get("supplierId"))).first() \
        if str(data.get("supplierId") or "").isdigit() else None
    if not supplier:
        raise ValueError("Choose the supplier you booked with.")
    grams = _dec(data.get("weightGrams"))
    rate = _dec(data.get("ratePerGram"))
    if grams <= 0:
        raise ValueError("Enter the grams booked.")
    if rate <= 0:
        raise ValueError("Enter the booked rate per gram.")
    booking = SupplierRateBooking.objects.create(
        booking_number=make_code("BHV"),
        supplier=supplier,
        supplier_name=supplier.name,
        metal_type=data.get("metalType") or "24K Fine Gold",
        purity_percentage=_dec(data.get("purityPercentage"), "99.9"),
        weight_grams=grams,
        rate_per_gram=rate,
        amount=(grams * rate).quantize(TWO, ROUND_HALF_UP),
        booked_at=timezone.now(),
        notes=data.get("notes") or "",
    )
    return serialize_booking(booking)


def cancel_booking(pk):
    booking = SupplierRateBooking.objects.active().filter(pk=pk).first() if str(pk).isdigit() else None
    if not booking:
        return None
    if booking.status != SupplierRateBooking.Status.BOOKED:
        raise ValueError("Only a booking not yet collected can be cancelled.")
    booking.status = SupplierRateBooking.Status.CANCELLED
    booking.save(update_fields=["status", "updated_at"])
    return serialize_booking(booking)


@transaction.atomic
def collect_bookings(data):
    from operations.services import create_operations_resource

    ids = [int(x) for x in (data.get("bookingIds") or []) if str(x).isdigit()]
    bookings = list(SupplierRateBooking.objects.active().select_for_update().filter(pk__in=ids))
    if not bookings or len(bookings) != len(set(ids)):
        raise ValueError("Choose the bookings you are collecting.")
    if any(b.status != SupplierRateBooking.Status.BOOKED for b in bookings):
        raise ValueError("Some of these bookings are already collected or cancelled.")
    suppliers = {b.supplier_id for b in bookings}
    if len(suppliers) != 1 or None in suppliers:
        raise ValueError("Collect bookings of one supplier at a time.")
    purities = {b.purity_percentage for b in bookings}
    if len(purities) != 1:
        raise ValueError("Bookings with different purity must be collected separately.")

    bookings.sort(key=lambda b: b.booked_at)
    grams = sum((b.weight_grams for b in bookings), Decimal("0"))
    value = sum((b.amount for b in bookings), Decimal("0"))
    avg_rate = (value / grams).quantize(TWO, ROUND_HALF_UP)
    gst_pct = _dec(data.get("gstPercent"))
    tax = (value * gst_pct / 100).quantize(TWO, ROUND_HALF_UP)
    total = value + tax
    paid = _dec(data.get("paidAmount"))
    if paid < 0 or paid > total:
        raise ValueError(f"Paid amount must be between 0 and the bill total ₹{total:,.2f}.")

    breakdown = " + ".join(
        f"{b.weight_grams:.3f} g @ ₹{b.rate_per_gram:,.0f} ({timezone.localtime(b.booked_at):%d-%b %H:%M})" for b in bookings
    )
    supplier = bookings[0].supplier
    receipt = create_operations_resource("purchases", {
        "supplierId": str(supplier.pk),
        "supplierInvoiceNumber": (data.get("supplierInvoiceNumber") or "").strip() or make_code("GRN"),
        "date": data.get("date") or timezone.localdate().isoformat(),
        "subtotal": str(value), "taxAmount": str(tax), "gstPercent": str(gst_pct),
        "total": str(total), "paidAmount": str(paid), "paymentMode": data.get("paymentMode") or "Cash",
        "notes": f"Rate bookings collected: {breakdown}",
        "lines": [{"category": "bullion", "item": {
            "batchNumber": (data.get("batchNumber") or "").strip() or make_code("GB"),
            "metalType": bookings[0].metal_type,
            "purityPercentage": str(bookings[0].purity_percentage),
            "weightGrams": str(grams),
            "ratePerGram": str(avg_rate),
            "totalPurchaseCost": str(value),
            "location": data.get("location") or "Main Strongroom Safe",
            "rateBookings": [b.booking_number for b in bookings],
        }}],
    })
    for b in bookings:
        b.status = SupplierRateBooking.Status.COLLECTED
        b.purchase_id = int(receipt["id"])
        b.save(update_fields=["status", "purchase", "updated_at"])
    # Show the booked rates in the supplier's passbook line.
    from karigar.models import PartyLedgerEntry
    PartyLedgerEntry.objects.filter(voucher_no=f"PUR-{receipt['receiptNumber']}-{receipt['id']}").update(
        description=f"Purchase bill {receipt['receiptNumber']}: {grams:.3f} g gold = {breakdown}"[:300]
    )
    return {"purchase": receipt, "bookings": [serialize_booking(b) for b in bookings],
            "weightGrams": float(grams), "averageRate": float(avg_rate), "value": float(value),
            "tax": float(tax), "total": float(total), "paid": float(paid)}
