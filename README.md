# SDA rozhodcovská databáza

Samostatná Django aplikácia na príjem a zobrazovanie rozhodcovských feedbackov z Tabbycatu. Nie je súčasťou Tabbycatu; Tabbycat ju volá iba cez autentifikované API.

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

## Deployment

Projekt je pripravený na deploy ako klasická Django aplikácia s PostgreSQL.
Python verzia je určená v `.python-version`, závislosti v `requirements.txt`,
web proces v `Procfile` a Render blueprint v `render.yaml`.

### Render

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

### Heroku

1. Vytvorte Heroku app a PostgreSQL add-on.
2. Nastavte config vars z produkčného zoznamu vyššie.
3. Pushnite repo na Heroku. `Procfile` obsahuje `release` fázu pre migrácie a `web` proces pre Gunicorn.

```bash
git push heroku main
heroku run python manage.py createsuperuser
```

### VPS

Na VPS použite rovnaké env premenné, PostgreSQL, `python manage.py collectstatic --noinput`,
`python manage.py migrate` a procesový manažér pre:

```bash
gunicorn sda_judges.wsgi --bind 0.0.0.0:8000
```

Pred aplikáciu dajte reverse proxy s HTTPS.

## CI

GitHub Actions workflow v `.github/workflows/ci.yml` spúšťa testy proti PostgreSQL,
kontroluje migrácie a overuje `collectstatic`.

## API

Endpoint:

```http
POST /api/tabbycat/feedback/
Authorization: Bearer <TABBYCAT_FEEDBACK_API_TOKEN>
Idempotency-Key: tabbycat-sda:feedback:12345:v1
Content-Type: application/json
```

Import je idempotentný podľa `Idempotency-Key` a podľa dvojice `source_system + feedback_id`. Rovnaký request sa vráti ako replay bez vytvorenia duplicitného feedbacku. Nový idempotency key pre rovnaký `source_system + feedback_id` aktualizuje existujúci feedback.

## Bezpečnostný model

- Všetky dátové stránky sú chránené cez Django auth a permission checks.
- Verejné sú iba login stránka, `/healthz/`, statické assets a API endpoint s bearer-token autentifikáciou.
- API token sa číta len z `TABBYCAT_FEEDBACK_API_TOKEN`.
- Normálne web formuláre používajú CSRF.
- Detail rozhodcu používa UUID `public_id`, nie sekvenčné databázové ID.
- Import log ukladá sanitizovaný payload; IP adresy, URL polia a interný admin user sa odstraňujú.

## Role

Po migráciách sa vytvoria skupiny:

- `viewer`
- `accreditation_admin_committee`
- `superadmin`

Používateľov do nich priraďte cez Django admin alebo shell. Django `is_superuser` má naďalej všetky oprávnenia.

## Export emailov

V záložke **Profily** tlačidlo **Exportovať emaily** pripraví adresy aktívnych,
neaktívnych alebo všetkých rozhodcov, prípadne zúžené aktuálnym vyhľadávaním.
Export je dostupný každému s oprávnením `view_judgeprofile` a zahŕňa všetky stránky
výsledkov. Predvolene používa primárne adresy; ďalšie emaily možno zahrnúť prepínačom.
Duplicity a neplatné adresy sa automaticky vynechajú a zobrazia v prehľade.
Adresy možno kopírovať s čiarkami alebo bodkočiarkami a stiahnuť ako TXT alebo CSV.
Súbory vznikajú v prehliadači z rovnakého výsledku ako náhľad; adresy sa neukladajú
do trvalého úložiska prehliadača.

## 2FA

Každý prihlásený používateľ si vie zapnúť TOTP dvojfaktorové overenie na
`/accounts/2fa/`. Po zapnutí bude po prihlásení potrebný 6-miestny kód z
autentifikačnej aplikácie. Administrátor môže v Django admin rozhraní vidieť stav
2FA nastavení a v prípade potreby používateľovi 2FA resetovať cez záznam
`UserTwoFactorConfig`. Po piatich nesprávnych kódoch aplikácia overovanie
dočasne uzamkne.

## Používateľské profily

Registrácia bežných účtov je po nasadení vypnutá. Zapína sa v Django
administrácii v zázname `Nastavenia databázy`. Registrovať sa vie iba osoba s
emailom priradeným presne k jednému rozhodcovskému profilu; registračný odkaz
overí mailbox pred vytvorením účtu. Vlastný profil potom ukazuje iba osobné
posudkové počty, akreditáciu a debate štatistiky, nie spätné väzby ani komentáre.

