"""Accreditation policy, decision guards, 2FA, rate limits and the audit log."""

import base64

from django.apps import apps
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core import mail
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from registry.domain import accreditation_policy as policy
from registry.models import (
    AccreditationProposal,
    AuditLog,
    Feedback,
    JudgeProfile,
    RegistrySiteSettings,
    Tournament,
    UserJudgeProfileClaim,
    UserTwoFactorConfig,
    VerifiedEmailIdentity,
)
from registry.services import (
    approve_accreditation_proposal,
    merge_judge_profiles,
    propose_accreditation_increase,
)
from registry.signals import ensure_default_roles
from registry.two_factor import TOTP_FAILED_ATTEMPT_LIMIT, totp_code, verify_totp_code


def perm(codename):
    return Permission.objects.get(content_type__app_label="registry", codename=codename)


def make_user(username, *codenames, password="pw-secret-123"):
    user = get_user_model().objects.create_user(username, f"{username}@example.com", password)
    for codename in codenames:
        user.user_permissions.add(perm(codename))
    return user


class AccreditationPolicyTests(SimpleTestCase):
    def test_recommendation_thresholds(self):
        cases = [
            ((2, 2, 1.0), ""),       # too few positives
            ((3, 1, 1.0), ""),       # too few distinct assessors
            ((3, 2, 0.59), ""),      # ratio below 60 %
            ((3, 2, 0.6), "can"),
            ((4, 3, 0.8), "can"),    # assessors fine but positives below 5
            ((5, 2, 1.0), "can"),    # positives fine but assessors below 3
            ((5, 3, 0.6), "must"),
        ]
        for args, expected in cases:
            with self.subTest(args=args):
                self.assertEqual(policy.recommendation(*args), expected)

    def test_complaint_review(self):
        self.assertEqual(policy.complaint_review(1, 1), (False, False))
        self.assertEqual(policy.complaint_review(2, 1), (True, False))
        self.assertEqual(policy.complaint_review(4, 1), (True, False))
        self.assertEqual(policy.complaint_review(4, 2), (True, True))

    def test_review_assessments_remaining(self):
        self.assertEqual(policy.remaining_review_assessments(0), 2)
        self.assertEqual(policy.remaining_review_assessments(5), 0)


