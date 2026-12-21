from django.core.paginator import Paginator
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase


class UiPartialsTests(SimpleTestCase):
    def test_view_links_mark_active_and_due(self):
        views = [
            {"key": "all", "label": "Všetci", "count": 212, "url": "?", "active": True, "due": False},
            {"key": "review", "label": "Otvorené kontroly", "count": 3, "url": "?view=review", "active": False, "due": True},
        ]
        html = render_to_string("registry/ui/view_links.html", {"views": views, "label": "Pohľady"})
        self.assertIn('aria-current="page"', html)
        self.assertIn('class="is-due"', html)
        self.assertIn(">212<", html)

    def test_directory_and_checklist_show_the_same_ratio(self):
        from django.template import Context, Template
        from registry.judge_profile_parts import accreditation_percent

        template = Template("{% load registry_extras %}{{ ratio|accreditation_percent }}")
        for ratio, expected in [(2 / 3, "66 %"), (0.595, "59 %"), (0.6, "60 %")]:
            self.assertEqual(template.render(Context({"ratio": ratio})), expected)
            self.assertEqual(accreditation_percent(ratio), expected)

    def test_clear_filters_keeps_view_and_sort_but_resets_paging(self):
        request = RequestFactory().get("/judges/?view=pending&sort=name&q=Eva&level=1&page=3")
        html = render_to_string("registry/judge_list.html", {
            "request": request, "query": "Eva", "level": "1", "view": "pending",
        })
        self.assertIn('class="clear-filters" href="?view=pending&amp;sort=name"', html)

    def test_pager_keeps_query_and_hides_single_page(self):
        request = RequestFactory().get("/judges/", {"view": "review", "page": "2", "q": "ana"})
        page_obj = Paginator(range(120), 50).get_page(2)
        html = render_to_string("registry/ui/pager.html", {"page_obj": page_obj, "request": request})
        self.assertIn("view=review", html)
        self.assertIn("q=ana", html)
        self.assertIn("page=3", html)
        self.assertIn("page=1", html)
        self.assertIn("Strana 2 z 3", html)
        single = Paginator(range(10), 50).get_page(1)
        self.assertEqual(render_to_string("registry/ui/pager.html", {"page_obj": single, "request": request}).strip(), "")

    def test_pager_first_and_last_page_edges(self):
        request = RequestFactory().get("/judges/")
        paginator = Paginator(range(120), 50)
        first = render_to_string("registry/ui/pager.html", {"page_obj": paginator.get_page(1), "request": request})
        last = render_to_string("registry/ui/pager.html", {"page_obj": paginator.get_page(3), "request": request})
        self.assertNotIn('rel="prev"', first)
        self.assertIn('rel="next"', first)
        self.assertNotIn('rel="next"', last)
        self.assertIn('rel="prev"', last)
