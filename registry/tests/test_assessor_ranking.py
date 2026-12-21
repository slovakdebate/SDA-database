from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from registry.models import Feedback, JudgeProfile, Tournament


class AssessorRankingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(username="committee-ranking")
        cls.user.user_permissions.add(
            Permission.objects.get(codename="decide_accreditationproposal"),
            Permission.objects.get(codename="view_judgeprofile"),
        )
        cls.anna = JudgeProfile.objects.create(name="Anna", primary_email="anna@example.com")
        cls.boris = JudgeProfile.objects.create(name="Boris", active=False)
        cls.target = JudgeProfile.objects.create(name="Recipient")
        cls.current = Tournament.objects.create(
            source_system="test", tabbycat_id=1, slug="current",
            name="Current", season="2025/2026",
        )
        cls.previous = Tournament.objects.create(
            source_system="test", tabbycat_id=2, slug="previous",
            name="Previous", season="2024/2025",
        )

    def setUp(self):
        self.client.force_login(self.user)
        self.url = reverse("accreditation_assessor_ranking")

    def assessment(self, assessor, tournament=None, **overrides):
        identifier = str(Feedback.objects.count() + 1)
        fields = {
            "source_system": "test",
            "source_feedback_id": identifier,
            "idempotency_key": f"ranking-{identifier}",
            "judge_profile": self.target,
            "source_judge_profile": assessor,
            "tournament": tournament or self.current,
            "source_type": Feedback.SOURCE_ADJUDICATOR,
            "adjudicator_assessment": Feedback.ASSESSMENT_POSITIVE,
        }
        fields.update(overrides)
        return Feedback.objects.create(**fields)

    def test_counts_given_reviews_including_historical_work(self):
        self.assessment(self.anna)
        self.assessment(self.anna, adjudicator_assessment=Feedback.ASSESSMENT_NEUTRAL)
        self.assessment(
            self.anna, self.previous,
            assessment_expires_at=timezone.now() - timedelta(days=400),
            assessment_counts_toward_accreditation=False,
        )
        self.assessment(self.boris, adjudicator_assessment=Feedback.ASSESSMENT_NEGATIVE)
        self.assessment(self.boris, ignored=True)
        self.assessment(self.boris, source_type=Feedback.SOURCE_TEAM)
        self.assessment(self.boris, source_type=Feedback.SOURCE_UNKNOWN)
        self.assessment(None)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [(row["judge_name"], row["total_count"]) for row in response.context["page_obj"]],
            [("Anna", 3), ("Boris", 1)],
        )
        self.assertEqual(response.context["total_count"], 4)
        self.assertEqual(response.context["unlinked_count"], 1)
        self.assertContains(response, "Posudky bez priradeného profilu")
        self.assertNotContains(response, "Recipient")

    def test_season_uses_tournament_and_search_uses_assessor(self):
        self.assessment(self.anna)
        self.assessment(self.anna, self.previous)
        self.assessment(self.boris)
        response = self.client.get(self.url, {"season": "2025/2026", "q": "anna@example.com"})
        self.assertEqual(response.context["total_count"], 1)
        self.assertEqual(response.context["page_obj"][0]["judge_name"], "Anna")
        self.assertEqual(response.context["seasons"], ["2025/2026", "2024/2025"])
        self.assertContains(response, 'value="2025/2026" selected')
        response = self.client.get(self.url, {"q": "Recipient"})
        self.assertEqual(response.context["total_count"], 0)

    def test_counts_by_recorded_target_level_with_season_filter(self):
        # Today's accreditation must not change the level of past assessments.
        self.target.accreditation_level = 3
        self.target.save()
        for level in (1, 1, 2, 3, None):
            self.assessment(
                self.anna, assessment_target_level=level,
                assessor_accreditation_level=3,
                assessment_expires_at=timezone.now() - timedelta(days=400),
            )
        self.assessment(self.anna, self.previous, assessment_target_level=2)
        self.assessment(self.anna, assessment_target_level=3, ignored=True)
        self.assessment(
            self.anna, assessment_target_level=3, source_type=Feedback.SOURCE_TEAM
        )
        response = self.client.get(self.url, {"season": "2025/2026"})
        row = response.context["page_obj"][0]
        self.assertEqual(
            [row[key] for key in (
                "level_one_count", "level_two_count", "level_three_count",
                "unspecified_count", "total_count",
            )],
            [2, 1, 1, 1, 5],
        )
        for level in (1, 2, 3):
            self.assertContains(response, f'data-label="{level}. akreditácia"')
        self.assertContains(response, "Bez určeného stupňa: 1")
        response = self.client.get(self.url)
        self.assertEqual(response.context["page_obj"][0]["level_two_count"], 2)

    def test_each_target_level_column_can_be_sorted(self):
        for level in (1, 2, 3):
            self.assessment(self.boris, assessment_target_level=level)
        self.assessment(self.anna)
        for column in ("level_one", "level_two", "level_three"):
            for direction, expected in [
                ("desc", ["Boris", "Anna"]), ("asc", ["Anna", "Boris"]),
            ]:
                with self.subTest(column=column, direction=direction):
                    response = self.client.get(self.url, {"sort": column, "dir": direction})
                    self.assertEqual(
                        [row["judge_name"] for row in response.context["page_obj"]], expected
                    )

    def test_sorting_and_invalid_filters(self):
        self.assessment(self.anna)
        self.assessment(self.boris)
        self.assessment(self.boris)
        for params, expected in [
            ({}, ["Boris", "Anna"]),
            ({"sort": "total", "dir": "asc"}, ["Anna", "Boris"]),
            ({"sort": "name"}, ["Anna", "Boris"]),
            ({"sort": "name", "dir": "desc"}, ["Boris", "Anna"]),
            ({"sort": "invalid", "dir": "invalid", "season": "invalid"}, ["Boris", "Anna"]),
        ]:
            with self.subTest(params=params):
                response = self.client.get(self.url, params)
                self.assertEqual(
                    [row["judge_name"] for row in response.context["page_obj"]], expected
                )

    def test_tied_totals_use_name_order_and_pagination_keeps_positions(self):
        for index in range(51):
            self.assessment(JudgeProfile.objects.create(name=f"Assessor {index:02}"))
        response = self.client.get(self.url, {"season": "2025/2026", "page": 2})
        self.assertEqual(response.context["page_obj"].start_index(), 51)
        self.assertEqual(response.context["page_obj"][0]["judge_name"], "Assessor 50")
        self.assertContains(response, 'class="ranking-position">51.</span>')
        self.assertContains(response, "season=2025%2F2026")

    def test_empty_state_and_navigation(self):
        response = self.client.get(self.url)
        self.assertContains(response, "Pre tieto filtre zatiaľ nie sú evidované žiadne posudky.")
        self.assertContains(response, f'href="{self.url}" aria-current="page"')
        self.assertContains(response, 'href="/debates/" aria-current="page"')
        self.assertContains(self.client.get(reverse("debate_activity_list")), f'href="{self.url}"')

    def test_aktivita_pages_use_ui_and_share_tabs(self):
        keys = ["ranking", "tournaments", "overview", "stats"]
        labels = ["Rebríček", "Turnaje v sezóne", "Štatistiky", "Akreditačný progres", "Poradie posudzovateľov"]
        response = self.client.get(self.url)
        self.assertContains(response, '<body class="ui">')
        self.assertEqual([link["label"] for link in response.context["view_links"]], labels)
        self.assertEqual([link["active"] for link in response.context["view_links"]], [False] * 4 + [True])
        for view in keys:
            with self.subTest(view=view):
                response = self.client.get(reverse("debate_activity_list"), {"view": view, "q": "x", "page": 2})
                self.assertContains(response, '<body class="ui">')
                links = response.context["view_links"]
                self.assertEqual([link["label"] for link in links], labels)
                self.assertEqual([link["active"] for link in links], [key == view for key in keys] + [False])
                # The debate page's tabs keep its filters but not the page number.
                self.assertEqual(links[0]["url"], "?view=ranking&q=x")

    def test_access_matches_other_accreditation_tabs(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.force_login(get_user_model().objects.create_user(username="ranking-viewer"))
        self.assertEqual(self.client.get(self.url).status_code, 403)
