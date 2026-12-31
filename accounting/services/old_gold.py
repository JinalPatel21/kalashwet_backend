from datetime import date
from decimal import Decimal
from time import time
from django.db import transaction

from accounting.models import OldGoldVoucher
from accounting.serializers import OldGoldVoucherSerializer
from core.base import make_code
from core.metals import GOLD, SILVER, norm_metal, ornament_purity_percent
from core.services.rates import get_rates_dict
from inventory.models import BullionStock
from karigar.models import PartyLedgerEntry
from orders.models import ManufacturingOrder


def n(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _metal_rate(metal):
    """Fine (24K / silver 999) rate per gram for the voucher's metal."""
    rates = get_rates_dict()
    return n(rates.get("silver")) if metal == SILVER else n(rates.get("gold24k"))


def _default_purity(metal):
    """Purity used when a line has none: the usual ornament purity from the masters."""
    return ornament_purity_percent(metal)


def summarize_vouchers(rows):
    silver_rows = [row for row in rows if row.get("metal") == SILVER]
    return {
        # Old silver is counted on its own so gold totals stay gold.
        "totalSilverFine": sum(n(row.get("summary", {}).get("totalFineGold")) for row in silver_rows),
        "totalSilverValuation": sum(n(row.get("summary", {}).get("totalValuationAmount")) for row in silver_rows),
        "silverVouchersCount": len(silver_rows),
        "totalVouchersCount": len(rows),
        "totalGrossWeight": sum(n(row.get("summary", {}).get("totalGrossWeight")) for row in rows),
        "totalNetWeight": sum(n(row.get("summary", {}).get("totalNetWeight")) for row in rows),
        "totalFineGold": sum(n(row.get("summary", {}).get("totalFineGold")) for row in rows if row.get("metal") != SILVER),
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
    metal = norm_metal(body.get("metal"), default=GOLD)
    is_silver = metal == SILVER
    rate = _metal_rate(metal)
    processed = []
    totals = {"gross": 0.0, "net": 0.0, "fine": 0.0, "valuation": 0.0}
    default_purity = _default_purity(metal)

    for index, item in enumerate(items, start=1):
        gross = n(item.get("grossWeightGrams"))
        deduction = n(item.get("dustStoneDeductionGrams"))
        net = max(0.0, gross - deduction)
        purity = n(item.get("purityPercent")) or default_purity
        fine_gold = round(net * purity / 100, 3)
        item_rate = n(item.get("ratePerGram")) or rate
        amount = n(item.get("totalAmount")) or round(fine_gold * item_rate, 2)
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
    number = f"{'OS' if is_silver else 'OG'}-KW-{date.today().year}-{count:04d}-{int(time()) % 1000:03d}"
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
        total_valuation_amount=Decimal(str(round(totals["valuation"], 2))),
        settlement_type=body.get("settlementType") or "ORDER_ADJUSTMENT",
        related_order_number=body.get("relatedOrderNumber") or "",
        stock_disposition=body.get("stockDisposition") or "ADD_TO_BULLION_VAULT",
        payment_mode=body.get("paymentMode") or "Cash",
        payment_ref=body.get("paymentRef") or "",
        notes=body.get("notes") or "",
        metal=metal,
    )
    if voucher.settlement_type == "CASH_PAYOUT" and str(body.get("partnerId") or "").strip() and totals["valuation"] > 0:
        from accounting.services.partners import record_partner_cashflow
        record_partner_cashflow(
            body.get("partnerId"), "POCKET_EXPENSE", Decimal(str(round(totals["valuation"], 2))),
            voucher.voucher_date,
            f"Old {'Silver' if is_silver else 'Gold'} payout {voucher.voucher_number} ({voucher.customer_name})",
            extra={"oldGoldVoucherId": str(voucher.pk), "paymentMode": voucher.payment_mode},
        )

    if voucher.stock_disposition == "ADD_TO_BULLION_VAULT" and totals["fine"] > 0:
        BullionStock.objects.create(
            batch_number=f"BATCH-{'OS' if is_silver else 'OG'}-{number[-4:]}",
            metal=metal,
            metal_type="Old Silver Scrap (999 Equivalent)" if is_silver else "24K Scrap Gold Meltdown (999.0 Equivalent)",
            weight_grams=Decimal(str(round(totals["fine"], 3))),
            fine_weight_grams=Decimal(str(round(totals["fine"], 3))),
            purity_percentage=Decimal("99.90"),
            rate_per_gram=Decimal(str(rate)),
            total_purchase_cost=Decimal(str(round(totals["valuation"], 2))),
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
            amount=Decimal(str(round(totals["valuation"], 2))),
            payment_mode=voucher.payment_mode,
            description=f"Old {'silver' if is_silver else 'gold'} exchange cash payout",
        )
    if voucher.settlement_type == "ORDER_ADJUSTMENT" and voucher.related_order_number:
        order = ManufacturingOrder.objects.active().filter(order_number=voucher.related_order_number).first()
        if order:
            adjustment = round(totals["valuation"], 2)
            order.old_gold_adjustment = Decimal(str(float(order.old_gold_adjustment) + adjustment))
            order.balance_due = Decimal(str(max(
                0.0,
                float(order.total_amount) - float(order.paid_amount) - float(order.old_gold_adjustment),
            )))
            order.save(update_fields=["old_gold_adjustment", "balance_due", "updated_at"])

    return OldGoldVoucherSerializer(voucher).data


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
    metals = {v.metal or GOLD for v in vouchers}
    if len(metals) > 1:
        raise ValueError("Send old gold and old silver to the refinery in separate batches.")
    metal = metals.pop() if metals else norm_metal(data.get("metal"), default=GOLD)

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
        metal=metal,
    )
    return RefiningBatchSerializer(batch).data


