# Deployment

The project deploys as a standard Django application with PostgreSQL.
The Python version is set in `.python-version`, dependency ranges in `requirements.txt`
and the exact versions CI and deploys install in `requirements.lock`,
the web process in `Procfile` and the Render blueprint in `render.yaml`.

## Production configuration

In production, set at least:

```bash
DJANGO_SECRET_KEY=...
DJANGO_DEBUG=False
DJANGO_ALLOWED_HOSTS=your-domain.example
DJANGO_CSRF_TRUSTED_ORIGINS=https://your-domain.example
DATABASE_URL=postgresql://user:password@host:5432/dbname
API_TOKENS_TABBYCAT=long-random-token-of-at-least-32-characters
DJANGO_ADMINS=Admin <admin@your-domain.example>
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

`DJANGO_ADMINS` receives an email for every server error (500). Logs go to the
console; set `DJANGO_LOG_LEVEL` (default `INFO`) to change their verbosity. The
`registry.api` logger records every API request without its token.

Rate limits use the database cache. Its table is created by
`python manage.py createcachetable`, which the `Procfile` release phase and the
Render pre-deploy command run after `migrate`; on a VPS run it once after
migrating.

2FA is mandatory for committee, decider, staff and superuser accounts
(`DJANGO_REQUIRE_2FA_FOR_STAFF`, on by default in production). Those users are
asked to set it up on their next page load.

Run `python manage.py check --deploy` after changing the configuration: it
reports a missing or too short API token.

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
   - `API_TOKENS_TABBYCAT` to a long random token, unless you keep the generated one
     (see [Machine API](tabbycat-api.md) for rotation),
   - `DJANGO_ADMINS` to who should receive error emails.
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
`python manage.py migrate`, `python manage.py createcachetable` and a process manager running:

```bash
gunicorn sda_judges.wsgi --bind 0.0.0.0:8000
```

Put an HTTPS reverse proxy in front of the application.
