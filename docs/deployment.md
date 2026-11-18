# Deployment

Projekt je pripravený na deploy ako klasická Django aplikácia s PostgreSQL.
Python verzia je určená v `.python-version`, závislosti v `requirements.txt`,
web proces v `Procfile` a Render blueprint v `render.yaml`.

## Produkčná konfigurácia

Pre produkciu nastavte minimálne:

```bash
DJANGO_SECRET_KEY=...
DJANGO_DEBUG=False
DJANGO_ALLOWED_HOSTS=your-domain.example
DJANGO_CSRF_TRUSTED_ORIGINS=https://your-domain.example
DATABASE_URL=postgresql://user:password@host:5432/dbname
TABBYCAT_FEEDBACK_API_TOKEN=long-random-token
DJANGO_EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
DJANGO_DEFAULT_FROM_EMAIL=no-reply@your-domain.example
DJANGO_EMAIL_HOST=smtp.your-provider.example
DJANGO_EMAIL_PORT=587
DJANGO_EMAIL_HOST_USER=...
DJANGO_EMAIL_HOST_PASSWORD=...
DJANGO_EMAIL_USE_TLS=True
DJANGO_SECURE_SSL_REDIRECT=True
DJANGO_SESSION_COOKIE_SECURE=True
DJANGO_CSRF_COOKIE_SECURE=True
DJANGO_SECURE_HSTS_SECONDS=31536000
DJANGO_TRUST_X_FORWARDED_PROTO=True
```

`DJANGO_DEBUG` je bez explicitného nastavenia vypnuté. Pri `DJANGO_DEBUG=False`
aplikácia nenaštartuje bez `DJANGO_SECRET_KEY` a `DATABASE_URL`. Lokálne
vývojové fallbacky sú povolené iba pri explicitnom `DJANGO_DEBUG=True`, ako v
`.env.example`.

## Render

1. Vytvorte nový Blueprint z GitHub repozitára.
2. Render použije `render.yaml`, vytvorí PostgreSQL databázu a web service.
3. Po prvom deployi nastavte:
   - `DJANGO_ALLOWED_HOSTS` na Render doménu alebo vlastnú doménu,
   - `DJANGO_CSRF_TRUSTED_ORIGINS` vo formáte `https://...`,
   - `TABBYCAT_FEEDBACK_API_TOKEN` na dlhý náhodný token, ak ho nechcete ponechať vygenerovaný.
4. `render.yaml` spúšťa migrácie ako pre-deploy command. Po prvom deployi vytvorte admin používateľa cez Render shell:

```bash
python manage.py createsuperuser
```

## Heroku

1. Vytvorte Heroku app a PostgreSQL add-on.
2. Nastavte config vars z [produkčnej konfigurácie](#produkčná-konfigurácia).
3. Pushnite repo na Heroku. `Procfile` obsahuje `release` fázu pre migrácie a `web` proces pre Gunicorn.

```bash
git push heroku main
heroku run python manage.py createsuperuser
```

## VPS

Na VPS použite rovnaké env premenné, PostgreSQL, `python manage.py collectstatic --noinput`,
`python manage.py migrate` a procesový manažér pre:

```bash
gunicorn sda_judges.wsgi --bind 0.0.0.0:8000
```

Pred aplikáciu dajte reverse proxy s HTTPS.