@transaction.atomic
def inward_refining_batch(batch_pk, body):
    from accounting.models import Expense, RefiningBatch
    from accounting.serializers import RefiningBatchSerializer
    from inventory.models import StockMovement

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

    # Retire the source unrefined Old Gold scrap bars so the refined bar
    # replaces them rather than double-counting vault weight & value.
    voucher_pks = [int(v) for v in (batch.source_voucher_ids or []) if str(v).isdigit()]
    if voucher_pks:
        voucher_nos = list(OldGoldVoucher.objects.active().filter(pk__in=voucher_pks).values_list("voucher_number", flat=True))
        if voucher_nos:
            src_bars = BullionStock.objects.active().select_for_update().filter(
                voucher_number__in=voucher_nos,
            ).exclude(status__in=("REFINED", "EXHAUSTED", "SOLD"))
            for bar in src_bars:
                prev_wt = Decimal(str(bar.weight_grams or 0))
                if prev_wt > 0:
                    StockMovement.objects.create(
                        category="bullion",
                        item_id=str(bar.pk),
                        sku_or_lot=bar.batch_number,
                        movement_type="REFINING_OUT",
                        weight_delta=-prev_wt,
                        reference_number=batch.batch_number,
                        note=f"Sent to refining batch {batch.batch_number}",
                    )
                bar.extra = {**(bar.extra or {}), "refinedIntoBatch": batch.batch_number, "weightBeforeRefining": float(prev_wt)}
                bar.weight_grams = Decimal("0.000")
                bar.fine_weight_grams = Decimal("0.000")
                bar.status = "REFINED"
                bar.save(update_fields=["weight_grams", "fine_weight_grams", "status", "extra", "updated_at"])

    metal = batch.metal or GOLD
    rate = _metal_rate(metal)
    bullion_no = data.get("bullionBatchNumber") or f"REFINED-{batch.batch_number}"
    refined_bar = BullionStock.objects.create(
        batch_number=bullion_no,
        metal=metal,
        metal_type="999 Fine Silver Bar (refined)" if metal == SILVER else "24K Fine Gold Bar (999.0)",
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
    StockMovement.objects.create(
        category="bullion",
        item_id=str(refined_bar.pk),
        sku_or_lot=refined_bar.batch_number,
        movement_type="REFINING_INWARD",
        weight_delta=returned_fine,
        reference_number=batch.batch_number,
        note=f"Recovered from refining batch {batch.batch_number}",
    )
    if charges > 0:
        exp_date_str = str(data.get("expenseDate") or data.get("date") or batch.batch_date or date.today().isoformat())[:10]
        try:
            exp_dt = date.fromisoformat(exp_date_str)
        except ValueError:
            exp_dt = date.today()
        Expense.objects.create(
            title=f"Refinery & Assay Charges - {batch.batch_number}",
            category="Misc",
            amount=charges,
            expense_date=exp_dt,
            payment_mode=data.get("paymentMode") or "Cash",
            paid_to=batch.refinery_name,
            notes=f"Refining charges for {returned_fine}g fine {'silver' if metal == SILVER else 'gold'} recovery",
        )

    batch.returned_fine_grams = returned_fine
    batch.assay_purity_pct = assay_pct
    batch.melting_loss_grams = melting_loss
    batch.refining_charges = charges
    batch.bullion_batch_number = bullion_no
    batch.status = "INWARDED"
    batch.save()
    return RefiningBatchSerializer(batch).data
