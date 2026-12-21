# Development

Local setup, tests and CI.

## Local setup

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
.venv/bin/python manage.py migrate
.venv/bin/python manage.py createsuperuser
.venv/bin/python manage.py seed_demo_data
.venv/bin/python manage.py runserver
```

## Interface

The shared template `registry/templates/registry/base.html` loads `app.css` for base styles and layouts, then `ui.css` for the theme and shared controls. Both live in `registry/static/registry/css/`. The app defaults to dark mode and remembers the chosen theme. Use the existing colour variables so both themes stay readable.

- Reuse the templates in `registry/templates/registry/ui/` for sorting, filters, pagination, checklists and password fields. Pass a distinct `page_param` to each pager when a page has several lists.
- Use `{% include "registry/includes/icon.html" with name="search" %}` for a Lucide icon. The SVG is decorative. Give each control a visible label or a translated accessible name. The licence is in `registry/static/registry/lucide-LICENSE.txt`.
- Render section links on the server with a labelled `nav` and `aria-current="page"` on the active link. On phones, `app.js` turns groups of four or more links in `.view-links` and `.page-tabs` into a native selector using those same URLs.

Check changes in Slovak and English, in both themes and at phone width. Verify keyboard focus and the labels on stacked table cells. For public pages, check the signed-out view with publication disabled as well as the staff view.

## Tests

```bash
.venv/bin/python manage.py test
```

The tests cover payload storage, idempotent replay, invalid tokens, ignored feedback, answers, sanitization of sensitive fields, accreditation counters, assessment expiry, cycle reset after a level increase, complaints and permissions on data pages.

## CI

The GitHub Actions workflow in `.github/workflows/ci.yml` runs the tests against PostgreSQL,
checks migrations and verifies `collectstatic`.
