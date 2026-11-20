from django.apps import apps
from django.contrib.auth.models import Group, Permission
from django.db.models.signals import post_migrate, post_save
from django.dispatch import receiver
from django.utils import timezone

from .models import AccreditationCycle, JudgeProfile


@receiver(post_migrate)
def ensure_default_roles(sender, **kwargs):
    if sender.label != "registry":
        return

    permission_map = {
        "viewer": [
            "view_dashboard",
            "view_judgeprofile",
            "view_accreditationcycle",
            "view_accreditationevent",
            "view_accreditationproposal",
            "view_assessorauthorization",
            "view_tournament",
            "view_feedback",
            "view_feedbackanswer",
            "view_complaint",
        ],
        "accreditation_admin_committee": [
            "view_dashboard",
            "view_judgeprofile",
            "add_judgeprofile",
            "change_judgeprofile",
            "merge_judgeprofile",
            "manage_accreditation",
            "view_accreditationcycle",
            "add_accreditationcycle",
            "change_accreditationcycle",
            "view_accreditationevent",
            "add_accreditationevent",
            "view_accreditationproposal",
            "view_assessorauthorization",
            "add_assessorauthorization",
            "change_assessorauthorization",
            "view_tournament",
            "change_tournament",
            "view_feedback",
            "change_feedback",
            "view_feedbackanswer",
            "change_feedbackanswer",
            "view_importevent",
            "view_complaint",
            "add_complaint",
            "change_complaint",
        ],
        "superadmin": [
            "view_dashboard",
            "view_judgeprofile",
            "add_judgeprofile",
            "change_judgeprofile",
            "delete_judgeprofile",
            "merge_judgeprofile",
            "manage_accreditation",
            "view_accreditationcycle",
            "add_accreditationcycle",
            "change_accreditationcycle",
            "delete_accreditationcycle",
            "view_accreditationevent",
            "add_accreditationevent",
            "change_accreditationevent",
            "delete_accreditationevent",
            "view_accreditationproposal",
            "add_accreditationproposal",
            "change_accreditationproposal",
            "delete_accreditationproposal",
            "decide_accreditationproposal",
            "view_assessorauthorization",
            "add_assessorauthorization",
            "change_assessorauthorization",
            "delete_assessorauthorization",
            "view_tournament",
            "add_tournament",
            "change_tournament",
            "delete_tournament",
            "view_feedback",
            "add_feedback",
            "change_feedback",
            "delete_feedback",
            "view_feedbackanswer",
            "add_feedbackanswer",
            "change_feedbackanswer",
            "delete_feedbackanswer",
            "view_importevent",
            "change_importevent",
            "delete_importevent",
            "view_complaint",
            "add_complaint",
            "change_complaint",
            "delete_complaint",
            "manage_publication",
        ],
        "accreditation_decider": [
            "view_dashboard",
            "view_judgeprofile",
            "view_accreditationcycle",
            "view_accreditationevent",
            "view_accreditationproposal",
            "decide_accreditationproposal",
            "view_tournament",
            "view_feedback",
            "view_feedbackanswer",
            "view_complaint",
        ],
    }

    for group_name, codenames in permission_map.items():
        group, _ = Group.objects.get_or_create(name=group_name)
        permissions = Permission.objects.filter(
            content_type__app_label="registry", codename__in=codenames
        )
        # Only add what is missing: permissions an administrator granted or
        # removed by hand in the admin survive every deploy.
        group.permissions.add(*permissions)


@receiver(post_save, sender=JudgeProfile)
def ensure_open_accreditation_cycle(sender, instance, created, **kwargs):
    if not created:
        return
    if not AccreditationCycle.objects.filter(
        judge_profile=instance, ended_at__isnull=True
    ).exists():
        AccreditationCycle.objects.create(
            judge_profile=instance,
            start_level=instance.accreditation_level,
            target_level=instance.next_accreditation_level,
            started_at=instance.created_at or timezone.now(),
        )
