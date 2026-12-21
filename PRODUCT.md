# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

**Primary: akreditačná komisia** (`accreditation_admin_committee`). The committee that reviews candidates, decides accreditation proposals, runs review cases, approves level increases, suspends and cancels accreditations, authorizes assessors, manages judge activity and tournaments, merges duplicate profiles, and records complaints. When two screens compete for priority, theirs wins.

Other confirmed audiences:

- **`superadmin`** — full rights including deleting records and deciding proposals (`decide_accreditationproposal`); `is_superuser` retains everything.
- **`viewer`** — read-only across dashboard, profiles, cycles, events, proposals, assessor authorizations, tournaments, feedback, and complaints.
- **Individual judges (rozhodcovia)** — self-service accounts linked to exactly one judge profile. Their own profile shows only personal posudky counts, accreditation state, and debate statistics; never the feedback bodies or comments themselves. Registration is disabled by default and toggled in Django admin (`Nastavenia databázy`).
- **Debaters and coaches (public)** check results, team and speaker tabs, standings and motions after a tournament, mostly on phones. Many debaters are **minors**.
- **Organizers and the committee (public side)** look up results, league standings and history while running tournaments and leagues.
- **Debaters (self-service, later)** see their own career on Môj profil. DebREIF will later read debater records through an API, once the account-linking method is decided.
- **Tabbycat (machine client)** authenticates with a bearer token against `/api/v1/feedback/`, `/api/v1/activity/` and `/api/v1/results/`. It is not a UI user.

## Product Purpose

**Databáza SDA** is becoming SDA's people-and-results hub. One **Person** per human (judge, debater, or both) carries a judge's accreditation record and a debater's career. Tournament results come in from Tabbycat (`docs/results-api.md`). The site has two parts ("Dve dvere"):

- the **public Výsledky**: Domov, Turnaje, Ligy a sezóny, Štatistiky, Ľudia;
- the internal **Správa**: Akreditácie, Ľudia, Záznamy, Importy, Zverejňovanie, Audit.

What is public is decided per category, per tournament and per person in the in-app **Zverejňovanie** settings, and **everything is off at launch** until SDA publishes an updated privacy policy.

The judges' part remains SDA's system of record for judge accreditation. It ingests adjudicator feedback from Tabbycat and turns it into a defensible accreditation process: who is at which stupeň, who is eligible to move up, on what evidence, decided by whom, and when.

Two things must be excellent, confirmed as the joint center of gravity:

1. **Akreditačný proces** — candidates, proposals, review cases, cycles, level increases and decreases, suspensions. Every decision must be traceable and defensible.
2. **Záznam o rozhodcovi** — the durable per-judge record: posudky, spätné väzby, milestones, activity, complaints, and history across cycles.

Activity tracking and Tabbycat import reliability are real capabilities but serve those two, rather than being ends in themselves.

## Positioning

A neighboring product could copy a feedback archive. What it could not truthfully copy is this registry's accreditation mechanism: posudky (adjudicator → adjudicator assessments) counted toward a specific next stupeň, valid only when the assessor holds an explicit authorization for that target level, expiring 365 days after the Tabbycat `created_at`, and reset into a fresh `AccreditationCycle` whenever a level increase closes the previous one. The archive is a byproduct; the governed, expiring, authorization-gated counter is the product.

## Operating Context

- Judge feedback originates in **Tabbycat** at tournaments and arrives via the authenticated v1 API (`POST /api/v1/feedback/` and `POST /api/v1/activity/`, see `docs/tabbycat-api.md`), idempotent by `Idempotency-Key` and by `source_system + feedback_id` or tournament. The registry is not part of Tabbycat.
- Historical and offline data arrives through management commands from XLSX and legacy sources: `import_referee_activity_xlsx`, `import_referee_officials_xlsx`, `import_legacy_posudky`, `import_2025_2026_accreditation_dates`.
- Committee work happens across distinct surfaces: **Prehľad** (dashboard), **Profily** (judge list and detail), **Debaty** (debate activity and statistics), **Akreditácie** (proposals, candidates, review cases), **Záznamy** (feedback records), **Správa** (management hub: import log, bulk accreditation, assessors, activity management, activity tournaments, duplicates).
- Seasons follow the debate calendar: September–December as `YYYY/YYYY+1`, January–August as `YYYY-1/YYYY`. Staff own a tournament's season in Správa → Turnaje; imports only fill an empty one, from `tournament.season` when supplied, otherwise from the date.
- Accounts may carry TOTP two-factor authentication (`/accounts/2fa/`), locked temporarily after five wrong codes.
- Deployment is a conventional Django + PostgreSQL app (Render blueprint, Heroku Procfile, or VPS with gunicorn behind an HTTPS reverse proxy).

## Capabilities and Constraints

**Terminology (binding, Slovak):**

