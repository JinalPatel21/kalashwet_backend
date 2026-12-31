from datetime import date
from decimal import Decimal
from django.db import transaction
from rest_framework import serializers

from billing.models import Quotation, TaxInvoice
from core.base import make_code


def _num(val):
    try:
        return float(val or 0)
    except (TypeError, ValueError):
        return 0.0


class TaxInvoiceSerializer(serializers.ModelSerializer):
    invoiceNumber = serializers.CharField(source="invoice_number", required=False, allow_blank=True)
    orderId = serializers.SerializerMethodField()
    orderNumber = serializers.CharField(source="order_number", required=False, allow_blank=True)
    customerName = serializers.CharField(source="customer_name", required=False, allow_blank=True)
    customerPhone = serializers.CharField(source="customer_phone", required=False, allow_blank=True)
    customerGstin = serializers.CharField(source="customer_gstin", required=False, allow_blank=True)
    date = serializers.CharField(source="invoice_date", required=False, allow_blank=True)
    taxableAmount = serializers.DecimalField(source="taxable_amount", max_digits=14, decimal_places=2, required=False)
    gstRate = serializers.DecimalField(source="gst_rate", max_digits=5, decimal_places=2, required=False)
    gstAmount = serializers.DecimalField(source="gst_amount", max_digits=14, decimal_places=2, required=False)
    totalAmount = serializers.DecimalField(source="total_amount", max_digits=14, decimal_places=2, required=False)
    paidAmount = serializers.DecimalField(source="paid_amount", max_digits=14, decimal_places=2, required=False)
    refundedAmount = serializers.DecimalField(source="refunded_amount", max_digits=14, decimal_places=2, required=False)
    paymentStatus = serializers.CharField(source="payment_status", required=False)
    shipmentStatus = serializers.CharField(source="shipment_status", required=False, allow_blank=True)
    trackingNumber = serializers.CharField(source="tracking_number", required=False, allow_blank=True)
    shippedAt = serializers.CharField(source="shipped_at", required=False, allow_blank=True)
    deliveryDate = serializers.CharField(source="delivery_date", required=False, allow_blank=True)
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)

    class Meta:
        model = TaxInvoice
        fields = [
            "id", "invoiceNumber", "orderId", "orderNumber", "customerName", "customerPhone",
            "customerGstin", "date", "subtotal", "taxableAmount", "gstRate", "gstAmount",
            "totalAmount", "paidAmount", "refundedAmount", "status", "paymentStatus",
            "shipmentStatus", "trackingNumber", "courier", "shippedAt", "deliveryDate",
            "items", "payments", "refunds", "returns", "createdAt",
        ]

    def get_orderId(self, obj):
        return str(obj.order_id) if obj.order_id else None

    def to_internal_value(self, data):
        raw = dict(data.items()) if hasattr(data, "items") else dict(data)
        raw.pop("id", None)
        if "grandTotal" in raw and "totalAmount" not in raw:
            raw["totalAmount"] = raw["grandTotal"]
        if "finalAmount" in raw and "totalAmount" not in raw:
            raw["totalAmount"] = raw["finalAmount"]
        if "billNo" in raw and "invoiceNumber" not in raw:
            raw["invoiceNumber"] = raw["billNo"]
        if "advancePaid" in raw and "paidAmount" not in raw:
            raw["paidAmount"] = raw["advancePaid"]
        if "invoiceDate" in raw and "date" not in raw:
            raw["date"] = raw["invoiceDate"]
        if isinstance(raw.get("customer"), dict):
            cust = raw["customer"]
            if cust.get("name") and "customerName" not in raw:
                raw["customerName"] = cust["name"]
            if cust.get("phone") and "customerPhone" not in raw:
                raw["customerPhone"] = cust["phone"]
            if cust.get("gstin") and "customerGstin" not in raw:
                raw["customerGstin"] = "" if cust["gstin"] == "URP" else cust["gstin"]

        tax_meta = self._server_totals(raw)

        if "totalAmount" in raw or not self.partial:
            total = _num(raw.get("totalAmount", 0))
            if total < 0:
                raise serializers.ValidationError({"totalAmount": "Invoice total cannot be negative."})
            raw["totalAmount"] = Decimal(str(total))
        if "paidAmount" in raw:
            raw["paidAmount"] = Decimal(str(max(0.0, _num(raw.get("paidAmount", 0)))))

        order_id = raw.pop("orderId", None)
        nested_meta = raw.pop("metadata", None)
        known = set(self.Meta.fields) - {"id", "orderId", "createdAt"}
        metadata = {k: v for k, v in raw.items() if k not in known}
        if isinstance(nested_meta, dict):
            metadata = {**metadata, **nested_meta}
        if tax_meta:
            metadata = {**metadata, **tax_meta}
        validated = super().to_internal_value({k: v for k, v in raw.items() if k in known})
        if order_id and str(order_id).isdigit():
            from orders.models import ManufacturingOrder
            order = ManufacturingOrder.objects.active().filter(pk=int(order_id)).first()
            if order:
                validated["order"] = order
        if metadata:
            validated["metadata"] = metadata
        return validated

    def _server_totals(self, raw):
        """Fill invoice totals on the server; returns GST metadata to store.

        * Line items priced by weight/rate (the ERP billing desk), or items
          with no total sent: compute taxable, GST and total from the items
          and other charges, ignoring any client-sent totals.
        * A GST-inclusive total sent without a split (e.g. a web order):
          derive the taxable value and GST from it.
        Mutates `raw` in place.
        """
        from billing import totals as T

        cent = Decimal("0.01")
        items = raw.get("items")
        has_items = isinstance(items, list) and any(isinstance(i, dict) for i in items)
        rate = raw.get("gstRate") if raw.get("gstRate") not in (None, "") else T.default_gst_rate()

        priced = has_items and any(
            isinstance(i, dict) and any(i.get(k) not in (None, "") for k in T.COMPONENT_KEYS) for i in items
        )
        if has_items and (priced or "totalAmount" not in raw):
            # Itemised invoice: the server's figures win over any client total.
            # On partial updates, inherit tax/supply settings from existing invoice when omitted.
            inst_meta = dict(getattr(self.instance, "metadata", None) or {}) if self.instance else {}
            calc_input = {
                "items": items,
                "otherCharges": raw.get("otherCharges") if "otherCharges" in raw else inst_meta.get("otherCharges", []),
                "invoiceType": raw.get("invoiceType") if "invoiceType" in raw else inst_meta.get("invoiceType", ""),
                "applyGst": raw.get("applyGst") if "applyGst" in raw else inst_meta.get("applyGst"),
                "supplyType": raw.get("supplyType") if "supplyType" in raw else inst_meta.get("supplyType", ""),
                "placeOfSupply": raw.get("placeOfSupply") if "placeOfSupply" in raw else inst_meta.get("placeOfSupply", ""),
            }
            if rate in (None, "") and self.instance is not None:
                rate = self.instance.gst_rate
            for key in ("grandTotal", "finalAmount", "taxableAmount", "gstAmount", "subtotal"):
                raw.pop(key, None)
            result = T.compute_from_items(calc_input, rate, T.home_state_code())
            line_totals = iter(result["line_totals"])
            raw["items"] = [
                {**item, "totalAmount": float(next(line_totals))} if isinstance(item, dict) else item
                for item in items
            ]
            raw["subtotal"] = result["taxable"].quantize(cent)
            raw["taxableAmount"] = result["taxable"].quantize(cent)
            raw["gstAmount"] = result["gst"].quantize(cent)
            raw["gstRate"] = result["gst_rate"].quantize(cent)
            raw["totalAmount"] = result["total"].quantize(cent)
            return T.apply_tax_metadata({}, result)

        if "totalAmount" in raw and not self.partial and "taxableAmount" not in raw and "gstAmount" not in raw:
            if T.is_zero_tax(raw):
                total = T.dec(raw["totalAmount"])
                raw.setdefault("subtotal", total)
                raw["taxableAmount"], raw["gstAmount"], raw["gstRate"] = total, Decimal("0"), Decimal("0")
                return {}
            result = T.split_inclusive_total(raw["totalAmount"], rate, T.is_inter_state(raw, T.home_state_code()))
            raw.setdefault("subtotal", result["taxable"])
            raw["taxableAmount"] = result["taxable"]
            raw["gstAmount"] = result["gst"].quantize(cent)
            raw["gstRate"] = result["gst_rate"].quantize(cent)
            return T.apply_tax_metadata({}, result)
        return {}

    def create(self, validated_data):
        # Compliance checks first: they need no database and must reject the
        # invoice before a serial number is consumed.
        self._check_compliance(validated_data)
        with transaction.atomic():
            return self._create_invoice(validated_data)

    @staticmethod
    def _check_compliance(validated_data):
        from billing import posting

        meta = dict(validated_data.get("metadata") or {})
        total = float(validated_data.get("total_amount") or 0)
        paid = float(validated_data.get("paid_amount") or 0)
        if posting.is_split(meta):
            rows = posting.clean_splits(meta.get("paymentSplits"))
            if not rows:
                raise serializers.ValidationError({"paymentSplits": "Add at least one payment row (mode and amount)."})
            meta["paymentSplits"] = posting.splits_for_storage(rows)
            validated_data["metadata"] = meta
        from core.services.settings import tax_amount

        # Only the cash part counts toward the cash limit (a split bill can mix cash and bank).
        cash_limit = tax_amount("cashReceiptLimit")
        if cash_limit > 0 and posting.cash_in_payment(meta, paid) >= cash_limit:
            raise serializers.ValidationError({
                "paidAmount": f"Income Tax Section 269ST: cash of Rs.{cash_limit:,.0f} or more on a single bill is not allowed."
            })
        gstin = (validated_data.get("customer_gstin") or "").strip()
        cust_pan = str(meta.get("customerPan") or (meta.get("customer") or {}).get("panNumber") or "").strip()
        pan_limit = tax_amount("panRequiredAbove")
        if pan_limit > 0 and total >= pan_limit and not gstin and not cust_pan and meta.get("enforcePmlaPan"):
            raise serializers.ValidationError({
                "customerPan": f"PMLA KYC: customer PAN or GSTIN is needed for bills of Rs.{pan_limit:,.0f} or more."
            })

    def _create_invoice(self, validated_data):
        from core.services.sequences import next_invoice_number
        from crm.models import CustomerProfile, CustomerRateBooking, LoyaltyTransaction, SchemeEnrollment

        meta = dict(validated_data.get("metadata") or {})
        total = float(validated_data.get("total_amount") or 0)
        paid = float(validated_data.get("paid_amount") or 0)

        cust_pan = str(meta.get("customerPan") or (meta.get("customer") or {}).get("panNumber") or "").strip()

        # The next GST serial, unless the user typed their own bill number.
        # An order number is never used as a bill number (it would break the GST series).
        custom_no = str(validated_data.get("invoice_number") or "").strip()
        if custom_no:
            from orders.models import ManufacturingOrder

            if custom_no.upper() == str(validated_data.get("order_number") or "").strip().upper() or                     ManufacturingOrder.objects.filter(order_number__iexact=custom_no).exists():
                custom_no = ""
        if custom_no:
            if TaxInvoice.objects.filter(invoice_number__iexact=custom_no).exists():
                raise serializers.ValidationError({"invoiceNumber": f"Invoice number '{custom_no}' already exists."})
            validated_data["invoice_number"] = custom_no
        else:
            validated_data["invoice_number"] = next_invoice_number()
        validated_data.setdefault("invoice_date", date.today().isoformat())
        computed_status = "PAID" if total > 0 and paid >= total else ("PARTIAL" if paid > 0 else "UNPAID")
        validated_data.setdefault("payment_status", computed_status)
        validated_data.setdefault("status", validated_data["payment_status"])
        invoice = super().create(validated_data)
        typed_paid = Decimal(str(paid))

        crm_id = meta.get("crmCustomerId")
        applied_credits = Decimal("0.00")
        if crm_id and str(crm_id).isdigit():
            customer = CustomerProfile.objects.active().filter(pk=int(crm_id)).first()
            if customer:
                earned_pts = max(0, int(total // 100))
                wallet_used = Decimal(str(max(0.0, float(meta.get("walletApplied") or 0))))
                if wallet_used > 0 and customer.wallet_balance >= wallet_used:
                    customer.wallet_balance -= wallet_used
                    applied_credits += wallet_used
                    LoyaltyTransaction.objects.create(
                        customer=customer,
                        tx_type="WALLET_DEBIT",
                        points_delta=0,
                        amount_delta=-wallet_used,
                        tx_date=invoice.invoice_date,
                        reference=invoice.invoice_number,
                        notes=f"Wallet redeemed on invoice {invoice.invoice_number}",
                    )
                if earned_pts > 0:
                    customer.loyalty_points += earned_pts
                    LoyaltyTransaction.objects.create(
                        customer=customer,
                        tx_type="EARN",
                        points_delta=earned_pts,
                        amount_delta=Decimal("0.00"),
                        tx_date=invoice.invoice_date,
                        reference=invoice.invoice_number,
                        notes=f"Points earned on invoice {invoice.invoice_number}",
                    )
                if cust_pan and not customer.pan_number:
                    customer.pan_number = cust_pan
                customer.save(update_fields=["loyalty_points", "wallet_balance", "pan_number", "updated_at"])

        scheme_id = meta.get("schemeEnrollmentId")
        if scheme_id and str(scheme_id).isdigit():
            enrollment = SchemeEnrollment.objects.active().filter(pk=int(scheme_id)).first()
            if enrollment and enrollment.status != "REDEEMED":
                scheme_credit = Decimal(str(enrollment.total_paid_amount or 0)) + Decimal(str(enrollment.bonus_amount or 0))
                meta["schemeCreditApplied"] = float(scheme_credit)
                applied_credits += scheme_credit
                enrollment.status = "REDEEMED"
                enrollment.redeemed_invoice_id = invoice.invoice_number
                enrollment.save(update_fields=["status", "redeemed_invoice_id", "updated_at"])

        booking_id = meta.get("rateBookingId")
        if booking_id and str(booking_id).isdigit():
            booking = CustomerRateBooking.objects.active().filter(pk=int(booking_id)).first()
            if booking and booking.status == "ACTIVE":
                rb_credit = Decimal(str(booking.advance_amount or 0))
                meta["rateBookingAdvanceApplied"] = float(rb_credit)
                applied_credits += rb_credit
                booking.status = "SETTLED"
                booking.settled_invoice_id = invoice.invoice_number
                booking.save(update_fields=["status", "settled_invoice_id", "updated_at"])

        old_gold_id = meta.get("oldGoldVoucherId")
        if old_gold_id and str(old_gold_id).isdigit():
            from accounting.models import OldGoldVoucher
            voucher = OldGoldVoucher.objects.active().filter(pk=int(old_gold_id)).first()
            if voucher and voucher.settlement_type != "INVOICE_ADJUSTED":
                og_credit = Decimal(str(voucher.total_valuation_amount or 0))
                meta["oldGoldApplied"] = float(og_credit)
                applied_credits += og_credit
                voucher.settlement_type = "INVOICE_ADJUSTED"
                voucher.related_order_number = invoice.invoice_number
                voucher.save(update_fields=["settlement_type", "related_order_number", "updated_at"])

        if applied_credits > 0 or meta:
            if meta.get("autoApplyLinkedCredits") and applied_credits > 0:
                new_paid = min(invoice.total_amount, invoice.paid_amount + applied_credits)
                invoice.paid_amount = new_paid
                new_status = "PAID" if invoice.total_amount > 0 and new_paid >= invoice.total_amount else ("PARTIAL" if new_paid > 0 else "UNPAID")
                invoice.payment_status = new_status
                invoice.status = new_status
                meta["advancePaid"] = float(new_paid)
                meta["balanceDue"] = float(max(Decimal("0.00"), invoice.total_amount - new_paid))
            meta["linkedCreditTotal"] = float(applied_credits)
            invoice.metadata = meta
            invoice.save(update_fields=["paid_amount", "payment_status", "status", "metadata", "updated_at"])

        if meta.get("autoNotify") and (invoice.customer_phone or (meta.get("customer") or {}).get("email")):
            try:
                from crm.services import dispatch_notification
                cust_obj = meta.get("customer") or {}
                channel = "WHATSAPP" if invoice.customer_phone else "EMAIL"
                contact = invoice.customer_phone or cust_obj.get("email")
                dispatch_notification({
                    "channel": channel,
                    "recipientName": invoice.customer_name or "Valued Client",
                    "recipientContact": contact,
                    "triggerEvent": "INVOICE_ISSUED",
                    "reference": invoice.invoice_number,
                    "amount": float(invoice.total_amount or 0),
                    "subject": f"Tax Invoice {invoice.invoice_number}",
                    "messageBody": f"Namaste {invoice.customer_name or 'Valued Client'}, thank you for your purchase! Invoice {invoice.invoice_number} for Rs.{float(invoice.total_amount or 0):,.0f} has been generated.",
                })
            except Exception:
                pass

        self._post_stock_and_money(invoice, typed_paid)
        return invoice

    @staticmethod
    def _post_stock_and_money(invoice, typed_paid):
        """Bill saved: its showroom pieces leave stock and the money received
        now reaches the cashbook (credits and an order's advance excluded)."""
        from billing import posting

        posting.sync_sold_stock(invoice)
        carried = posting.order_advance_carried(invoice)
        cash_now = max(Decimal("0"), min(typed_paid, Decimal(str(invoice.paid_amount or 0))) - carried)
        meta = dict(invoice.metadata or {})
        meta["orderAdvanceCarried"] = float(min(carried, typed_paid))
        meta["receivedAtBilling"] = float(cash_now)
        invoice.metadata = meta
        invoice.save(update_fields=["metadata", "updated_at"])
        partner_id = str(meta.get("partnerId") or meta.get("paymentPartnerId") or "").strip()
        if posting.is_split(meta):
            rows = posting.clean_splits(meta.get("paymentSplits"))
            posting.post_split_receipts(invoice, rows, cash_now, entry_date=invoice.invoice_date or None, partner_id=partner_id)
        else:
            posting.post_receipt(invoice, cash_now, entry_date=invoice.invoice_date or None, partner_id=partner_id)
        posting.sync_pure_gold_due(invoice)

    def update(self, instance, validated_data):
        from billing import lifecycle

        old_no = instance.invoice_number
        if "invoice_number" in validated_data:
            new_no = str(validated_data.get("invoice_number") or "").strip().upper()
            if not new_no:
                validated_data.pop("invoice_number", None)
            elif new_no != str(old_no or "").upper():
                if TaxInvoice.objects.active().filter(invoice_number__iexact=new_no).exclude(pk=instance.pk).exists():
                    raise serializers.ValidationError({"invoiceNumber": f"Bill number {new_no} is already used by another bill."})
                validated_data["invoice_number"] = new_no
            else:
                validated_data["invoice_number"] = new_no
        lifecycle.check_update_allowed(instance, validated_data)
        from billing import posting

        adjusted = _num((instance.metadata or {}).get("returnsAdjustedAgainstDue"))
        incoming = dict(validated_data.pop("metadata", {}) or {})
        was_split = posting.is_split(instance.metadata)
        split_edit = posting.is_split(incoming) and "paymentSplits" in incoming
        split_rows = posting.clean_splits(incoming.get("paymentSplits")) if split_edit else None
        single_mode = "Cash"
        if split_edit:
            incoming["paymentSplits"] = posting.splits_for_storage(split_rows)
        elif was_split and "paymentMode" in incoming:
            # A one-mode payment (Advance ±) on a split bill: the bill stays split;
            # the payment joins its rows below.
            sent = str(incoming.pop("paymentMode") or "").strip()
            single_mode = sent if sent and sent.lower() != "split" else "Cash"
        meta = {**(instance.metadata or {}), **incoming}
        total = float(validated_data.get("total_amount", instance.total_amount) or 0)
        paid = float(validated_data.get("paid_amount", instance.paid_amount) or 0)
        if "paid_amount" in validated_data or "total_amount" in validated_data:
            computed = "PAID" if total > 0 and paid >= total else ("PARTIAL" if paid > 0 else "UNPAID")
            validated_data.setdefault("payment_status", computed)
            validated_data.setdefault("status", validated_data["payment_status"])
            meta["balanceDue"] = round(max(0.0, total - paid - adjusted), 2)
        if "total_amount" in validated_data:
            meta["grandTotal"] = total
        if "paid_amount" in validated_data:
            meta["advancePaid"] = paid
        validated_data["metadata"] = meta

        old_paid = Decimal(str(instance.paid_amount or 0))
        with transaction.atomic():
            invoice = super().update(instance, validated_data)
            if invoice.invoice_number != old_no:
                from inventory.models import JewelleryStock
                from orders.models import ManufacturingOrder
                for piece in JewelleryStock.objects.filter(extra__invoiceNumber=old_no):
                    piece.extra = {**(piece.extra or {}), "invoiceNumber": invoice.invoice_number}
                    piece.save(update_fields=["extra", "updated_at"])
                if invoice.order_id:
                    ord_obj = ManufacturingOrder.objects.filter(pk=invoice.order_id).first()
                    if ord_obj and isinstance(ord_obj.workflow, dict) and ord_obj.workflow.get("invoiceId") == str(invoice.pk):
                        wf = dict(ord_obj.workflow)
                        wf["invoiceNumber"] = invoice.invoice_number
                        ord_obj.workflow = wf
                        ord_obj.save(update_fields=["workflow", "updated_at"])
                from karigar.models import PartyLedgerEntry
                for entry in PartyLedgerEntry.objects.filter(voucher_no=old_no):
                    entry.voucher_no = invoice.invoice_number
                    if isinstance(entry.description, str) and old_no in entry.description:
                        entry.description = entry.description.replace(old_no, invoice.invoice_number)
                    entry.save(update_fields=["voucher_no", "description", "updated_at"])
                if "items" not in validated_data:
                    # Backfill invoiceNumber on linked delivered order stock items if previously empty.
                    posting.sync_sold_stock(invoice)
            if "items" in validated_data:
                posting.sync_sold_stock(invoice)
            posting.sync_pure_gold_due(invoice)
            change = Decimal(str(invoice.paid_amount or 0)) - old_paid
            tx_partner_id = str(
                incoming.get("paymentPartnerId")
                if "paymentPartnerId" in incoming
                else (incoming.get("partnerId") if "partnerId" in incoming else (invoice.metadata or {}).get("partnerId") or "")
            ).strip()
            if split_edit:
                # Book only what changed for each mode (and check the rows add up).
                posting.sync_split_receipts(invoice, split_rows, change, partner_id=tx_partner_id)
            elif change and was_split:
                posting.post_receipt(invoice, change, mode=single_mode,
                                     note="Payment collected later" if change > 0 else "",
                                     partner_id=tx_partner_id)
                invoice.metadata = {**(invoice.metadata or {}),
                                    "paymentSplits": posting.add_to_splits(invoice.metadata or {}, single_mode, change)}
                invoice.save(update_fields=["metadata", "updated_at"])
            elif change:
                posting.post_receipt(invoice, change, mode=posting.payment_mode(invoice),
                                     note="Payment collected later" if change > 0 else "",
                                     partner_id=tx_partner_id)
        return invoice

    def to_representation(self, instance):
        data = super().to_representation(instance)
        for k in ("subtotal", "taxableAmount", "gstRate", "gstAmount", "totalAmount", "paidAmount", "refundedAmount"):
            data[k] = float(data[k] or 0)
        data["id"] = str(instance.pk)
        meta = dict(instance.metadata or {})
        merged = {**meta, **data}
        existing_customer = dict(meta.get("customer") or {}) if isinstance(meta.get("customer"), dict) else {}
        gstin = existing_customer.get("gstin") or instance.customer_gstin or "URP"
        merged["customer"] = {
            "name": instance.customer_name,
            "phone": instance.customer_phone,
            "gstin": gstin,
            "partyType": "B2B" if gstin and gstin != "URP" else "B2C",
            **existing_customer,
        }
        merged.setdefault("invoiceDate", instance.invoice_date)
        merged["grandTotal"] = merged.get("grandTotal") if merged.get("grandTotal") not in (None, 0) else data["totalAmount"]
        merged["advancePaid"] = merged.get("advancePaid") if merged.get("advancePaid") is not None else data["paidAmount"]
        # A sales return's credit first clears what the customer still owed.
        returns_adjusted = _num(meta.get("returnsAdjustedAgainstDue"))
        merged["balanceDue"] = round(max(0.0, float(merged["grandTotal"] or 0) - float(merged["advancePaid"] or 0) - returns_adjusted), 2)
        merged["isCancelled"] = instance.status == "CANCELLED"
        from billing.lifecycle import is_locked
        merged["isLocked"] = is_locked(instance, self.context.get("lock_date")) if "lock_date" in self.context else is_locked(instance)
        if not merged.get("hsnCode"):
            from core.services.settings import tax_value
            merged["hsnCode"] = tax_value("hsnCode", self.context.get("settings_data"))
        gst_rate = float(data.get("gstRate") or 0)
        gst_amt = float(data.get("gstAmount") or 0)
        is_inter = merged.get("supplyType") == "INTER_STATE"
        if is_inter:
            merged.setdefault("igstRate", gst_rate)
            merged.setdefault("igstAmount", gst_amt)
            merged.setdefault("cgstRate", 0.0)
            merged.setdefault("sgstRate", 0.0)
            merged.setdefault("cgstAmount", 0.0)
            merged.setdefault("sgstAmount", 0.0)
        else:
            half_rate = round(gst_rate / 2.0, 2)
            cgst = round(gst_amt / 2.0, 2)
            sgst = round(gst_amt - cgst, 2)
            merged.setdefault("cgstRate", half_rate)
            merged.setdefault("sgstRate", half_rate)
            merged.setdefault("cgstAmount", cgst)
            merged.setdefault("sgstAmount", sgst)
            merged.setdefault("igstAmount", 0.0)
        return merged


class QuotationSerializer(serializers.ModelSerializer):
    quotationNumber = serializers.CharField(source="quotation_number", required=False)
    customerName = serializers.CharField(source="customer_name", required=False, allow_blank=True)
    customerPhone = serializers.CharField(source="customer_phone", required=False, allow_blank=True)
    date = serializers.CharField(source="quotation_date", required=False, allow_blank=True)
    convertedOrderId = serializers.SerializerMethodField()
    gstRate = serializers.DecimalField(source="gst_rate", max_digits=5, decimal_places=2, required=False)
    gstAmount = serializers.DecimalField(source="gst_amount", max_digits=14, decimal_places=2, required=False)
    totalAmount = serializers.DecimalField(source="total_amount", max_digits=14, decimal_places=2, required=False)
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)

    class Meta:
        model = Quotation
        fields = [
            "id", "quotationNumber", "customerName", "customerPhone", "date",
            "status", "convertedOrderId", "subtotal", "gstRate", "gstAmount",
            "totalAmount", "items", "createdAt",
        ]

    def get_convertedOrderId(self, obj):
        return str(obj.converted_order_id) if obj.converted_order_id else None

    def to_internal_value(self, data):
        raw = dict(data.items()) if hasattr(data, "items") else dict(data)
        raw.pop("id", None)
        if "quoteRef" in raw and "quotationNumber" not in raw:
            raw["quotationNumber"] = raw["quoteRef"]
        known = set(self.Meta.fields) - {"id", "convertedOrderId", "createdAt"}
        metadata = {k: v for k, v in raw.items() if k not in known}
        validated = super().to_internal_value({k: v for k, v in raw.items() if k in known})
        if metadata:
            validated["metadata"] = metadata
        return validated

    def create(self, validated_data):
        validated_data.setdefault("quotation_number", make_code("QTN"))
        validated_data.setdefault("quotation_date", date.today().isoformat())
        validated_data.setdefault("status", "DRAFT")
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validated_data["metadata"] = {**(instance.metadata or {}), **(validated_data.pop("metadata", {}) or {})}
        return super().update(instance, validated_data)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        for k in ("subtotal", "gstRate", "gstAmount", "totalAmount"):
            data[k] = float(data[k] or 0)
        data["id"] = str(instance.pk)
        return {**(instance.metadata or {}), **data}
