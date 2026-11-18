<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.png">
    <img src="registry/static/registry/img/sda-logo.png" alt="Databáza rozhodcovstva SDA" width="320">
  </picture>
</p>

<h1 align="center">SDA rozhodcovská databáza</h1>

<p align="center">
  Systém akreditácie rozhodcov Slovenskej debatnej asociácie.<br>
  Z posudkov z turnajov robí transparentný, dohľadateľný akreditačný proces.
</p>

<p align="center">
  <img alt="Python 3.13" src="https://img.shields.io/badge/python-3.13-0F4B42">
  <img alt="Django 5" src="https://img.shields.io/badge/django-5-0F4B42">
  <img alt="PostgreSQL" src="https://img.shields.io/badge/postgresql-1480C2">
  <img alt="Tabbycat" src="https://img.shields.io/badge/integr%C3%A1cia-Tabbycat-21D46E">
</p>

<p align="center">
  <a href="README.md">English</a> · <b>Slovensky</b>
</p>

---

## Čo to je

Rozhodcovská databáza je záznam o každom rozhodcovi SDA: na akom je stupni,
kto ho posúdil, či môže postúpiť vyššie, na základe čoho a kto o tom rozhodol.

Posudky a spätné väzby prichádzajú automaticky z **Tabbycatu** priamo počas
turnajov. Akreditačná komisia z nich potom vidí, kto spĺňa podmienky na vyšší
stupeň, a každé rozhodnutie ostáva zaznamenané.

## Čo vie

**Akreditačný proces**
Kandidáti, návrhy na zvýšenie stupňa, posudzovacie konania, pozastavenia aj
zrušenia akreditácie. Všetko na jednom mieste a s jasnou históriou.

**Záznam o rozhodcovi**
Posudky, spätné väzby od tímov, akreditačné míľniky, aktivita na turnajoch a
sťažnosti, prehľadne naprieč sezónami.

**Férové počítanie posudkov**
Pozitívny posudok sa ráta iba vtedy, ak ho napísal posudzovateľ oprávnený na
daný stupeň. Posudky platia rok a pri postupe na vyšší stupeň sa počítadlo
spravodlivo vynuluje.

**Prehľad o aktivite**
Štatistiky rozhodovania podľa ligy, regiónu a turnaja, akreditačný progres v
sezóne a rebríček posudzovateľov.

**Napojenie na Tabbycat**
Dáta z turnajov sa importujú automaticky a bez duplicít. Historické záznamy
sa dajú doplniť z tabuliek.

**Bezpečne a pre každého**
Prístup podľa rolí, dvojfaktorové overenie a vlastný profil pre rozhodcov, kde
vidia svoj progres. Svetlý aj tmavý režim.

## Pre koho

| Kto | Čo robí |
| --- | --- |
| **Akreditačná komisia** | posudzuje kandidátov, schvaľuje zmeny stupňov, spravuje posudzovateľov a turnaje |
| **Prehliadateľ** | má prístup na čítanie ku všetkým záznamom |
| **Rozhodca** | vidí vlastnú akreditáciu, počty posudkov a debatné štatistiky |
| **Tabbycat** | posiela posudky a spätné väzby z turnajov |

## Rýchly štart

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env
.venv/bin/python manage.py migrate
.venv/bin/python manage.py seed_demo_data
.venv/bin/python manage.py runserver
```

Podrobný postup je vo [vývojárskej dokumentácii](docs/development.md).

## Dokumentácia

Dokumentácia je v angličtine.

- [Vývoj](docs/development.md): lokálne spustenie, testy, CI
- [Deployment](docs/deployment.md): produkčná konfigurácia, Render, Heroku, VPS
- [Tabbycat API](docs/tabbycat-api.md): endpoint a idempotencia importu
- [Posudky, akreditácie a sezóny](docs/accreditation.md): pravidlá počítania
- [Bezpečnosť a prístupy](docs/security.md): bezpečnostný model, role, 2FA, účty
- [Funkcie rozhrania](docs/features.md): export emailov, vzhľad

---

<p align="center">
  <sub>Slovenská debatná asociácia</sub>
</p>
