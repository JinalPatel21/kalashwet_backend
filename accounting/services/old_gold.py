from datetime import date
from decimal import Decimal
from time import time
from django.db import transaction

from accounting.models import OldGoldVoucher
from accounting.serializers import OldGoldVoucherSerializer
from core.base import make_code
from core.services.rates import get_rates_dict
from inventory.models import BullionStock
from karigar.models import PartyLedgerEntry
from orders.models import ManufacturingOrder


def n(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def summarize_vouchers(rows):
    return {
        "totalVouchersCount": len(rows),
        "totalGrossWeight": sum(n(row.get("summary", {}).get("totalGrossWeight")) for row in rows),
        "totalNetWeight": sum(n(row.get("summary", {}).get("totalNetWeight")) for row in rows),
        "totalFineGold": sum(n(row.get("summary", {}).get("totalFineGold")) for row in rows),
        "totalValuation": sum(n(row.get("summary", {}).get("totalValuationAmount")) for row in rows),
        "totalCashPaidOut": sum(
            n(row.get("summary", {}).get("totalValuationAmount"))
            for row in rows if row.get("settlementType") == "CASH_PAYOUT"
        ),
        "totalOrderAdjusted": sum(
            n(row.get("summary", {}).get("totalValuationAmount"))
            for row in rows if row.get("settlementType") == "ORDER_ADJUSTMENT"
        ),
    }


@transaction.atomic
def create_old_gold_voucher(body):
    items = body.get("items") or []
    rate = n(get_rates_dict().get("gold24k"))
    processed = []
    totals = {"gross": 0.0, "net": 0.0, "fine": 0.0, "valuation": 0.0}

    for index, item in enumerate(items, start=1):
        gross = n(item.get("grossWeightGrams"))
        deduction = n(item.get("dustStoneDeductionGrams"))
        net = max(0.0, gross - deduction)
        purity = n(item.get("purityPercent")) or 91.6
        fine_gold = round(net * purity / 100, 3)
        item_rate = n(item.get("ratePerGram")) or rate
        amount = n(item.get("totalAmount")) or round(fine_gold * item_rate)
        processed.append({
            **dict(item),
            "id": item.get("id") or f"og-item-{index}",
            "grossWeightGrams": gross,
            "dustStoneDeductionGrams": deduction,
            "netWeightGrams": net,
            "purityPercent": purity,
            "fineGold24kEquivalentGrams": fine_gold,
            "ratePerGram": item_rate,
            "totalAmount": amount,
        })
        totals["gross"] += gross
        totals["net"] += net
        totals["fine"] += fine_gold
        totals["valuation"] += amount

    count = OldGoldVoucher.objects.count() + 101
    number = f"OG-KW-{date.today().year}-{count:04d}-{int(time()) % 1000:03d}"
    customer = body.get("customer") or {}

    voucher = OldGoldVoucher.objects.create(
        voucher_number=number,
        voucher_date=body.get("date") or date.today().isoformat(),
        customer_name=customer.get("name") or "Walk-in Client",
        customer_phone=customer.get("phone") or "",
        customer_city=customer.get("city") or "India",
        customer_address=customer.get("address") or "",
        items=processed,
        total_gross_weight=Decimal(str(round(totals["gross"], 3))),
        total_net_weight=Decimal(str(round(totals["net"], 3))),
        total_fine_gold=Decimal(str(round(totals["fine"], 3))),
        total_valuation_amount=Decimal(str(round(totals["valuation"]))),
        settlement_type=body.get("settlementType") or "ORDER_ADJUSTMENT",
        related_order_number=body.get("relatedOrderNumber") or "",
        stock_disposition=body.get("stockDisposition") or "ADD_TO_BULLION_VAULT",
        payment_mode=body.get("paymentMode") or "Cash",
        payment_ref=body.get("paymentRef") or "",
        notes=body.get("notes") or "",
    )

    if voucher.stock_disposition == "ADD_TO_BULLION_VAULT" and totals["fine"] > 0:
        BullionStock.objects.create(
            batch_number=f"BATCH-OG-{number[-4:]}",
            metal_type="24K Scrap Gold Meltdown (999.0 Equivalent)",
            weight_grams=Decimal(str(round(totals["fine"], 3))),
            fine_weight_grams=Decimal(str(round(totals["fine"], 3))),
            purity_percentage=Decimal("99.90"),
            rate_per_gram=Decimal(str(rate)),
            total_purchase_cost=Decimal(str(round(totals["valuation"]))),
            entry_type="OLD_GOLD_EXCHANGE",
            supplier_name=voucher.customer_name,
            voucher_number=number,
            location="Main Safe Vault (Scrap Meltdown Locker)",
        )
    if voucher.settlement_type == "CASH_PAYOUT" and totals["valuation"] > 0:
        PartyLedgerEntry.objects.create(
            voucher_no=number,
            entry_date=voucher.voucher_date,
            party_type="CUSTOMER",
            party_name=voucher.customer_name,
            category="OLD_GOLD_CASH_PAYOUT",
            transaction_type="DEBIT",
            amount=Decimal(str(round(totals["valuation"]))),
            payment_mode=voucher.payment_mode,
            description="Old gold exchange cash payout",
        )
    if voucher.settlement_type == "ORDER_ADJUSTMENT" and voucher.related_order_number:
        order = ManufacturingOrder.objects.active().filter(order_number=voucher.related_order_number).first()
        if order:
            adjustment = round(totals["valuation"])
            order.old_gold_adjustment = Decimal(str(float(order.old_gold_adjustment) + adjustment))
            order.balance_due = Decimal(str(max(
                0.0,
                float(order.total_amount) - float(order.paid_amount) - float(order.old_gold_adjustment),
            )))
            order.save(update_fields=["old_gold_adjustment", "balance_due", "updated_at"])

    return OldGoldVoucherSerializer(voucher).data


@transaction.atomic
def create_refining_batch(body):
    from accounting.models import RefiningBatch
    from accounting.serializers import RefiningBatchSerializer

    data = dict(body or {})
    voucher_ids = [str(v) for v in (data.get("sourceVoucherIds") or []) if str(v).strip()]
    vouchers = list(OldGoldVoucher.objects.active().filter(pk__in=[int(v) for v in voucher_ids if v.isdigit()])) if voucher_ids else []

    dust_g = n(data.get("workshopDustGrams"))
    gross_in = n(data.get("grossInputGrams")) or (sum(float(v.total_net_weight) for v in vouchers) + dust_g)
    expected_fine = n(data.get("expectedFineGrams")) or (sum(float(v.total_fine_gold) for v in vouchers) + round(dust_g * 0.75, 3))
    returned_fine = n(data.get("returnedFineGrams"))
    melting_loss = n(data.get("meltingLossGrams"))
    if returned_fine > 0 and melting_loss == 0:
        melting_loss = max(0.0, round(expected_fine - returned_fine, 3))

    batch = RefiningBatch.objects.create(
        batch_number=data.get("batchNumber") or make_code("REF"),
        batch_date=data.get("batchDate") or date.today().isoformat(),
        refinery_name=data.get("refineryName") or "Internal Tunch & Refinery",
        source_voucher_ids=voucher_ids,
        workshop_dust_grams=Decimal(str(round(dust_g, 3))),
        gross_input_grams=Decimal(str(round(gross_in, 3))),
        expected_fine_grams=Decimal(str(round(expected_fine, 3))),
        returned_fine_grams=Decimal(str(round(returned_fine, 3))),
        assay_purity_pct=Decimal(str(round(n(data.get("assayPurityPct")) or 99.9, 2))),
        melting_loss_grams=Decimal(str(round(melting_loss, 3))),
        refining_charges=Decimal(str(round(n(data.get("refiningCharges")), 2))),
        status="ASSAYED" if returned_fine > 0 else "AT_REFINERY",
        notes=data.get("notes") or "",
    )
    return RefiningBatchSerializer(batch).data


@transaction.atomic
def inward_refining_batch(batch_pk, body):
    from accounting.models import Expense, RefiningBatch
    from accounting.serializers import RefiningBatchSerializer

    batch = RefiningBatch.objects.active().select_for_update().filter(pk=int(batch_pk)).first() if str(batch_pk).isdigit() else None
    if not batch:
        return None
    if batch.status == "INWARDED":
        raise ValueError("This refining batch has already been inwarded into Bullion Vault.")

    data = dict(body or {})
    returned_fine = Decimal(str(round(n(data.get("returnedFineGrams")) or float(batch.returned_fine_grams) or float(batch.expected_fine_grams), 3)))
    if returned_fine <= 0:
        raise ValueError("Returned fine gold weight must be greater than zero.")
    assay_pct = Decimal(str(round(n(data.get("assayPurityPct")) or float(batch.assay_purity_pct) or 99.9, 2)))
    charges = Decimal(str(round(n(data.get("refiningCharges")) or float(batch.refining_charges), 2)))
    melting_loss = max(Decimal("0.000"), batch.expected_fine_grams - returned_fine)

    rate = n(get_rates_dict().get("gold24k"))
    bullion_no = data.get("bullionBatchNumber") or f"REFINED-{batch.batch_number}"
    BullionStock.objects.create(
        batch_number=bullion_no,
        metal_type="24K Fine Gold Bar (999.0)",
        purity_percentage=assay_pct,
        weight_grams=returned_fine,
        fine_weight_grams=returned_fine,
        rate_per_gram=Decimal(str(round(rate, 2))),
        total_purchase_cost=(returned_fine * Decimal(str(round(rate, 2)))).quantize(Decimal("0.01")),
        entry_type="SCRAP_RECYCLED",
        supplier_name=batch.refinery_name,
        voucher_number=batch.batch_number,
        location=data.get("location") or "Main Safe Vault",
    )
    if charges > 0:
        Expense.objects.create(
            title=f"Refinery & Assay Charges - {batch.batch_number}",
            category="Misc",
            amount=charges,
            expense_date=date.today(),
            payment_mode=data.get("paymentMode") or "Cash",
            paid_to=batch.refinery_name,
            notes=f"Refining charges for {returned_fine}g fine gold recovery",
        )

    batch.returned_fine_grams = returned_fine
    batch.assay_purity_pct = assay_pct
    batch.melting_loss_grams = melting_loss
    batch.refining_charges = charges
    batch.bullion_batch_number = bullion_no
    batch.status = "INWARDED"
    batch.save()
    return RefiningBatchSerializer(batch).data


@transaction.atomic
def reverse_voucher(voucher_id):
    voucher = OldGoldVoucher.objects.active().filter(pk=int(voucher_id)).first() if str(voucher_id).isdigit() else None
    if voucher is None:
        return None
    voucher.is_active = False
    voucher.save(update_fields=["is_active", "updated_at"])

    BullionStock.objects.active().filter(voucher_number=voucher.voucher_number).update(is_active=False)
    PartyLedgerEntry.objects.active().filter(voucher_no=voucher.voucher_number).update(is_active=False)

    if voucher.related_order_number:
        order = ManufacturingOrder.objects.active().filter(order_number=voucher.related_order_number).first()
        if order:
            order.old_gold_adjustment = Decimal(str(max(0.0, float(order.old_gold_adjustment) - float(voucher.total_valuation_amount))))
            order.balance_due = Decimal(str(max(
                0.0,
                float(order.total_amount) - float(order.paid_amount) - float(order.old_gold_adjustment),
            )))
            order.save(update_fields=["old_gold_adjustment", "balance_due", "updated_at"])

    return OldGoldVoucherSerializer(voucher).data


@transaction.atomic
def create_refining_batch(body):
    from accounting.models import RefiningBatch
    from accounting.serializers import RefiningBatchSerializer

    data = dict(body or {})
    voucher_ids = [str(v) for v in (data.get("sourceVoucherIds") or []) if str(v).strip()]
    vouchers = list(OldGoldVoucher.objects.active().filter(pk__in=[int(v) for v in voucher_ids if v.isdigit()])) if voucher_ids else []

    dust_g = n(data.get("workshopDustGrams"))
    gross_in = n(data.get("grossInputGrams")) or (sum(float(v.total_net_weight) for v in vouchers) + dust_g)
    expected_fine = n(data.get("expectedFineGrams")) or (sum(float(v.total_fine_gold) for v in vouchers) + round(dust_g * 0.75, 3))
    returned_fine = n(data.get("returnedFineGrams"))
    melting_loss = n(data.get("meltingLossGrams"))
    if returned_fine > 0 and melting_loss == 0:
        melting_loss = max(0.0, round(expected_fine - returned_fine, 3))

    batch = RefiningBatch.objects.create(
        batch_number=data.get("batchNumber") or make_code("REF"),
        batch_date=data.get("batchDate") or date.today().isoformat(),
        refinery_name=data.get("refineryName") or "Internal Tunch & Refinery",
        source_voucher_ids=voucher_ids,
        workshop_dust_grams=Decimal(str(round(dust_g, 3))),
        gross_input_grams=Decimal(str(round(gross_in, 3))),
        expected_fine_grams=Decimal(str(round(expected_fine, 3))),
        returned_fine_grams=Decimal(str(round(returned_fine, 3))),
        assay_purity_pct=Decimal(str(round(n(data.get("assayPurityPct")) or 99.9, 2))),
        melting_loss_grams=Decimal(str(round(melting_loss, 3))),
        refining_charges=Decimal(str(round(n(data.get("refiningCharges")), 2))),
        status="ASSAYED" if returned_fine > 0 else "AT_REFINERY",
        notes=data.get("notes") or "",
    )
    return RefiningBatchSerializer(batch).data


@transaction.atomic
def inward_refining_batch(batch_pk, body):
    from accounting.models import Expense, RefiningBatch
    from accounting.serializers import RefiningBatchSerializer

    batch = RefiningBatch.objects.active().select_for_update().filter(pk=int(batch_pk)).first() if str(batch_pk).isdigit() else None
    if not batch:
        return None
    if batch.status == "INWARDED":
        raise ValueError("This refining batch has already been inwarded into Bullion Vault.")

    data = dict(body or {})
    returned_fine = Decimal(str(round(n(data.get("returnedFineGrams")) or float(batch.returned_fine_grams) or float(batch.expected_fine_grams), 3)))
    if returned_fine <= 0:
        raise ValueError("Returned fine gold weight must be greater than zero.")
    assay_pct = Decimal(str(round(n(data.get("assayPurityPct")) or float(batch.assay_purity_pct) or 99.9, 2)))
    charges = Decimal(str(round(n(data.get("refiningCharges")) or float(batch.refining_charges), 2)))
    melting_loss = max(Decimal("0.000"), batch.expected_fine_grams - returned_fine)

    rate = n(get_rates_dict().get("gold24k"))
    bullion_no = data.get("bullionBatchNumber") or f"REFINED-{batch.batch_number}"
    BullionStock.objects.create(
        batch_number=bullion_no,
        metal_type="24K Fine Gold Bar (999.0)",
        purity_percentage=assay_pct,
        weight_grams=returned_fine,
        fine_weight_grams=returned_fine,
        rate_per_gram=Decimal(str(round(rate, 2))),
        total_purchase_cost=(returned_fine * Decimal(str(round(rate, 2)))).quantize(Decimal("0.01")),
        entry_type="SCRAP_RECYCLED",
        supplier_name=batch.refinery_name,
        voucher_number=batch.batch_number,
        location=data.get("location") or "Main Safe Vault",
    )
    if charges > 0:
        Expense.objects.create(
            title=f"Refinery & Assay Charges - {batch.batch_number}",
            category="Misc",
            amount=charges,
            expense_date=date.today(),
            payment_mode=data.get("paymentMode") or "Cash",
            paid_to=batch.refinery_name,
            notes=f"Refining charges for {returned_fine}g fine gold recovery",
        )

    batch.returned_fine_grams = returned_fine
    batch.assay_purity_pct = assay_pct
    batch.melting_loss_grams = melting_loss
    batch.refining_charges = charges
    batch.bullion_batch_number = bullion_no
    batch.status = "INWARDED"
    batch.save()
    return RefiningBatchSerializer(batch).data
