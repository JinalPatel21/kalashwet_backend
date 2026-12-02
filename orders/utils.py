from datetime import date
from decimal import Decimal
from django.db import transaction
from core.base import make_code, now_iso
from orders.models import JobCard, ManufacturingOrder


def _num(val):
    try:
        return float(val or 0)
    except (TypeError, ValueError):
        return 0.0


def order_payload(instance):
    row = dict(instance.metadata or {})
    row.update({
        "id": str(instance.pk),
        "orderNumber": instance.order_number,
        "status": instance.status,
        "date": instance.order_date or instance.created_at.date().isoformat(),
        "customerName": instance.customer_name,
        "customerPhone": instance.customer_phone,
        "customerEmail": instance.customer_email,
        "designNumber": instance.design_number,
        "title": instance.title,
        "purity": instance.purity,
        "subtotal": float(instance.subtotal),
        "discount": float(instance.discount),
        "totalAmount": float(instance.total_amount),
        "total": float(instance.total_amount),
        "paidAmount": float(instance.paid_amount),
        "balanceDue": float(instance.balance_due),
        "oldGoldAdjustment": float(instance.old_gold_adjustment),
        "costAmount": float(instance.cost_amount),
        "items": instance.items or [],
        "payments": instance.payments or [],
        **(instance.workflow or {}),
        "createdAt": row.get("createdAt") or instance.created_at.isoformat(),
        "updatedAt": instance.updated_at.isoformat(),
    })
    return row


def find_manufacturing_order(lookup):
    qs = ManufacturingOrder.objects.active()
    if str(lookup).isdigit():
        obj = qs.filter(pk=int(lookup)).first()
        if obj:
            return obj
    return qs.filter(order_number=str(lookup)).first()


def save_manufacturing_order(data, instance=None):
    row = dict(data)
    order_number = str(row.get("orderNumber") or row.get("orderRef") or (instance.order_number if instance else make_code("KS-ORD")))
    total = _num(row.get("totalAmount", row.get("total", row.get("finalAmount", instance.total_amount if instance else 0))))
    paid = _num(row.get("paidAmount", instance.paid_amount if instance else 0))
    old_gold = _num(row.get("oldGoldAdjustment", instance.old_gold_adjustment if instance else 0))
    balance_due = _num(row.get("balanceDue", max(0.0, total - paid - old_gold)))

    customer = row.get("customer") if isinstance(row.get("customer"), dict) else {}
    workflow_keys = ("factoryIssue", "factoryReceipt", "stockInward", "shipment", "deliveredAt", "invoiceId")
    workflow = dict(instance.workflow or {}) if instance else {}
    for k in workflow_keys:
        if k in row:
            workflow[k] = row[k]

    typed_keys = {
        "id", "orderNumber", "orderRef", "status", "date", "customerName", "customerPhone",
        "customerEmail", "designNumber", "title", "purity", "subtotal", "discount",
        "totalAmount", "total", "paidAmount", "balanceDue", "oldGoldAdjustment",
        "costAmount", "items", "payments", "createdAt", "updatedAt", *workflow_keys,
    }
    metadata = dict(instance.metadata or {}) if instance else {}
    metadata.update({k: v for k, v in row.items() if k not in typed_keys})

    fields = {
        "order_number": order_number,
        "status": str(row.get("status") or (instance.status if instance else "BOOKED")),
        "order_date": str(row.get("date") or (instance.order_date if instance else date.today().isoformat()))[:20],
        "customer_name": str(row.get("customerName") or customer.get("name") or (instance.customer_name if instance else "")),
        "customer_phone": str(row.get("customerPhone") or customer.get("phone") or (instance.customer_phone if instance else "")),
        "customer_email": str(row.get("customerEmail") or customer.get("email") or (instance.customer_email if instance else "")),
        "design_number": str(row.get("designNumber") or (instance.design_number if instance else "")),
        "title": str(row.get("title") or (instance.title if instance else "")),
        "purity": str(row.get("purity") or (instance.purity if instance else "18K")),
        "subtotal": Decimal(str(_num(row.get("subtotal", instance.subtotal if instance else 0)))),
        "discount": Decimal(str(_num(row.get("discount", instance.discount if instance else 0)))),
        "total_amount": Decimal(str(total)),
        "paid_amount": Decimal(str(paid)),
        "balance_due": Decimal(str(balance_due)),
        "old_gold_adjustment": Decimal(str(old_gold)),
        "cost_amount": Decimal(str(_num(row.get("costAmount", row.get("costOfGoods", instance.cost_amount if instance else 0))))),
        "items": row.get("items") if isinstance(row.get("items"), list) else (instance.items if instance else []),
        "payments": row.get("payments") if isinstance(row.get("payments"), list) else (instance.payments if instance else []),
        "workflow": workflow,
        "metadata": metadata,
    }
    if instance is None:
        return ManufacturingOrder.objects.create(**fields)
    for k, v in fields.items():
        setattr(instance, k, v)
    instance.save()
    return instance


@transaction.atomic
def update_job_card_stage(identifier, payload):
    qs = JobCard.objects.active().select_for_update()
    job = qs.filter(pk=int(identifier)).first() if str(identifier).isdigit() else None
    if not job:
        job = qs.filter(job_card_number=str(identifier)).first()
    if job is None:
        return None

    stages = list(job.stages or [])
    raw_index = payload.get("stageIndex")
    if raw_index is not None and str(raw_index).isdigit():
        index = int(raw_index)
        if 0 <= index < len(stages):
            stage = dict(stages[index])
            fields = {
                "stageStatus": "status",
                "karigarName": "karigarName",
                "metalIssued": "issuedGoldWeight",
                "metalReturned": "returnedGoldWeight",
                "scrapWeight": "scrapWeight",
            }
            for source, target in fields.items():
                if source in payload:
                    stage[target] = payload[source]
            stages[index] = stage
            if payload.get("stageStatus") == "COMPLETED" and index + 1 < len(stages):
                job.current_stage_index = index + 1
                next_stage = dict(stages[index + 1])
                next_stage["status"] = "IN_PROGRESS"
                stages[index + 1] = next_stage
    job.stages = stages
    job.save(update_fields=["stages", "current_stage_index", "updated_at"])
    return job
