from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from core.base import ERPAPIView
from core.permissions import IsERPStaff
from core.services.access import (
    MODULES,
    ROLE_LEVELS,
    get_access_control_payload,
    perms,
    role_for,
    save_access_control,
    sync_roles_with_catalog,
)
from core.services.rates import fetch_live_rates, get_rates_dict, update_manual_rates
from core.services.settings import (
    add_setting_option,
    get_settings_data,
    remove_setting_option,
    reset_settings_to_defaults,
    update_settings,
)
from core.services.system import (
    audit_summary,
    close_financial_year,
    configure_backup_schedule,
    export_backup_payload,
    reset_transactions_data,
    restore_backup_payload,
)


SUPERUSER_ONLY_RESTORE = "Only a central superuser can restore an ERP backup."


class AccessMeView(ERPAPIView):
    erp_module = "SECURITY"
    erp_permission_key = "SECURITY"
    permission_classes = [IsAuthenticated, IsERPStaff]

    def get(self, request):
        role = role_for(request.user)
        permissions = perms(request.user)
        is_super = bool(request.user.is_superuser)
        access_state = "active" if (is_super or role) else "unassigned"
        return Response({
            "success": True,
            "user": {
                "id": str(request.user.pk),
                "email": request.user.email,
                "name": getattr(request.user, "name", "") or request.user.email,
                "isSuperuser": is_super,
            },
            "role": role,
            "permissions": permissions,
            "accessState": access_state,
            "isSuperuser": is_super,
            "modules": [{"key": key, "label": label} for key, label in MODULES],
        })


class AccessCatalogView(ERPAPIView):
    erp_module = "SECURITY"
    erp_permission_key = "SECURITY"

    def get(self, request):
        return Response({
            "success": True,
            "modules": [{"key": key, "label": label} for key, label in MODULES],
            "roleLevels": ROLE_LEVELS,
        })


class AccessControlView(ERPAPIView):
    erp_module = "SECURITY"
    erp_permission_key = "SECURITY"

    def get(self, request):
        return Response({"success": True, **get_access_control_payload()})

    def put(self, request):
        roles = request.data.get("roles") or []
        assignments = request.data.get("assignments") or {}
        if not isinstance(roles, list) or not isinstance(assignments, dict):
            return self.error("roles must be a list and assignments must be an object.")
        actor = role_for(request.user) or {"rank": 0}
        saved = save_access_control(
            roles=roles,
            assignments=assignments,
            actor_rank=int(actor.get("rank", 0)),
            is_superuser=bool(request.user.is_superuser),
        )
        return Response({"success": True, "message": "Access control settings saved", **saved})

    def post(self, request):
        return self.put(request)


class SettingsView(ERPAPIView):
    erp_module = "ERP_SETTINGS"
    erp_permission_key = "ERP_SETTINGS"

    def get(self, request):
        return self.respond(get_settings_data())

    def put(self, request):
        data, err = update_settings(request.data)
        if err:
            return self.error(err, status=400)
        return self.respond(data, "Settings saved")

    def post(self, request):
        return self.put(request)

    def patch(self, request):
        return self.put(request)


class SettingsResetView(ERPAPIView):
    erp_module = "ERP_SETTINGS"
    erp_permission_key = "ERP_SETTINGS"

    def post(self, request):
        if not request.user.is_superuser:
            return self.error("Only an Admin can reset master dropdown lists.", status=403)
        return self.respond(reset_settings_to_defaults(), "Master dropdown defaults restored.")


