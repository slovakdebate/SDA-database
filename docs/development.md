# Vývoj

Lokálne spustenie, testy a CI.

## Lokálne spustenie

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
.venv/bin/python manage.py migrate
.venv/bin/python manage.py createsuperuser
.venv/bin/python manage.py seed_demo_data
.venv/bin/python manage.py runserver
```

## Testy

```bash
.venv/bin/python manage.py test
```

Testy pokrývajú uloženie payloadu, idempotentný replay, zlý token, ignored feedback, answers, sanitizáciu citlivých polí, akreditačné počítadlá, expiráciu posudkov, reset cyklu po zvýšení levelu, sťažnosti a oprávnenia na dátové stránky.

## CI

GitHub Actions workflow v `.github/workflows/ci.yml` spúšťa testy proti PostgreSQL,
kontroluje migrácie a overuje `collectstatic`.
