from django.template import Context, Template
from django.test import TestCase
from django.urls import reverse


class UiFoundationTests(TestCase):
    def test_base_loads_ui_stylesheet_after_app(self):
        html = self.client.get(reverse("login")).content.decode()
        self.assertIn("registry/css/ui.css", html)
        self.assertLess(html.index("registry/css/app.css"), html.index("registry/css/ui.css"))

    def test_sign_in_uses_the_shared_theme(self):
        html = self.client.get(reverse("login")).content.decode()
        self.assertIn('<body class="ui">', html)

    def test_password_visibility_is_optional_and_starts_masked(self):
        html = self.client.get(reverse("login")).content.decode()
        self.assertIn('type="password"', html)
        self.assertIn('for="id_password"', html)
        self.assertIn('aria-controls="id_password"', html)
        self.assertIn('data-password-toggle hidden aria-pressed="false"', html)

    def test_every_new_icon_renders_paths(self):
        for name in ["plus", "pencil", "trending-up", "ellipsis", "chevron-right", "chevron-down",
                     "chevron-left", "arrow-up", "arrow-down", "message-square", "flag",
                     "git-merge", "pause", "user-x", "clipboard-check", "settings",
                     "menu", "x", "sliders-horizontal", "download", "user-plus", "history",
                     "globe", "lock-keyhole", "users", "calendar-days", "shield-check", "activity",
                     "log-in", "key-round", "check", "circle", "arrow-up-right", "play",
                     "eye", "eye-off"]:
            html = Template('{% include "registry/includes/icon.html" with name=n %}').render(Context({"n": name}))
            self.assertRegex(html, r"<(path|circle|rect|line|polyline|polygon)", name)