## Vzhľad

Ikona mesiaca alebo slnka v hlavičke prepína medzi svetlým a tmavým režimom,
aj pred prihlásením. Bez uloženej voľby vzhľad sleduje nastavenie zariadenia.
Manuálny výber sa ukladá v prehliadači a synchronizuje medzi otvorenými kartami.
Farby rozhrania sú definované v `app.css`; `theme.js` nastaví vzhľad pred
načítaním štýlov, aby stránka nepreblikla opačnou témou.

## Testy

```bash
.venv/bin/python manage.py test
```

Testy pokrývajú uloženie payloadu, idempotentný replay, zlý token, ignored feedback, answers, sanitizáciu citlivých polí, akreditačné počítadlá, expiráciu posudkov, reset cyklu po zvýšení levelu, sťažnosti a oprávnenia na dátové stránky.

## Posudky

Feedback so `source.type = "adjudicator"` sa v UI zobrazuje ako posudok rozhodca → rozhodca. Ak niektorá odpoveď obsahuje hodnotu `Pozitívny`, `Neutrálny` alebo `Negatívny`, import ju uloží do samostatného poľa `adjudicator_assessment`. Feedback so `source.type = "team"` ostáva ako debaterský feedback a na detaile rozhodcu sa zobrazuje oddelene, vždy s úplnými odpoveďami.

Posudky majú expiráciu 365 dní od `created_at` z Tabbycatu. Expirované a archivované posudky zostávajú dostupné, ale nerátajú sa do aktuálnych akreditačných počítadiel. Pri zvýšení akreditácie sa uzavrie aktuálny `AccreditationCycle`, otvorí nový a staré posudky ostanú v archíve.

Pozitívny posudok sa ráta na najbližší vyšší level kandidáta. Posudok sa ráta
iba vtedy, ak má posudzovateľ explicitne priradené oprávnenie na cieľový stupeň
v časti `Správa → Posudzovatelia`; samotná výška akreditácie už oprávnenie
automaticky nevytvára. Neutrálny posudok sa zobrazuje, ale neráta sa do pomeru
pozitívnych posudkov.

`score` z Tabbycatu sa v aplikácii nepoužíva: neukladá sa do samostatného modelového poľa, nezobrazuje sa, nefiltrovať podľa neho a nevstupuje do výpočtov. Ak príde v payloade, ostane len v sanitizovanom import logu.

Sezóna turnaja sa preferuje z `tournament.season`, ak príde v payloade. Ak nepríde, aplikácia ju odvodí zo `created_at`: september až december ako `YYYY/YYYY+1`, január až august ako `YYYY-1/YYYY`.

## Sezóny a akreditácie

`Season` je globálna sezóna nezávislá od ligy: má názov (`2025/2026`), slug a
dátumový rozsah. Sezóna trvá od **1. septembra do 31. augusta** nasledujúceho
roka (`registry/seasons.py`). `ActivityLeagueSeason` je ligový výsek globálnej
sezóny — turnaje ostávajú pod ligou, ale sezóna je nad ňou.

Akreditačný míľnik (`JudgeAccreditationMilestone`) patrí do sezóny podľa
`achieved_on`, nikdy nie podľa naviazaného turnaja. Väzba na turnaj je
nepovinná (akreditácia udelená priamo v aplikácii žiadny turnaj nemá) a môže
ukazovať na inú ligu alebo inú sezónu, takže sa používa len ako pôvod dát.
Sezóna sa dopĺňa automaticky pri ukladaní; hromadné importy ju priraďujú cez
`assign_milestone_seasons`.

Karta `Debaty → Akreditačný progres` preto počíta akreditácie podľa dátumu
získania naprieč ligami. Filter ligy, regiónu a turnaja sa vzťahuje len na
rebríček rozhodovania, nie na počty akreditácií.

Opravu alebo doplnenie sezón na existujúcich dátach spustí:

```bash
python manage.py sync_accreditation_seasons          # dry-run
python manage.py sync_accreditation_seasons --commit
```

Rovnaké pravidlo používajú aj `derive_season` pre turnaje z Tabbycatu a oba
importy z XLSX — všetky volajú `registry.seasons.season_name_for_date`, takže
hranica sezóny je v aplikácii na jednom mieste.