class SettingsOptionView(ERPAPIView):
    erp_module = "ERP_SETTINGS"
    erp_permission_key = "ERP_SETTINGS"

    def post(self, request, category=None, option_type=None, identifier=None):
        cat = category or request.data.get("category")
        opt = option_type or request.data.get("optionType") or request.data.get("option_type")
        is_super = bool(request.user.is_superuser)
        if (cat, opt) == ("access", "roles") and not is_super:
            return self.error("Only an Admin login can add ERP roles in Masters.", status=403)
        item = request.data.get("item") if "item" in request.data else request.data.get("value", request.data)
        rows, err = add_setting_option(cat, opt, item, is_superuser=is_super)
        if err:
            return self.error(err, status=400)
        return self.respond(rows, "Option added")

    def delete(self, request, category=None, option_type=None, identifier=None):
        cat = category or request.query_params.get("category") or request.data.get("category")
        opt = option_type or request.query_params.get("optionType") or request.data.get("optionType")
        is_super = bool(request.user.is_superuser)
        if (cat, opt) == ("access", "roles") and not is_super:
            return self.error("Only an Admin login can remove ERP roles from Masters.", status=403)
        ident = identifier or request.query_params.get("id") or request.data.get("identifier") or ""
        rows, err = remove_setting_option(cat, opt, str(ident), is_superuser=is_super)
        if err:
            return self.error(err, status=400)
        return self.respond(rows, "Option removed")


class RatesView(ERPAPIView):
    erp_module = "RATES"
    erp_permission_key = "RATES"

    def get(self, request):
        return self.respond(get_rates_dict())

    def post(self, request):
        updated = update_manual_rates(request.data or {})
        if not updated:
            return self.error("Invalid gold rate supplied", status=400)
        return self.respond(updated, "Metal rates updated")

    def put(self, request):
        return self.post(request)


class LiveRatesView(ERPAPIView):
    erp_module = "RATES"
    erp_permission_key = "RATES"
    permission_classes = [IsAuthenticated, IsERPStaff]

    def get(self, request):
        try:
            payload = fetch_live_rates()
            return self.respond(payload.get("data", payload), source=payload.get("source"))
        except Exception as exc:
            return self.error(f"Failed to fetch live rates: {exc}", status=502)


class SystemAuditView(ERPAPIView):
    erp_module = "SYSTEM_AUDIT"
    erp_permission_key = "SYSTEM_AUDIT"

    def get(self, request):
        return self.respond(audit_summary())


class SystemActivityView(ERPAPIView):
    """GET /v1/system/activity?search=&user=&limit=: latest changes made in the ERP, newest first."""
    erp_module = "SYSTEM_AUDIT"
    erp_permission_key = "SYSTEM_AUDIT"

    def get(self, request):
        from django.db.models import Q

        from core.models import ActivityLog

        qs = ActivityLog.objects.all()
        user = str(request.query_params.get("user") or "").strip()
        search = str(request.query_params.get("search") or "").strip()
        if user:
            qs = qs.filter(user_name__icontains=user)
        if search:
            qs = qs.filter(Q(path__icontains=search) | Q(body__icontains=search))
        try:
            limit = max(1, min(500, int(request.query_params.get("limit") or 200)))
        except ValueError:
            limit = 200
        rows = [{
            "id": row.pk, "at": row.created_at.isoformat(), "user": row.user_name or "unknown",
            "method": row.method, "path": row.path, "status": row.status_code, "body": row.body, "ip": row.ip,
        } for row in qs[:limit]]
        return self.respond(rows)


class SystemBackupView(ERPAPIView):
    erp_module = "SYSTEM_AUDIT"
    erp_permission_key = "SYSTEM_AUDIT"

    def get(self, request):
        return self.respond(export_backup_payload())

    def post(self, request):
        if isinstance(request.data, dict) and "data" in request.data:
            if not request.user.is_superuser:
                return self.error(SUPERUSER_ONLY_RESTORE, status=403)
            try:
                return self.respond(restore_backup_payload(request.data), "Backup restored")
            except ValueError as exc:
                return self.error(str(exc), status=400)
        return self.respond(export_backup_payload(), "Backup snapshot created", status=201)


