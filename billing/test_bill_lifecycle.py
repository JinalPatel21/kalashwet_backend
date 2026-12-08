"""After the sale: cancel a bill (#4), lock filed bills (#5), take goods back (#3)."""
from decimal import Decimal

from django.test import TestCase

from accounting.services.rozmel import build_rozmel_summary
from billing.models import TaxInvoice
from core.services.settings import update_settings
from core.test_high_priority import erp_client
from inventory.models import JewelleryStock
from operations.models import SalesReturn
from reports.services.ca import gstr1_report, gstr3b_report

SOLD_DAY = "2026-11-20"
LATER = "2026-12-05"


class BillLifecycleTests(TestCase):
    def setUp(self):
        from core.models import ERPRole

        self.client = erp_client()
        role = ERPRole.objects.get()
        role.permissions = {**role.permissions, "BILLING": {"view": True, "manage": True},
                            "OPERATIONS": {"view": True, "manage": True}}
        role.save()
        self.ring = JewelleryStock.objects.create(
            sku="KW-R1", tag_number="T-101", title="Solitaire ring", net_weight_grams=Decimal("3"),
            diamond_carats=Decimal("0.5"), cost_price=30000, selling_price=50000, status="IN_STOCK")

    def bill(self, paid, gst=True, **extra):
        body = {
            "invoiceDate": SOLD_DAY, "customer": {"name": "Riya Shah", "phone": "9000000001"},
            "invoiceType": "TAX_INVOICE" if gst else "NON_GST_MEMO", "applyGst": gst,
            "items": [{"stockId": str(self.ring.pk), "description": "Ring", "totalAmount": 50000}],
            "advancePaid": paid, "paymentMode": "Cash", **extra,
        }
        res = self.client.post("/v1/billing", body, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        return TaxInvoice.objects.get(pk=res.data["data"]["id"])

    def cashbook(self, day):
        balances = build_rozmel_summary(day)["balances"]
        return balances["todayInward"]["total"], balances["todayOutward"]["total"]

    def give_back(self, inv, **body):
        return self.client.post("/v1/operations/returns", {
            "invoiceId": str(inv.pk), "lineIndex": 0, "reason": "Size issue", "returnDate": LATER, **body,
        }, format="json")

    # ------------------------------------------------------------- #4 cancel

    def test_gst_bill_cannot_be_deleted_but_non_gst_can(self):
        inv = self.bill(51500)
        res = self.client.delete(f"/v1/billing/{inv.pk}")
        self.assertEqual(res.status_code, 400)
        self.assertIn("Cancel", str(res.content))
        self.assertTrue(TaxInvoice.objects.get(pk=inv.pk).is_active)

        self.client.post(f"/v1/billing/{inv.pk}/cancel", {"reason": "wrong item"}, format="json")
        self.ring.refresh_from_db()
        memo = self.bill(50000, gst=False)
        self.assertEqual(self.client.delete(f"/v1/billing/{memo.pk}").status_code, 200)

    def test_cancel_needs_reason_keeps_number_refunds_and_restocks(self):
        inv = self.bill(51500)
        self.assertEqual(self.client.post(f"/v1/billing/{inv.pk}/cancel", {}, format="json").status_code, 400)
        res = self.client.post(f"/v1/billing/{inv.pk}/cancel",
                               {"reason": "Customer changed mind", "cancelDate": LATER, "refundMode": "UPI"}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        inv.refresh_from_db()
        self.assertEqual(inv.status, "CANCELLED")
        self.ring.refresh_from_db()
        self.assertEqual(self.ring.status, "IN_STOCK")
        # Sale day keeps its receipt; the refund is paid out on the cancel day.
        self.assertEqual(self.cashbook(SOLD_DAY), (51500.0, 0.0))
        self.assertEqual(self.cashbook(LATER), (0.0, 51500.0))
        # Still listed with its number, but out of the GST report.
        listed = self.client.get("/v1/billing").data["data"]
        self.assertEqual([(r["invoiceNumber"], r["isCancelled"]) for r in listed], [(inv.invoice_number, True)])
        report = gstr1_report({"month": "2026-11"})
        self.assertEqual(report["b2c"], [])
        self.assertEqual(report["summary"]["cancelledInvoiceCount"], 1)
        # A cancelled bill can't be edited or cancelled again.
        self.assertEqual(self.client.put(f"/v1/billing/{inv.pk}", {"advancePaid": 1}, format="json").status_code, 400)
        self.assertEqual(self.client.post(f"/v1/billing/{inv.pk}/cancel", {"reason": "x"}, format="json").status_code, 400)

    # --------------------------------------------------------------- #5 lock

    def test_locked_bill_takes_payments_but_no_changes(self):
        inv = self.bill(20000)
        update_settings({"tax": {"lockBillsUpTo": "2026-11-30"}})
        res = self.client.put(f"/v1/billing/{inv.pk}", {
            "items": [{"description": "Ring", "totalAmount": 40000}]}, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("locked", str(res.content))
        # The edit form sends the same lines back with a payment: allowed.
        same = self.client.get(f"/v1/billing/{inv.pk}").data["data"]
        self.assertTrue(same["isLocked"])
        res = self.client.put(f"/v1/billing/{inv.pk}", {"items": same["items"], "advancePaid": 51500}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(self.client.post(f"/v1/billing/{inv.pk}/cancel", {"reason": "x"}, format="json").status_code, 400)
        # Bills after the lock date are free.
        update_settings({"tax": {"lockBillsUpTo": "2026-11-19"}})
        self.assertEqual(self.client.put(f"/v1/billing/{inv.pk}", {"notes": "ok"}, format="json").status_code, 200)

    # ------------------------------------------------------- #3 sales return

    def test_return_of_paid_gst_item_issues_credit_note_and_refund(self):
        inv = self.bill(51500)  # 50,000 + 3% GST
        update_settings({"tax": {"lockBillsUpTo": "2026-11-30"}})  # returns work on locked bills
        res = self.give_back(inv, refundMode="Cash")
        self.assertEqual(res.status_code, 201, res.content)
        ret = SalesReturn.objects.get()
        self.assertEqual(ret.extra["creditNoteNumber"], "CN-KW-00001")
        self.assertEqual((ret.extra["taxableValue"], ret.extra["gstAmount"], ret.extra["refundAmount"]),
                         (50000.0, 1500.0, 51500.0))
        self.ring.refresh_from_db()
        self.assertEqual(self.ring.status, "QC_HOLD")
        self.assertEqual(self.cashbook(LATER), (0.0, 51500.0))
        # GST: credit note listed, tax on outward supplies reduced.
        self.assertEqual(gstr1_report({"month": "2026-12"})["summary"]["creditNoteGst"], 1500.0)
        self.assertEqual(gstr3b_report()["outwardSupplies"]["totalTax"], 0.0)
        # Same item can't come back twice; re-saving the bill doesn't sell it again.
        self.assertEqual(self.give_back(inv).status_code, 400)
        update_settings({"tax": {"lockBillsUpTo": ""}})
        lines = self.client.get(f"/v1/billing/{inv.pk}").data["data"]["items"]
        self.client.put(f"/v1/billing/{inv.pk}", {"items": lines, "notes": "x"}, format="json")
        self.ring.refresh_from_db()
        self.assertEqual(self.ring.status, "QC_HOLD")
        # QC passed: back on sale.
        self.client.patch(f"/v1/operations/returns/{ret.pk}", {"qcStatus": "PASSED"}, format="json")
        self.ring.refresh_from_db()
        self.assertEqual(self.ring.status, "IN_STOCK")

    def test_return_on_unpaid_bill_clears_dues_first(self):
        inv = self.bill(20000, gst=False)
        res = self.give_back(inv, refundMode="Cash")
        self.assertEqual(res.status_code, 201, res.content)
        ret = SalesReturn.objects.get()
        self.assertEqual((ret.extra["adjustedAgainstDue"], ret.extra["refundAmount"]), (30000.0, 20000.0))
        self.assertEqual(self.client.get(f"/v1/billing/{inv.pk}").data["data"]["balanceDue"], 0.0)
        self.assertEqual(self.cashbook(LATER), (0.0, 20000.0))

    def test_return_credit_to_customer_wallet(self):
        from crm.models import CustomerProfile

        customer = CustomerProfile.objects.create(name="Riya Shah", phone="9000000001")
        inv = self.bill(50000, gst=False, metadata={"crmCustomerId": str(customer.pk)})
        self.assertEqual(self.give_back(inv, refundMode="WALLET").status_code, 201)
        customer.refresh_from_db()
        self.assertEqual(customer.wallet_balance, Decimal("50000.00"))
        self.assertEqual(self.cashbook(LATER), (0.0, 0.0))

    def test_extra_payment_refund_reaches_cashbook_and_can_be_reversed(self):
        inv = self.bill(50000, gst=False)
        res = self.client.post(f"/v1/billing/{inv.pk}/refund",
                               {"refundAmount": 2000, "refundMode": "UPI", "refundDate": LATER}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(self.cashbook(LATER), (0.0, 2000.0))
        self.client.post(f"/v1/billing/{inv.pk}/refund", {"reverseRefund": True}, format="json")
        self.assertEqual(self.cashbook(LATER), (0.0, 0.0))
        self.assertEqual(TaxInvoice.objects.get(pk=inv.pk).refunded_amount, Decimal("0.00"))

    # ------------------------------------------------- after a return: dues

    def test_dues_are_zero_everywhere_after_return_clears_them(self):
        from karigar.models import PartyAccount
        from karigar.services.parties import party_statement
        from reports.services.ca import ageing_report, balance_sheet_report

        party = PartyAccount.objects.create(name="Riya Shah", phone="9000000001", party_type="CUSTOMER")
        inv = self.bill(20000, gst=False)  # 50,000 bill, 20,000 paid
        self.assertEqual(self.give_back(inv, refundMode="Cash").status_code, 201)
        self.assertEqual(ageing_report()["receivables"], [])
        self.assertEqual(balance_sheet_report()["assets"]["accountsReceivable"], 0.0)
        statement = party_statement(party.pk)
        self.assertEqual(statement["summary"]["totalBalanceDue"], 0.0)
        # The bill's sale row stays in the passbook even though a refund names the bill.
        kinds = sorted(row["category"] for row in statement["transactions"])
        self.assertIn("FINISHED_GOODS_SALE", kinds)
        self.assertIn("SALES_RETURN_CREDIT_NOTE", kinds)

    def test_issued_credit_note_cannot_be_deleted_or_its_amount_changed(self):
        inv = self.bill(51500)
        self.give_back(inv)
        ret = SalesReturn.objects.get()
        self.assertEqual(self.client.delete(f"/v1/operations/returns/{ret.pk}").status_code, 400)
        self.client.patch(f"/v1/operations/returns/{ret.pk}", {"refundAmount": 1}, format="json")
        ret.refresh_from_db()
        self.assertTrue(ret.is_active)
        self.assertEqual(ret.refund_amount, Decimal("51500.00"))

    def test_online_bill_with_gst_in_price_is_not_credited_extra_gst(self):
        inv = TaxInvoice.objects.create(
            invoice_number="INV-WEB-1", invoice_date=SOLD_DAY, customer_name="Web", total_amount=10300,
            taxable_amount=10000, gst_amount=300, paid_amount=10300,
            items=[{"description": "Earring", "totalAmount": 10300}])
        res = self.give_back(inv, amount=10609)
        self.assertEqual(res.status_code, 400)
        self.assertEqual(self.give_back(inv).status_code, 201)
        self.assertEqual(SalesReturn.objects.get().refund_amount, Decimal("10300.00"))

    def test_negative_line_number_is_refused(self):
        inv = self.bill(51500)
        self.assertEqual(self.give_back(inv, lineIndex=-1).status_code, 400)
