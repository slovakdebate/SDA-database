from django.template import Context, Template
from django.test import TestCase
from django.urls import reverse


class UiFoundationTests(TestCase):
    def test_base_loads_ui_stylesheet_after_app(self):
        html = self.client.get(reverse("login")).content.decode()
        self.assertIn("registry/css/ui.css", html)
        self.assertLess(html.index("registry/css/app.css"), html.index("registry/css/ui.css"))

    def test_body_class_block_defaults_empty(self):
        html = self.client.get(reverse("login")).content.decode()
        self.assertRegex(html, r'<body class="\s*">')

    def test_every_new_icon_renders_paths(self):
        for name in ["plus", "pencil", "trending-up", "ellipsis", "chevron-right", "chevron-down",
                     "chevron-left", "arrow-up", "arrow-down", "message-square", "flag",
                     "git-merge", "pause", "user-x", "clipboard-check", "settings"]:
            html = Template('{% include "registry/includes/icon.html" with name=n %}').render(Context({"n": name}))
            self.assertRegex(html, r"<(path|circle|rect|line|polyline)", name)