class SystemRestoreView(ERPAPIView):
    erp_module = "SYSTEM_AUDIT"
    erp_permission_key = "SYSTEM_AUDIT"

    def post(self, request):
        if not request.user.is_superuser:
            return self.error(SUPERUSER_ONLY_RESTORE, status=403)
        try:
            result = restore_backup_payload(request.data)
        except ValueError as exc:
            return self.error(str(exc), status=400)
        return self.respond(result, "System backup restored")


class SystemResetView(ERPAPIView):
    erp_module = "SYSTEM_AUDIT"
    erp_permission_key = "SYSTEM_AUDIT"

    def post(self, request):
        if not request.user.is_superuser:
            return self.error("Only a central superuser can reset ERP data.", status=403)
        return self.respond(reset_transactions_data(), "Transactional data reset")


class SystemFinancialYearCloseView(ERPAPIView):
    erp_module = "SYSTEM_AUDIT"
    erp_permission_key = "SYSTEM_AUDIT"

    def post(self, request):
        return self.respond(close_financial_year(request.data), "Financial Year closed & new prefix activated.")


class SystemBackupScheduleView(ERPAPIView):
    erp_module = "SYSTEM_AUDIT"
    erp_permission_key = "SYSTEM_AUDIT"

    def get(self, request):
        from core.backup_scheduler import backup_status

        return self.respond(backup_status())

    def post(self, request):
        try:
            status = configure_backup_schedule(request.data)
        except ValueError as exc:
            return self.error(str(exc), status=400)
        if request.data.get("runNow") and status.get("lastError", "").startswith("Backup failed"):
            return self.error(status["lastError"], status=500)
        return self.respond(status, "Backup saved." if request.data.get("runNow") else "Backup schedule updated.")


class SystemBackupFileView(ERPAPIView):
    """Download one of the automatic backup files from this server."""
    erp_module = "SYSTEM_AUDIT"
    erp_permission_key = "SYSTEM_AUDIT"

    def get(self, request, name):
        from django.http import FileResponse

        from core.backup_scheduler import backup_file_path

        target = backup_file_path(name)
        if target is None:
            return self.error("Backup file not found", status=404)
        return FileResponse(open(target, "rb"), as_attachment=True, filename=target.name,
                            content_type="application/json")


