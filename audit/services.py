import ipaddress

from common.middleware import current_ip

from .models import AuditLog


def record(actor, action, target, **changes):
    """Write one audit entry.

    Never pass names, emails, passwords, codes or tokens: entries outlive accounts.
    """
    try:
        ip = str(ipaddress.ip_address(current_ip() or ""))
    except ValueError:
        ip = None
    return AuditLog.objects.create(
        actor=actor,
        action=action,
        target_type=target._meta.model_name,
        target_id=target.pk,
        changes=changes,
        ip_address=ip,
    )
