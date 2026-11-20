"""Write entries to the append-only audit log (models.AuditLog).

Call ``record`` after a write succeeds, inside the same transaction, so an
action that rolls back leaves no audit entry.
"""

from .models import AuditLog


def _actor_label(user):
    if user is None or not getattr(user, "is_authenticated", False):
        return "system"
    return user.get_username()


def record(user, action, *, judge=None, obj=None, summary="", data=None):
    return AuditLog.objects.create(
        actor=user if getattr(user, "is_authenticated", False) else None,
        actor_label=_actor_label(user),
        action=action,
        judge_profile=judge,
        judge_label=getattr(judge, "name", "") if judge is not None else "",
        object_type=obj.__class__.__name__ if obj is not None else "",
        object_id=str(obj.pk) if obj is not None and obj.pk is not None else "",
        summary=str(summary)[:2000],
        data=data or {},
    )