- **Stupeň** — accreditation level. Judge profiles hold 0.–3. Stupeň; assessor authorizations and historical milestones cover 1.–3.
- **Posudok / Posudky** — adjudicator→adjudicator assessment (`source.type = "adjudicator"`), carrying `adjudicator_assessment` of `Pozitívny`, `Neutrálny`, or `Negatívny`.
- **Spätná väzba** — team feedback (`source.type = "team"`), shown separately on the judge detail with full answers.
- **Akreditácia** — status is `Aktívna` or `Pozastavená`.
- **Sťažnosť** — complaint, `Otvorená` / `Vyriešená` / `Zamietnutá`.

**Confirmed rules:**

- A pozitívny posudok counts toward the candidate's next higher stupeň only when the assessor holds an explicit `AssessorAuthorization` for that target level; accreditation height alone no longer grants that right. Neutrálny posudky are displayed but excluded from the positive ratio.
- Posudky expire 365 days after Tabbycat's `created_at`. Expired and archived posudky remain visible but do not count toward current accreditation counters.
- A level increase closes the current `AccreditationCycle` and opens a new one; prior posudky move to the archive.
- Tabbycat's `score` is deliberately unused — never stored in a model field, displayed, filtered on, or used in calculations. It survives only in the sanitized import log.

**Technical constraints:**

- Django renders the pages on the server. All pages using `registry/base.html` share `app.css`, `ui.css`, inline Lucide icons and vanilla JavaScript. See [the development guide](docs/development.md#interface) for the shared components.
- Judge detail is addressed by UUID `public_id`, never a sequential database ID.
- Today only the login page, `/healthz/`, static assets and the token-authenticated API are public. The planned public Výsledky pages are visible only where the **Zverejňovanie** settings allow it, and the whole site can be switched to login-only. Assessments (posudky), team feedback, complaints and accreditation decisions are **never** public. Web forms use CSRF.
- Debater career pages are private to the person and to staff by default (minors, GDPR). Public per-tournament tabs mirror what Tabbycat already publishes.
- Import logs store a sanitized payload — IP addresses, URL fields, and the internal admin user are stripped.

## Brand Commitments

- **Name:** Databáza SDA (Slovak Debate Association).
- **Locked identity** — not open for redesign: the SDA logo (`registry/static/registry/img/sda-logo.png`), the SDA palette led by green `#21D46E` with black, white, red `#E81525`, pink `#FFAFD3`, yellow `#FFD900`, blue `#00E0FF`, dark blue `#1480C2`, dark green `#0F4B42`, gold `#F2A922`, sky `#00C1F2`, pea `#8CC53F`, magenta `#FF1FA9`; and **Epilogue** as the typeface (self-hosted variable + bold).
- **Visual identity manual:** the SDA brand manual (Milk Studio, 2021) is binding for the brand register: colour fields, Epilogue Bold set 1:1, the five building-brick shapes, outline icons, and league sub-brand colours. See DESIGN.md, *Brand Register*.
- **Slovak first, English available.** Slovak is the default and source language. An English translation exists (SK/EN switcher, `locale/en`), and every new string must be translated. English must never appear untranslated in the Slovak interface.

## Evidence on Hand

- Real domain data model and imported historical records (referee activity, referee officials, legacy posudky, 2025/2026 accreditation dates). `seed_demo_data` exists for local development.
- Brand assets on disk: `sda-logo.png`, `favicon.png`, `apple-touch-icon.png`, Epilogue font files.
- Test suite covering payload storage, idempotent replay, bad tokens, ignored feedback, answers, sanitization, accreditation counters, posudok expiry, cycle reset on level increase, complaints, and data-page permissions.
- **No** testimonials, customer quotes, benchmarks, pricing, user counts, or press exist. Future work must not fabricate them.

## Product Principles

1. **Decisions must be defensible.** Every accreditation outcome should be traceable to the posudky, authorizations, cycle, and decider behind it. Surfaces that hide that chain fail the committee.
2. **The committee's workflow sets the priorities** — but the judge's own profile must not read as a leftover.
3. **Show the whole state of a judge, not a score.** Level, status, cycle, expiry, activity, and complaints together are the record; a single number is not, and `score` is deliberately absent.
4. **Expired is not deleted.** Archived and expired evidence stays visible and clearly marked as not counting, rather than disappearing.
5. **Phones are a real usage scene.** Judges, debaters and organizers open this at tournaments; phone layouts are a first-class requirement, not a fallback.
6. **Publish deliberately.** Nothing becomes public by accident: every public section passes the publication settings, hidden content disappears cleanly for visitors, and staff see what is hidden from the public.

## Open Decisions

- **New public domain:** e.g. `databaza.sda.sk` or `vysledky.sda.sk`, with `rozhodcovia.sda.sk` redirecting. The exact name will be decided when DNS is set up.
- **JDL league colour:** the manual's Základoškolská debatná liga colour (Zlatožltá) is assumed for JDL until SDA confirms it.

- **Accessibility standard:** no product-specific requirement has been established. The interface already carries some ARIA and keyboard affordances, but no target (e.g. WCAG AA) is committed. Record it here if one is later set.
