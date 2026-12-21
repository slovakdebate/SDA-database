# Assessments, accreditation and seasons

The domain rules the database uses to calculate accreditation progress.

The interface is in Slovak, so a few Slovak terms appear below:
*posudok* (assessment, plural *posudky*), *stupeň* (accreditation level),
*posudzovateľ* (assessor).

## Assessments

Feedback with `source.type = "adjudicator"` is shown in the UI as a judge → judge assessment (posudok). If any answer contains `Pozitívny`, `Neutrálny` or `Negatívny` (positive, neutral, negative), the import stores it in a separate `adjudicator_assessment` field. Feedback with `source.type = "team"` stays as debater feedback and is shown separately on the judge detail page, always with full answers.

Assessments expire 365 days after the Tabbycat `created_at`. Expired and archived assessments remain available but do not count toward current accreditation counters. When a judge's accreditation is raised, the current `AccreditationCycle` is closed, a new one is opened, and older assessments stay in the archive.

A positive assessment counts toward the candidate's next higher level. It counts
only if the assessor has an explicit authorization for the target level in
`Správa → Posudzovatelia` (Administration → Assessors); the assessor's own
accreditation level no longer grants that authorization automatically. Neutral
assessments are shown but do not count toward the positive ratio.

The Tabbycat `score` is not used by the application: it is not stored in a model field, not displayed, not filterable and not part of any calculation. If it arrives in the payload, it remains only in the sanitized import log.

A tournament's season is set by staff in `Správa → Turnaje` (Administration → Tournaments). Imports only fill it while it is empty: from `tournament.season` in the payload, otherwise, for feedback and results, from the date (`created_at` for feedback): September to December as `YYYY/YYYY+1`, January to August as `YYYY-1/YYYY`. A `tournament.season` that is not in the `YYYY/YYYY` form is only kept as the imported value.

## Seasons and accreditation

`Season` is a global season independent of leagues: it has a name (`2025/2026`),
a slug and a date range. A season runs from **1 September to 31 August** of the
following year (`registry/seasons.py`). `ActivityLeagueSeason` is a league's slice
of a global season. Tournaments stay under a league, but the season sits above it.

An accreditation milestone (`JudgeAccreditationMilestone`) belongs to a season by
its `achieved_on` date, never by its linked tournament. The tournament link is
optional (accreditation granted directly in the application has no tournament)
and may point to a different league or season, so it is used only as data
provenance. The season is filled in automatically on save; bulk imports assign
it through `assign_milestone_seasons`.

The `Debaty → Akreditačný progres` (Debates → Accreditation progress) tab
therefore counts accreditations by the date they were achieved, across leagues.
The league, region and tournament filters apply only to the judging leaderboard,
not to accreditation counts.

To fix or backfill seasons on existing data, run:

```bash
python manage.py sync_accreditation_seasons          # dry-run
python manage.py sync_accreditation_seasons --commit
```

The same rule gives a season to Tabbycat tournaments that arrive without one
(`Season.objects.for_date`) and to both XLSX imports. They all call
`registry.seasons.season_name_for_date`, so the season boundary is defined in
one place.