class TotpVectorTests(SimpleTestCase):
    """RFC 6238 appendix B (SHA-1), last six digits of each 8-digit code."""

    SECRET = base64.b32encode(b"12345678901234567890").decode("ascii")
    VECTORS = [
        (59, "287082"),
        (1111111109, "081804"),
        (1111111111, "050471"),
        (1234567890, "005924"),
        (2000000000, "279037"),
    ]

    def test_rfc6238_vectors(self):
        for timestamp, expected in self.VECTORS:
            with self.subTest(timestamp=timestamp):
                self.assertEqual(totp_code(self.SECRET, timestamp // 30), expected)
                self.assertIsNotNone(
                    verify_totp_code(self.SECRET, expected, for_time=timestamp, window=0)
                )

    def test_replayed_counter_is_rejected(self):
        counter = verify_totp_code(self.SECRET, "287082", for_time=59, window=0)
        self.assertIsNone(
            verify_totp_code(self.SECRET, "287082", last_verified_counter=counter, for_time=59)
        )


class DecisionGuardTests(TestCase):
    def setUp(self):
        self.decider = make_user("decider", "decide_accreditationproposal", "view_dashboard")
        self.judge = JudgeProfile.objects.create(name="Eva Decider", accreditation_level=1)

    def test_nobody_decides_about_their_own_profile(self):
        UserJudgeProfileClaim.objects.create(user=self.decider, judge_profile=self.judge)
        proposal, _ = propose_accreditation_increase(self.judge)

        with self.assertRaisesMessage(ValueError, "vlastného profilu"):
            approve_accreditation_proposal(proposal, user=self.decider)

        self.judge.refresh_from_db()
        self.assertEqual(self.judge.accreditation_level, 1)

    def test_own_profile_approval_through_the_view_shows_an_error(self):
        UserJudgeProfileClaim.objects.create(user=self.decider, judge_profile=self.judge)
        proposal, _ = propose_accreditation_increase(self.judge)
        self.client.force_login(self.decider)

        response = self.client.post(
            reverse("accreditation_proposal_approve", args=[proposal.pk]), follow=True
        )

        self.assertContains(response, "vlastného profilu")
        proposal.refresh_from_db()
        self.assertEqual(proposal.status, AccreditationProposal.STATUS_PENDING)

    def test_admin_level_and_status_are_read_only_without_decide_permission(self):
        model_admin = admin.site._registry[JudgeProfile]
        request = RequestFactory().get("/")
        request.user = make_user("committee", "manage_accreditation", "change_judgeprofile")
        self.assertIn("accreditation_level", model_admin.get_readonly_fields(request, self.judge))
        self.assertIn("accreditation_status", model_admin.get_readonly_fields(request, self.judge))

        request.user = self.decider
        self.assertNotIn("accreditation_level", model_admin.get_readonly_fields(request, self.judge))

    def test_decider_can_set_starting_level(self):
        user = make_user("creator", "add_judgeprofile", "decide_accreditationproposal")
        self.client.force_login(user)

        response = self.client.post(
            reverse("judge_profile_create"),
            {
                "name": "Nový Rozhodca",
                "primary_email": "novy@example.com",
                "additional_emails_text": "",
                "external_id": "",
                "active": "on",
                "accreditation_level": 2,
                "accreditation_status": JudgeProfile.ACCREDITATION_ACTIVE,
                "notes": "",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(JudgeProfile.objects.get(name="Nový Rozhodca").accreditation_level, 2)


@override_settings(REQUIRE_2FA_FOR_STAFF=True)
class TwoFactorRequirementTests(TestCase):
    def test_committee_without_2fa_is_sent_to_setup(self):
        user = make_user("committee", "manage_accreditation", "view_dashboard")
        self.client.force_login(user)

        response = self.client.get(reverse("dashboard"))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("two_factor_setup") + "#two-factor")
        setup = self.client.get(reverse("two_factor_setup"))
        self.assertEqual(setup.status_code, 200)
        self.assertContains(setup, "dvojfaktorové overenie povinné")

    def test_viewer_is_not_forced(self):
        user = make_user("viewer", "view_judgeprofile")
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse("judge_list")).status_code, 200)

    def test_committee_with_2fa_passes_after_verification(self):
        user = make_user("committee", "manage_accreditation", "view_judgeprofile")
        UserTwoFactorConfig.objects.create(user=user, secret="JBSWY3DPEHPK3PXP", enabled=True)
        self.client.force_login(user)
        session = self.client.session
        session["two_factor_verified_user_id"] = user.pk
        session.save()

        self.assertEqual(self.client.get(reverse("judge_list")).status_code, 200)

    def test_required_2fa_cannot_be_disabled(self):
        user = make_user("committee", "manage_accreditation")
        secret = "JBSWY3DPEHPK3PXP"
        UserTwoFactorConfig.objects.create(user=user, secret=secret, enabled=True)
        self.client.force_login(user)
        session = self.client.session
        session["two_factor_verified_user_id"] = user.pk
        session.save()

        self.client.post(reverse("two_factor_disable"), {"code": "000000"})

        self.assertTrue(UserTwoFactorConfig.objects.get(user=user).enabled)


class TwoFactorSetupTests(TestCase):
    def test_enabling_2fa_locks_after_repeated_wrong_codes(self):
        user = make_user("someone")
        self.client.force_login(user)
        self.client.get(reverse("account_settings"))  # creates the secret
        config = UserTwoFactorConfig.objects.get(user=user)

        for _attempt in range(TOTP_FAILED_ATTEMPT_LIMIT):
            self.client.post(reverse("account_settings"), {"action": "enable_2fa", "code": "000000"})
        config.refresh_from_db()
        self.assertIsNotNone(config.locked_until)

        import time

        correct = totp_code(config.secret, int(time.time()) // 30)
        response = self.client.post(
            reverse("account_settings"), {"action": "enable_2fa", "code": correct}
        )
        self.assertContains(response, "uzamknuté")
        config.refresh_from_db()
        self.assertFalse(config.enabled)

    def test_admin_never_shows_the_secret(self):
        superuser = get_user_model().objects.create_superuser("root", "root@example.com", "pw-secret-123")
        config = UserTwoFactorConfig.objects.create(user=superuser, secret="SUPERSECRETVALUE234", enabled=True)
        self.client.force_login(superuser)
        session = self.client.session
        session["two_factor_verified_user_id"] = superuser.pk
        session.save()

        response = self.client.get(
            reverse("admin:registry_usertwofactorconfig_change", args=[config.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "SUPERSECRETVALUE234")


class RateLimitTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user("anna", password="correct-horse-123")

    def test_login_is_refused_after_repeated_failures(self):
        for _attempt in range(10):
            self.client.post(reverse("login"), {"username": "anna", "password": "wrong"})

        response = self.client.post(
            reverse("login"), {"username": "anna", "password": "correct-horse-123"}
        )

        self.assertEqual(response.status_code, 429)
        self.assertContains(response, "Príliš veľa pokusov", status_code=429)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_successful_login_resets_the_username_counter(self):
        for _attempt in range(5):
            self.client.post(reverse("login"), {"username": "anna", "password": "wrong"})
        self.client.post(reverse("login"), {"username": "anna", "password": "correct-horse-123"})
        self.client.logout()
        for _attempt in range(5):
            self.client.post(reverse("login"), {"username": "anna", "password": "wrong"})

        response = self.client.post(
            reverse("login"), {"username": "anna", "password": "correct-horse-123"}
        )

        self.assertEqual(response.status_code, 302)

    def test_password_reset_stops_sending_but_looks_the_same(self):
        VerifiedEmailIdentity.objects.create(
            user=self.user, email="anna@example.com", normalized_email="anna@example.com"
        )
        for _attempt in range(5):
            response = self.client.post(reverse("password_reset"), {"email": "anna@example.com"})
            self.assertRedirects(response, reverse("password_reset_done"))

        self.assertEqual(len(mail.outbox), 3)


class RegistrationTests(TestCase):
    def setUp(self):
        cache.clear()
        RegistrySiteSettings.objects.update_or_create(pk=1, defaults={"registration_enabled": True})

    def test_unknown_email_gets_the_same_answer_and_no_mail(self):
        response = self.client.post(reverse("registration_request"), {"email": "nobody@example.com"})

        self.assertContains(response, "Ak je tento email v záznamoch databázy")
        self.assertEqual(len(mail.outbox), 0)


class EmailChangeTests(TestCase):
    def test_wrong_password_blocks_the_change(self):
        user = make_user("anna", password="correct-horse-123")
        self.client.force_login(user)

        response = self.client.post(
            reverse("account_settings"),
            {"action": "email_change", "email": "new@example.com", "current_password": "wrong"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Heslo nie je správne")
        self.assertEqual(len(mail.outbox), 0)


class AuditLogTests(TestCase):
    def setUp(self):
        self.decider = make_user("decider", "decide_accreditationproposal")
        self.judge = JudgeProfile.objects.create(name="Juraj Audit", accreditation_level=0)

    def test_decisions_are_recorded(self):
        proposal, _ = propose_accreditation_increase(self.judge, user=self.decider, note="návrh")
        approve_accreditation_proposal(proposal, user=self.decider, note="ok")

        actions = list(
            AuditLog.objects.filter(judge_profile=self.judge)
            .order_by("id")
            .values_list("action", "actor_label")
        )
        self.assertEqual(
            actions,
            [
                ("proposal.created", "decider"),
                ("accreditation.increased", "decider"),
                ("proposal.approved", "decider"),
            ],
        )

    def test_entries_cannot_be_changed_or_deleted(self):
        entry = AuditLog.objects.create(action="test", actor_label="x")
        entry.summary = "changed"
        with self.assertRaises(ValidationError):
            entry.save()
        with self.assertRaises(ValidationError):
            entry.delete()

    def test_feedback_delete_is_recorded(self):
        user = make_user("cleaner", "delete_feedback")
        tournament = Tournament.objects.create(source_system="test", tabbycat_id=1, name="Test")
        feedback = Feedback.objects.create(
            judge_profile=self.judge, tournament=tournament, source_type=Feedback.SOURCE_TEAM
        )
        self.client.force_login(user)

        self.client.post(reverse("feedback_delete", args=[feedback.pk]))

        entry = AuditLog.objects.get(action="feedback.deleted")
        self.assertEqual(entry.judge_profile, self.judge)
        self.assertEqual(entry.object_id, str(feedback.pk))

    def test_merge_is_recorded(self):
        source = JudgeProfile.objects.create(name="Juraj A.")
        merge_judge_profiles(source, self.judge, user=self.decider)
        self.assertTrue(AuditLog.objects.filter(action="profile.merged", judge_profile=self.judge).exists())


class DefaultRolesTests(TestCase):
    def test_deploy_keeps_manual_permission_changes(self):
        group = Group.objects.get(name="viewer")
        extra = perm("delete_complaint")
        group.permissions.add(extra)

        ensure_default_roles(sender=apps.get_app_config("registry"))

        self.assertTrue(group.permissions.filter(pk=extra.pk).exists())
