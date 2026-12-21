from django.conf import settings
from django.test import TestCase
from django.urls import reverse


class LanguageSwitchTests(TestCase):
    def test_slovak_is_default_even_with_english_browser(self):
        response = self.client.get(reverse("login"), HTTP_ACCEPT_LANGUAGE="en")

        self.assertContains(response, '<html lang="sk" data-theme="dark">')
        self.assertContains(response, "Prihlásenie")
        self.assertEqual(response["Content-Language"], "sk")

    def test_switching_to_english_sets_cookie_and_translates_ui(self):
        response = self.client.post(
            reverse("set_language"),
            {"language": "en", "next": reverse("login")},
        )

        self.assertRedirects(response, reverse("login"), fetch_redirect_response=False)
        self.assertEqual(response.cookies[settings.LANGUAGE_COOKIE_NAME].value, "en")

        response = self.client.get(reverse("login"))
        self.assertContains(response, '<html lang="en" data-theme="dark">')
        self.assertContains(response, "Sign in")
        self.assertNotContains(response, "Prihlásenie")
        self.assertEqual(response["Content-Language"], "en")

    def test_unknown_language_cookie_falls_back_to_slovak(self):
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = "de"

        response = self.client.get(reverse("login"))

        self.assertContains(response, '<html lang="sk" data-theme="dark">')

    def test_javascript_catalog_is_public(self):
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = "en"

        response = self.client.get(reverse("javascript_catalog"))

        self.assertEqual(response.status_code, 200)
        self.assertIn("Turn on dark mode", response.content.decode())
