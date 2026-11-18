# Deployment

The project deploys as a standard Django application with PostgreSQL.
The Python version is set in `.python-version`, dependencies in `requirements.txt`,
the web process in `Procfile` and the Render blueprint in `render.yaml`.

## Production configuration

In production, set at least:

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

`DJANGO_DEBUG` is off unless set explicitly. With `DJANGO_DEBUG=False` the
application refuses to start without `DJANGO_SECRET_KEY` and `DATABASE_URL`.
Local development fallbacks are only allowed with an explicit `DJANGO_DEBUG=True`,
as in `.env.example`.

## Render

1. Create a new Blueprint from the GitHub repository.
2. Render uses `render.yaml` to create a PostgreSQL database and a web service.
3. After the first deploy, set:
   - `DJANGO_ALLOWED_HOSTS` to the Render domain or your own domain,
   - `DJANGO_CSRF_TRUSTED_ORIGINS` in the form `https://...`,
   - `TABBYCAT_FEEDBACK_API_TOKEN` to a long random token, unless you keep the generated one.
4. `render.yaml` runs migrations as a pre-deploy command. After the first deploy, create an admin user from the Render shell:

```bash
python manage.py createsuperuser
```

## Heroku

1. Create a Heroku app with a PostgreSQL add-on.
2. Set the config vars from the [production configuration](#production-configuration).
3. Push the repository to Heroku. `Procfile` has a `release` phase for migrations and a `web` process for Gunicorn.

```bash
git push heroku main
heroku run python manage.py createsuperuser
```

## VPS

On a VPS, use the same environment variables, PostgreSQL, `python manage.py collectstatic --noinput`,
`python manage.py migrate` and a process manager running:

```bash
gunicorn sda_judges.wsgi --bind 0.0.0.0:8000
```

Put an HTTPS reverse proxy in front of the application.
