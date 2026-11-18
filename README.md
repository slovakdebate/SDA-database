<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.png">
    <img src="registry/static/registry/img/sda-logo.png" alt="SDA Judge Database" width="320">
  </picture>
</p>

<h1 align="center">SDA Judge Database</h1>

<p align="center">
  Judge accreditation system of the Slovak Debate Association.<br>
  It turns assessments from tournaments into a transparent, traceable accreditation process.
</p>

<p align="center">
  <img alt="Python 3.13" src="https://img.shields.io/badge/python-3.13-0F4B42">
  <img alt="Django 5" src="https://img.shields.io/badge/django-5-0F4B42">
  <img alt="PostgreSQL" src="https://img.shields.io/badge/postgresql-1480C2">
  <img alt="Tabbycat" src="https://img.shields.io/badge/integration-Tabbycat-21D46E">
</p>

<p align="center">
  <b>English</b> · <a href="README.sk.md">Slovensky</a>
</p>

---

## What it is

The Judge Database is the record of every SDA judge: which level they hold,
who assessed them, whether they can move up, on what evidence, and who decided.

Assessments and feedback arrive automatically from **Tabbycat** during
tournaments. The accreditation committee can then see who meets the
requirements for the next level, and every decision stays on record.

## What it does

**Accreditation process**
Candidates, level-increase proposals, review cases, suspensions and
revocations, all in one place, with a clear history.

**Judge record**
Assessments, team feedback, accreditation milestones, tournament activity and
complaints, laid out clearly across seasons.

**Fair assessment counting**
A positive assessment counts only when written by an assessor authorized for
that level. Assessments are valid for a year, and the counter resets fairly
when a judge moves up a level.

**Activity overview**
Judging statistics by league, region and tournament, accreditation progress
across the season, and an assessor ranking.

**Tabbycat integration**
Tournament data is imported automatically and without duplicates. Historical
records can be added from spreadsheets.

**Secure, and for everyone**
Role-based access, two-factor authentication, and a personal profile where
judges can follow their own progress. Light and dark mode.

## Who it's for

| Who | What they do |
| --- | --- |
| **Accreditation committee** | reviews candidates, approves level changes, manages assessors and tournaments |
| **Viewer** | read-only access to all records |
| **Judge** | sees their own accreditation, assessment counts and debate statistics |
| **Tabbycat** | sends assessments and feedback from tournaments |

The interface is in Slovak.

## Quick start

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env
.venv/bin/python manage.py migrate
.venv/bin/python manage.py seed_demo_data
.venv/bin/python manage.py runserver
```

Full instructions are in the [development docs](docs/development.md).

## Documentation

The documentation is in Slovak.

- [Development](docs/development.md): local setup, tests, CI
- [Deployment](docs/deployment.md): production configuration, Render, Heroku, VPS
- [Tabbycat API](docs/tabbycat-api.md): endpoint and import idempotency
- [Assessments, accreditation and seasons](docs/accreditation.md): counting rules
- [Security and access](docs/security.md): security model, roles, 2FA, accounts
- [Interface features](docs/features.md): email export, appearance

---

<p align="center">
  <sub>Slovak Debate Association</sub>
</p>
