from django.test import override_settings
from django.urls import reverse

from registry.models import JudgeActivityStat, JudgeProfile
from registry.tests.api_helpers import TEST_API_CLIENTS, TEST_API_TOKEN
from registry.tests.test_self_profile import SelfProfileCase
from registry.tests.test_views import create_activity_tournament

CLIENTS = {**TEST_API_CLIENTS, "compass": {"tokens": ["compass-token"], "scopes": {"profile:read"}}}


@override_settings(API_CLIENTS=CLIENTS)
class JudgeProfileApiTests(SelfProfileCase):
    """Compass gets exactly what the judge sees on Môj profil."""

    def setUp(self):
        super().setUp()
        self.judge.primary_email = "Self@Example.com"
        self.judge.additional_emails = ["second@example.com"]
        self.judge.save()

    def fetch(self, *emails, token="compass-token", query="", **extra):
        return self.client.post(
            reverse("api_v1_judge_profile") + query, {"emails": list(emails), **extra},
            content_type="application/json", headers={"Authorization": f"Bearer {token}"},
        )

    def test_same_body_as_the_page_without_signing_in(self):
        self.posudok(answer="Tajný komentár")
        page = self.client.get(reverse("account_profile")).content.decode()
        self.client.logout()
        for email in ("self@example.com", "SECOND@example.com"):
            html = self.fetch(email, language="sk").json()["html"]
            self.assertIn("Self Assessor", html)
            self.assertNotIn("Tajný komentár", html)
            self.assertIn(html.strip(), page)
        self.assertIn("Accreditation", self.fetch("self@example.com", language="en").json()["html"])

    def test_english_profile_has_no_slovak(self):
        for _ in range(3):
            self.posudok()
        JudgeActivityStat.objects.create(
            judge_profile=self.judge, activity_tournament=create_activity_tournament(1, name="T", season="2025/2026"),
            total_count=2, trainee_count=1,
        )
        html = self.fetch("self@example.com", language="en").json()["html"]
        for text in ("Accreditation history", "3 of 4", "Unknown date", "2 accredited"):
            self.assertIn(text, html)
        for text in ("stupeň", "treba", "Neznámy", "akredit", " zo ", " na "):
            self.assertNotIn(text, html)
        self.judge.accreditation_level = 0
        self.judge.save()
        self.assertIn("No level yet", self.fetch("self@example.com", language="en").json()["html"])

    def test_pages(self):
        for _ in range(51):
            self.posudok()
        self.assertIn('href="?posudky_strana=2#posudky"', self.fetch("self@example.com").json()["html"])
        self.assertIn('href="?posudky_strana=1#posudky"', self.fetch("self@example.com", query="?posudky_strana=2").json()["html"])

    def test_profile_categories_in_compass(self):
        self.posudok(expires_in=-1, answer="Hidden comment")
        for key, label in (("ziskane", "Received"), ("udelene", "Given"),
                           ("archivovane", "Archived"), ("expirovane", "Expired")):
            with self.subTest(key=key):
                html = self.fetch("self@example.com", language="en", query=f"?posudky={key}").json()["html"]
                self.assertIn(f'href="?posudky={key}#posudky" aria-current="page">{label}', html)
                self.assertEqual("Self Assessor" in html, key == "expirovane")
                self.assertNotIn("Hidden comment", html)

    def test_preloaded_panels_have_independent_pages_and_only_own_comments(self):
        for i in range(51):
            self.posudok(expires_in=-1, answer="Hidden received answer")
            self.posudok()
        self.posudok(answer="Another hidden answer")
        # Give one assessment to another judge. Never reveal a self-assessment comment.
        given = self.posudok(answer="Own given comment")
        given.judge_profile = self.assessor
        given.source_judge_profile = self.judge
        given.save()
        self_review = self.posudok(answer="Hidden self-review")
        self_review.source_judge_profile = self.judge
        self_review.save()

        html = self.fetch(
            "self@example.com", query="?posudky=expirovane&posudky_strana=2", preload_posudky=True,
        ).json()["html"]
        self.assertIn('data-posudky-panel="expirovane">', html)
        for key in ("ziskane", "udelene", "archivovane"):
            self.assertIn(f'data-posudky-panel="{key}" hidden>', html)
        self.assertIn('href="?posudky=expirovane&amp;posudky_strana=1#posudky"', html)
        self.assertIn('href="?posudky=ziskane&amp;posudky_strana=2#posudky"', html)
        self.assertIn("Own given comment", html)
        self.assertNotIn("Hidden received answer", html)
        self.assertNotIn("Another hidden answer", html)
        self.assertNotIn("Hidden self-review", html)

        default = self.fetch("self@example.com").json()["html"]
        self.assertNotIn("Own given comment", default)
        self.assertNotIn('data-posudky-panel="udelene"', default)

    def test_only_one_judge_ever_matches(self):
        self.assertEqual(self.fetch("nobody@example.com").status_code, 404)
        self.assertEqual(self.fetch("").status_code, 404)
        other = JudgeProfile.objects.create(name="Other", primary_email="other@example.com")
        self.assertEqual(self.fetch("self@example.com", "other@example.com").status_code, 404)
        other.additional_emails = ["self@example.com"]
        other.save()
        self.assertEqual(self.fetch("self@example.com").json()["error"]["code"], "judge_not_found")

    def test_merged_profile_leads_to_its_target(self):
        JudgeProfile.objects.create(
            name="Duplicate", primary_email="old@example.com", active=False,
            notes=f"Merged into {self.judge.public_id}",
        )
        self.assertIn("Self Judge", self.fetch("old@example.com", "self@example.com").json()["html"])

    def test_token_scope_and_payload(self):
        self.assertEqual(self.fetch("self@example.com", token="wrong").status_code, 401)
        self.assertEqual(self.fetch("self@example.com", token=TEST_API_TOKEN).status_code, 403)
        self.assertEqual(self.fetch().status_code, 400)
        self.assertEqual(self.client.get(reverse("api_v1_judge_profile")).status_code, 405)
        feedback = self.client.post(
            reverse("api_v1_feedback"), {}, content_type="application/json",
            headers={"Authorization": "Bearer compass-token"},
        )
        self.assertEqual(feedback.status_code, 403)
