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

## Tests

```bash
.venv/bin/python manage.py test
```

The tests cover payload storage, idempotent replay, invalid tokens, ignored feedback, answers, sanitization of sensitive fields, accreditation counters, assessment expiry, cycle reset after a level increase, complaints and permissions on data pages.

## CI

The GitHub Actions workflow in `.github/workflows/ci.yml` runs the tests against PostgreSQL,
checks migrations and verifies `collectstatic`.