class SystemGlobalSearchView(ERPAPIView):
    """GET /v1/system/search?q=<query>: fast omnibar search across customers, bills, orders, designs, stock & quotes."""
    permission_classes = [IsAuthenticated, IsERPStaff]

    @staticmethod
    def _allowed(user, module_key):
        if user.is_superuser:
            return True
        user_perms = perms(role_for(user)) or {}
        entry = user_perms.get(module_key) or user_perms.get("*") or {}
        return bool(entry.get("view") or entry.get("manage"))

    def get(self, request):
        q = str(request.query_params.get("q") or "").strip()
        if not q:
            return self.respond({"results": []})

        from django.db.models import Q
        results = []
        limit = 5

        if self._allowed(request.user, "KARIGAR"):
            from karigar.models import PartyAccount
            parties = list(
                PartyAccount.objects.active()
                .filter(Q(name__icontains=q) | Q(firm_name__icontains=q) | Q(phone__icontains=q) | Q(city__icontains=q))
                .order_by("-updated_at")[:limit]
            )
            for p in parties:
                is_cust = p.party_type == "CUSTOMER"
                results.append({
                    "kind": "customer" if is_cust else "party",
                    "id": str(p.pk),
                    "title": p.firm_name or p.name,
                    "subtitle": " • ".join(bit for bit in [
                        "Customer" if is_cust else p.party_type.replace("_", " ").title(),
                        p.phone,
                        p.city,
                    ] if bit),
                    "tab": "KARIGAR",
                    "payload": {"partyId": str(p.pk)},
                })

        if self._allowed(request.user, "BILLING"):
            from billing.models import Quotation, TaxInvoice
            invs = list(
                TaxInvoice.objects.active()
                .filter(Q(invoice_number__icontains=q) | Q(order_number__icontains=q) | Q(customer_name__icontains=q) | Q(customer_phone__icontains=q))
                .order_by("-invoice_date", "-id")[:limit]
            )
            for inv in invs:
                results.append({
                    "kind": "invoice",
                    "id": str(inv.pk),
                    "title": inv.invoice_number,
                    "subtitle": " • ".join(bit for bit in [
                        inv.customer_name,
                        inv.customer_phone,
                        f"₹{float(inv.total_amount or 0):,.0f}",
                        inv.payment_status,
                    ] if bit),
                    "tab": "BILLING",
                    "payload": {"invoiceId": str(inv.pk), "invoiceNumber": inv.invoice_number},
                })
            if self._allowed(request.user, "QUOTATION"):
                quotes = list(
                    Quotation.objects.active()
                    .filter(Q(quotation_number__icontains=q) | Q(customer_name__icontains=q) | Q(customer_phone__icontains=q))
                    .order_by("-id")[:limit]
                )
                for qt in quotes:
                    results.append({
                        "kind": "quotation",
                        "id": str(qt.pk),
                        "title": qt.quotation_number,
                        "subtitle": " • ".join(bit for bit in [qt.customer_name, qt.customer_phone, qt.quotation_date, f"₹{float(qt.total_amount or 0):,.0f}"] if bit),
                        "tab": "QUOTATION",
                        "payload": {"quotationNumber": qt.quotation_number},
                    })

        if self._allowed(request.user, "ORDERS"):
            from orders.models import ManufacturingOrder
            ords = list(
                ManufacturingOrder.objects.active()
                .filter(Q(order_number__icontains=q) | Q(design_number__icontains=q) | Q(title__icontains=q) | Q(customer_name__icontains=q) | Q(customer_phone__icontains=q))
                .order_by("-id")[:limit]
            )
            for o in ords:
                results.append({
                    "kind": "order",
                    "id": str(o.pk),
                    "title": o.order_number,
                    "subtitle": " • ".join(bit for bit in [o.title or o.design_number, o.customer_name, o.customer_phone, o.status] if bit),
                    "tab": "ORDERS",
                    "payload": {"orderId": str(o.pk), "orderNumber": o.order_number},
                })

        if self._allowed(request.user, "VAULT"):
            from designs.models import Design
            designs = list(
                Design.objects.active()
                .filter(Q(design_number__icontains=q) | Q(title__icontains=q) | Q(category__icontains=q))
                .order_by("-id")[:limit]
            )
            for d in designs:
                results.append({
                    "kind": "design",
                    "id": str(d.pk),
                    "title": d.design_number,
                    "subtitle": " • ".join(bit for bit in [d.title, d.category] if bit),
                    "tab": "VAULT",
                    "payload": {"designNumber": d.design_number},
                })

        if self._allowed(request.user, "INVENTORY"):
            from inventory.models import JewelleryStock
            stocks = list(
                JewelleryStock.objects.active()
                .filter(Q(sku__icontains=q) | Q(tag_number__icontains=q) | Q(title__icontains=q) | Q(hallmark_number__icontains=q) | Q(extra__icontains=q))
                .order_by("-id")[:limit]
            )
            for s in stocks:
                results.append({
                    "kind": "stock",
                    "id": str(s.pk),
                    "title": f"{s.tag_number or s.sku}",
                    "subtitle": " • ".join(bit for bit in [s.sku if s.tag_number and s.sku != s.tag_number else "", s.title, s.gold_purity, s.status] if bit),
                    "tab": "INVENTORY",
                    "payload": {"stockSearch": s.tag_number or s.sku},
                })

        return self.respond({"results": results[:25]})


class AccessSyncRolesView(ERPAPIView):
    erp_module = "SECURITY"
    erp_permission_key = "SECURITY"

    def post(self, request):
        if not request.user.is_superuser:
            return self.error("Only an Admin can sync role module permissions.", status=403)
        return self.respond(sync_roles_with_catalog(), "Synced all ERP modules to existing roles.")
