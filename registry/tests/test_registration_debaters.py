"""Registration for debaters and the separate judge/debater switches."""

import re

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core import mail
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from registry.api.ingest import results
from registry.models import (
    AccountVerificationChallenge,
    JudgeProfile,
    PersonEmail,
    RegistrySiteSettings,
    TeamMember,
    UserPersonClaim,
)
from registry.tests.test_api_results import example_payload


def switches(*, judges=False, debaters=False):
    RegistrySiteSettings.objects.update_or_create(
        singleton_id=1,
        defaults={"registration_enabled": judges, "debater_registration_enabled": debaters},
    )


class DebaterRegistrationTests(TestCase):
    def setUp(self):
        cache.clear()  # registration rate limits live in the cache
        self.addCleanup(cache.clear)
        self.tournament = results.ingest(example_payload(), "results-1").obj
        self.debater = TeamMember.objects.get(tournament=self.tournament, name="Speaker A1").person
        PersonEmail.objects.create(person=self.debater, email="debater@example.test")
        self.judge = JudgeProfile.objects.create(name="Judge Only", primary_email="judge@example.test")

    def request(self, email):
        return self.client.post(reverse("registration_request"), {"email": email})

    def token(self):
        match = re.search(r"/accounts/register/([^/]+)/", mail.outbox[-1].body)
        self.assertIsNotNone(match)
        return match.group(1)

    def test_registration_is_closed_when_both_switches_are_off(self):
        switches()
        self.assertEqual(self.client.get(reverse("registration_request")).status_code, 404)

    def test_debater_registers_and_sees_own_career(self):
        switches(debaters=True)
        self.assertEqual(self.request("debater@example.test").status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        response = self.client.post(
            reverse("registration_complete", args=[self.token()]),
            {"password1": "RegistrationPass12345", "password2": "RegistrationPass12345"},
        )
        self.assertRedirects(response, reverse("account_profile"), fetch_redirect_response=False)
        claim = UserPersonClaim.objects.get()
        self.assertEqual(claim.person, self.debater)
        profile = self.client.get(reverse("account_profile"))
        self.assertContains(profile, "Speaker A1")
        self.assertContains(profile, "Results Open")

    def test_each_switch_covers_only_its_own_people(self):
        switches(debaters=True)
        self.request("judge@example.test")
        self.assertEqual(len(mail.outbox), 0)
        switches(judges=True)
        self.request("debater@example.test")
        self.assertEqual(len(mail.outbox), 0)
        self.request("judge@example.test")
        self.assertEqual(len(mail.outbox), 1)

    def test_shared_email_registers_nobody(self):
        sibling = TeamMember.objects.get(tournament=self.tournament, name="Speaker A3").person
        PersonEmail.objects.create(person=sibling, email="debater@example.test")
        switches(debaters=True)
        self.request("debater@example.test")
        self.assertEqual(len(mail.outbox), 0)
        self.assertFalse(AccountVerificationChallenge.objects.exists())

    def test_turning_debaters_off_voids_sent_links(self):
        switches(judges=True, debaters=True)
        self.request("debater@example.test")
        token = self.token()
        switches(judges=True)
        self.assertEqual(self.client.get(reverse("registration_complete", args=[token])).status_code, 404)

    def test_switches_live_in_zverejnovanie(self):
        admin = get_user_model().objects.create_user("admin", password="pw-123456789")
        admin.groups.add(Group.objects.get(name="superadmin"))
        self.client.force_login(admin)
        page = self.client.get(reverse("publication_settings"))
        self.assertContains(page, "Registrácia debatérov")
        self.client.post(reverse("publication_settings"), {"debater_registration": "1"})
        row = RegistrySiteSettings.load()
        self.assertTrue(row.debater_registration_enabled)
        self.assertFalse(row.registration_enabled)

        viewer = get_user_model().objects.create_user("viewer", password="pw-123456789")
        self.client.force_login(viewer)
        self.assertEqual(self.client.post(reverse("publication_settings"), {"judge_registration": "1"}).status_code, 403)
        self.assertFalse(RegistrySiteSettings.load().registration_enabled)
