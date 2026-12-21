from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import TestCase
from django.urls import reverse

from registry.judge_email_export import build_judge_email_export
from registry.models import JudgeProfile


class JudgeEmailExportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.viewer = get_user_model().objects.create_user(username="export-viewer")
        cls.viewer.groups.add(Group.objects.get(name="viewer"))
        cls.no_permissions = get_user_model().objects.create_user(username="judge-only")

    def setUp(self):
        self.client.force_login(self.viewer)
        self.url = reverse("judge_email_export")

    def profile(self, name="Rozhodca", primary_email="judge@example.com", **kwargs):
        return JudgeProfile.objects.create(name=name, primary_email=primary_email, **kwargs)

    def test_anonymous_user_is_redirected_to_login(self):
        self.client.logout()
        response = self.client.get(self.url)
        self.assertRedirects(response, f"{reverse('login')}?next={self.url}")

    def test_user_without_profile_read_permission_is_denied(self):
        self.client.force_login(self.no_permissions)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_viewer_can_export_without_permission_to_create_profiles(self):
        self.profile()
        self.assertFalse(self.viewer.has_perm("registry.add_judgeprofile"))
        self.assertEqual(self.client.get(self.url).json()["emails"], ["judge@example.com"])
        response = self.client.get(reverse("judge_list"))
        self.assertContains(response, "Exportovať emaily")
        self.assertNotContains(response, "Nový profil")

    def test_export_button_precedes_create_button_for_profile_editors(self):
        self.viewer.user_permissions.add(Permission.objects.get(
            content_type__app_label="registry", codename="add_judgeprofile"
        ))
        response = self.client.get(reverse("judge_list"))
        self.assertContains(response, "Nový profil")
        content = response.content.decode()
        self.assertLess(content.index("Exportovať emaily"), content.index("Nový profil"))

    def test_defaults_include_only_active_profiles_regardless_of_accreditation(self):
        self.profile("Aktívny", "active@example.com")
        self.profile("Pozastavený", "suspended@example.com", accreditation_status="suspended")
        self.profile("Neaktívny", "inactive@example.com", active=False)
        data = self.client.get(self.url).json()
        self.assertEqual(data["emails"], ["active@example.com", "suspended@example.com"])
        self.assertEqual(data["profile_count"], 2)
        self.assertEqual(data["email_count"], 2)
        self.assertFalse(data["include_additional"])

    def test_inactive_and_all_filters(self):
        self.profile("Aktívny", "active@example.com")
        self.profile("Neaktívny", "inactive@example.com", active=False)
        self.assertEqual(
            self.client.get(self.url, {"active": "inactive"}).json()["emails"],
            ["inactive@example.com"],
        )
        self.assertEqual(self.client.get(self.url, {"active": "all"}).json()["profile_count"], 2)

    def test_export_includes_all_pages_and_ignores_directory_sort(self):
        JudgeProfile.objects.bulk_create([
            JudgeProfile(name=f"Rozhodca {index:02}", primary_email=f"judge{index}@example.com")
            for index in range(35)
        ])
        data = self.client.get(self.url, {"page": 2, "sort": "name", "dir": "desc"}).json()
        self.assertEqual(data["profile_count"], 35)
        self.assertEqual(data["email_count"], 35)
        self.assertEqual(data["emails"][0], "judge0@example.com")
        self.assertEqual(data["emails"][-1], "judge34@example.com")

    def test_search_matches_directory_by_name_primary_email_and_external_id(self):
        self.profile("Anna", "one@example.com", external_id="external-42")
        self.profile("Boris", "two@example.com", additional_emails=["only-extra@example.com"])
        for query in [" Anna ", "ONE@", "external-42", "Boris", "missing", "only-extra"]:
            with self.subTest(query=query):
                data = self.client.get(self.url, {"q": query}).json()
                directory = self.client.get(reverse("judge_list"), {"q": query})
                self.assertEqual(data["profile_count"], directory.context["page_obj"].paginator.count)
                expected = [profile.primary_email for profile in directory.context["page_obj"]]
                self.assertEqual(data["emails"], expected)
                self.assertEqual(data["query"], query.strip())

    def test_filtering_is_shared_with_directory_for_all_statuses(self):
        self.profile("Anna", "anna@example.com")
        self.profile("Anna inactive", "other@example.com", active=False)
        # The list's "Všetci" view holds active judges; "Neaktívni" the rest.
        for active, view in [("active", "all"), ("inactive", "inactive")]:
            with self.subTest(active=active):
                directory = self.client.get(reverse("judge_list"), {"view": view, "q": "Anna"})
                data = self.client.get(self.url, {"active": active, "q": "Anna"}).json()
                self.assertEqual(data["profile_count"], directory.context["page_obj"].paginator.count)
                self.assertEqual(directory.context["active"], active)

    def test_additional_addresses_are_opt_in_without_implicit_fallback(self):
        self.profile("Bez primárneho", "", additional_emails=["extra@example.com"])
        primary = self.client.get(self.url).json()
        self.assertEqual(primary["emails"], [])
        self.assertEqual(primary["missing_profile_count"], 1)
        additional = self.client.get(self.url, {"include_additional": "1"}).json()
        self.assertEqual(additional["emails"], ["extra@example.com"])
        self.assertEqual(additional["missing_profile_count"], 0)

    def test_whitespace_case_duplicates_invalid_addresses_and_issue_counts(self):
        first = self.profile(
            "A", " Person@Example.com ",
            additional_emails=["person@example.com", "", "bad address", "next@example.com"],
        )
        duplicate = self.profile("B", "PERSON@example.com")
        missing = self.profile("C", "", additional_emails=["not-an-email"])
        invalid = self.profile("D", "broken", additional_emails=[" "])
        data = self.client.get(self.url, {"include_additional": "1"}).json()
        self.assertEqual(data["emails"], ["Person@Example.com", "next@example.com"])
        self.assertEqual(data["profile_count"], 4)
        self.assertEqual(data["email_count"], 2)
        self.assertEqual(data["missing_profile_count"], 2)
        self.assertEqual(data["invalid_email_count"], 3)
        self.assertEqual(data["duplicate_email_count"], 2)
        self.assertEqual([issue["name"] for issue in data["issues"]], ["A", "B", "C", "D"])
        for issue, profile in zip(data["issues"], [first, duplicate, missing, invalid]):
            self.assertEqual(issue["profile_url"], reverse("judge_detail", args=[profile.public_id]))
        self.assertFalse(data["issues"][1]["missing_email"])
        self.assertEqual(data["issues"][0]["invalid_emails"], ["bad address"])

    def test_empty_result_and_missing_addresses_have_distinct_counts(self):
        data = self.client.get(self.url).json()
        self.assertEqual(data["profile_count"], 0)
        self.assertEqual(data["email_count"], 0)
        self.assertEqual(data["issues"], [])
        self.profile(primary_email="")
        data = self.client.get(self.url).json()
        self.assertEqual(data["profile_count"], 1)
        self.assertEqual(data["missing_profile_count"], 1)
        self.assertEqual(data["invalid_email_count"], 0)

    def test_recipient_injection_is_excluded_and_quoted_local_parts_are_preserved(self):
        self.profile("A", '"last,first"@example.com')
        self.profile("B", "one@example.com\r\nBcc: other@example.com")
        data = self.client.get(self.url).json()
        self.assertEqual(data["emails"], ['"last,first"@example.com'])
        self.assertEqual(data["invalid_email_count"], 1)

    def test_invalid_parameters_are_rejected_without_broadening_selection(self):
        self.profile()
        for params in [{"active": "unknown"}, {"active": ""}, {"include_additional": "yes"}]:
            with self.subTest(params=params):
                response = self.client.get(self.url, params)
                self.assertEqual(response.status_code, 400)
                self.assertNotIn("emails", response.json())

    def test_response_is_private_and_never_cached(self):
        response = self.client.get(self.url)
        for directive in ["private", "no-store", "no-cache"]:
            self.assertIn(directive, response.headers["Cache-Control"])

    def test_endpoint_is_read_only(self):
        for method in [self.client.post, self.client.put, self.client.delete]:
            with self.subTest(method=method.__name__):
                self.assertEqual(method(self.url).status_code, 405)

    @patch("registry.judge_email_export.timezone.localdate", return_value=date(2026, 10, 23))
    def test_filename_uses_scope_and_application_date(self, _localdate):
        for active, slug in [("active", "aktivni"), ("inactive", "neaktivni"), ("all", "vsetci")]:
            with self.subTest(active=active):
                data = self.client.get(self.url, {"active": active}).json()
                self.assertEqual(data["filename"], f"sda-emaily-{slug}-2026-10-23")

    def test_snapshot_has_no_per_profile_queries_or_feedback_annotations(self):
        self.profile("A", "a@example.com")
        self.profile("B", "b@example.com")
        with self.assertNumQueries(1) as queries:
            data = build_judge_email_export(
                JudgeProfile.objects.all(), active="all", query="", include_additional=True
            )
        self.assertEqual(data["email_count"], 2)
        self.assertNotIn("JOIN", queries.captured_queries[0]["sql"].upper())

    def test_dialog_keeps_applied_search_and_status_and_escapes_search_text(self):
        response = self.client.get(reverse("judge_list"), {
            "view": "inactive", "q": '<script>alert("x")</script>',
        })
        self.assertContains(response, '<option value="inactive" selected>Neaktívni rozhodcovia')
        self.assertContains(response, 'name="use_query"')
        self.assertNotContains(response, '<script>alert("x")</script>')
        self.assertContains(response, "&lt;script&gt;")
