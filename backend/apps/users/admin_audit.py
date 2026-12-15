"""Helpers for recording administrative changes transactionally."""

from apps.users.models import AdminAuditLog


def record_admin_action(*, actor, action, target_type, target_id, changes):
    """Persist a curated, non-secret summary of one admin mutation."""
    if not (
        actor
        and actor.is_authenticated
        and actor.is_staff
        and actor.role == "admin"
    ):
        raise PermissionError("Only an application admin can create audit events.")
    return AdminAuditLog.objects.create(
        actor=actor,
        action=action,
        target_type=target_type,
        target_id=target_id,
        changes=changes,
    )
