# Machine API (v1)

The SDA Tabbycat fork sends data to Databáza SDA through a small authenticated
JSON API. The client lives in the Tabbycat fork under
`tabbycat/feedbackexport/` (**Site tools → API Exports**).

| Endpoint | Scope | What it carries |
| --- | --- | --- |
| `POST /api/v1/feedback/` | `feedback:write` | one feedback record: team feedback or an adjudicator assessment (posudok) |
| `POST /api/v1/activity/` | `activity:write` | the complete adjudicator activity snapshot of one tournament |
| `POST /api/v1/results/` | `results:write` | the complete results of one tournament (teams, speakers, debates, scores, tabs, break); see [results-api.md](results-api.md) |
| `POST /api/v1/season-breaks/` | `results:write` | the published break standings of one league season (`seasonbreaks`), stored as sent; see *Season breaks payload* |
| `POST /api/v1/judge-profile/` | `profile:read` | reads, stores nothing: one judge's *Môj profil* for Compass; see *Judge profile for Compass* |

The pre-v1 URLs `/api/tabbycat/feedback/` and `/api/tabbycat/adjudicator-stats/`
were removed.

## Authentication and clients

Every request carries a bearer token:

```http
POST /api/v1/feedback/
Authorization: Bearer <token>
Idempotency-Key: tabbycat-sda:feedback:12345:v1
Content-Type: application/json
```

Clients are defined in `API_CLIENTS` in `sda_judges/settings.py`. Each client
has its own tokens, its scopes, and the one `source_system` it may write:

| Client | Token variable | Scopes | `source_system` |
| --- | --- | --- | --- |
| `tabbycat` | `API_TOKENS_TABBYCAT` | `feedback:write`, `activity:write`, `results:write` | `tabbycat-sda` (override with `API_TABBYCAT_SOURCE_SYSTEM`) |
| `compass` | `API_TOKENS_COMPASS` | `profile:read` | none, it writes nothing |

Tokens must be at least 32 characters; `manage.py check` reports a shorter
token as an error in production. Generate one with:

```bash
python -c 'import secrets; print(secrets.token_urlsafe(48))'
```

On the Tabbycat side set both `SDA_JUDGES_FEEDBACK_API_TOKEN` and
`SDA_JUDGES_ACTIVITY_API_TOKEN` to the same token, and point
`SDA_JUDGES_FEEDBACK_API_URL` / `SDA_JUDGES_ACTIVITY_API_URL` at the two v1 URLs.

### Rotating a token without downtime

1. Generate a new token and append it: `API_TOKENS_TABBYCAT=<old>,<new>`. Deploy.
2. Set the new token in Tabbycat (both token variables) and restart its web and
   `exports` services.
3. Run one export and check that it shows up in **Správa → Záznam importov**.
4. Remove the old token: `API_TOKENS_TABBYCAT=<new>`. Deploy.

## Responses

Success:

| HTTP | `status` | Meaning |
| --- | --- | --- |
| 201 | `imported` | a new record was stored |
| 201 | `updated` | an existing record (same Tabbycat feedback / tournament) was replaced by this payload |
| 200 | `replayed` | this exact request was already processed; nothing changed |

```json
{"status": "imported", "idempotency_key": "tabbycat-sda:feedback:12345:v1",
 "id": 812, "source_id": "12345", "judge_public_id": "7f0c…"}
```

`id` is the internal record ID. `source_id` is the Tabbycat-side identifier
(`feedback_id`, or `tournament:<id>` for activity).

Errors always use one envelope:

```json
{"error": {"code": "validation_error", "message": "Invalid integer: tournament.id", "field": "tournament.id"}}
```

| HTTP | `code` | What to do |
| --- | --- | --- |
| 400 | `invalid_json`, `validation_error` | fix the data; `field` names the offending field |
| 401 | `unauthorized` | token missing or wrong |
| 403 | `forbidden_scope` | the token may not use this endpoint |
| 403 | `forbidden_source` | `source_system` does not belong to this token |
| 405 | `method_not_allowed` | use POST |
| 409 | `idempotency_conflict` | the key was already used for different data |
| 413 | `payload_too_large` | body over 2.5 MB (10 MB for results, 50 MB after gzip) |
| 415 | `unsupported_media_type` | send `Content-Type: application/json`; `Content-Encoding: gzip` only for results |
| 500 | `internal_error` | server bug, logged; safe to retry |
| 503 | `not_configured` | no token is configured on the server |
| 503 | `retry` | lost a race with a concurrent write; retry after `Retry-After` seconds |

The Tabbycat client already retries 429/5xx with backoff, stops a stream on
401/403, and flags 400/409 for attention.

## Idempotency

`Idempotency-Key` is required (max 255 characters). If the body also contains
`idempotency_key`, it must equal the header.

- Same key, same payload, after success → `200 replayed`.
- Same key, different payload, after success → `409 idempotency_conflict`.
  The original import is untouched.
- A key whose earlier attempt **failed** is simply retried: send the corrected
  payload under the same key.
- A new key for an already-known record (same `source_system` + `feedback_id`,
  or the same tournament) replaces that record → `201 updated`.

The payload hash is computed after sanitizing (see below), so only fields the
database keeps take part in the comparison.

## Feedback payload

| Field | Type | Required | Notes |
| --- | --- | --- | --- |
| `source_system` | string ≤ 80 | yes | must match the token's client |
| `feedback_id` | string/int ≤ 128 | yes | Tabbycat feedback ID |
| `idempotency_key` | string ≤ 255 | no | must equal the header if present |
| `version` | int ≥ 0 | no | Tabbycat feedback version, stored |
| `created_at`, `updated_at`, `confirmed_at` | ISO 8601 | no | naive values are UTC; `created_at` starts the 365-day validity of an assessment |
| `confirmed`, `ignored` | bool | no | |
| `tournament.id` | int | yes | Tabbycat tournament ID |
| `tournament.slug`, `.name`, `.short_name` | string | no | |
| `tournament.season` | string ≤ 20 | no | fills only an empty season, see *Tournament season*; derived from `created_at` when missing |
| `tournament.league` (or `.format`, `.league_format`) | string ≤ 120 | no | |
| `round.seq`, `.name`, `.abbreviation` | int / string | no | |
| `debate.id` | int | no | |
| `target` | object | yes | the judge the feedback is about |
| `target.judge_profile_id`, `.email`, `.name`, `.local_adjudicator_id`, `.role` | | no | see *Matching people* |
| `source.type` | `team` / `adjudicator` / `unknown` | no | `adjudicator` makes it a posudok |
| `source.judge_profile_id` (or `.external_id`), `.email`, `.display_name` (or `.name`), `.local_id` | | no | the assessor for `adjudicator` |
| `answers[]` | list | yes (may be empty) | `question_reference` unique within the list |
| `answers[].question_reference`, `.question_text`, `.answer_type`, `.raw_value`, `.value` | | | |
| `score` | number | no | kept only in the import log, never used |

The assessment result (Pozitívny / Neutrálny / Negatívny, or the English
equivalents) is read only from the answer whose `question_reference` is in
`ASSESSMENT_QUESTION_REFERENCES` (`assessment`, `posudok`). The Tabbycat fork
normalizes the assessment question to `assessment`.

### Tournament season

Staff own a tournament's season, league and region in **Správa → Turnaje**.
Imports only fill what is still empty and never change a value staff set. A
`tournament.season` that is not in the `YYYY/YYYY` form is only kept as the
imported value.

## Activity payload

One request = the full snapshot of one Tabbycat tournament; it replaces the
previous snapshot of that tournament.

| Field | Type | Required | Notes |
| --- | --- | --- | --- |
| `source_system` | string ≤ 80 | yes | |
| `version` | int | no | must be 2 (default); version 1 is rejected |
| `tournament.id` | int | yes | the snapshot key (`tournament:<id>`) |
| `tournament.slug`, `.name`, `.short_name`, `.season`, `.league`, `.league_slug` | | no | |
| `season.slug`, `.name`, `.league`, `.league_slug` | | no | used to attach the managed league/season while the tournament has none, see *Tournament season* |
| `break_tournament.counts_for_break` | bool | no | default true |
| `break_tournament.frozen_at` | ISO 8601 | no | becomes the judges' last-activity time |
| `break_tournament.region` `{name, slug}` (or `region_name`, `region_slug`) | | no | |
| `adjudicators[]` | list | yes | one row per adjudicator |
| `adjudicators[].judge_profile_id`, `.email`, `.name`, `.local_adjudicator_id` | | no | see *Matching people* |
| `adjudicators[].chair_count`, `.panellist_count`, `.unknown_count`, `.fsdl_count`, `.trainee_count`, `.attendance_count` | int ≥ 0 | no | `total_count` is ignored and recomputed |

Rows that resolve to the same judge (for example through a merge alias) are
summed into one row.

## Season breaks payload

One request = one league season's public snapshot from Tabbycat's
`seasonbreaks` app (`BreakSeason.public_snapshot`, built by
`build_public_breaks_snapshot`). Send it whenever Tabbycat publishes the
snapshot; it replaces the previous one for that season. Databáza SDA stores
the snapshot as sent (after checking types and dropping unknown fields) and
never recomputes rankings, quotas or advancement.

| Field | Type | Required | Notes |
| --- | --- | --- | --- |
| `version` | int | yes | must be 1 |
| `source_system` | string ≤ 80 | yes | |
| `generated_at` | ISO 8601 | yes | |
| `season` | `"2026/2027"` | no | the SDA season; derived from `snapshot.published_at` when missing |
| `snapshot.version` | int | yes | must be 1 |
| `snapshot.published_at` | ISO 8601 | no | shown as "zverejnené" |
| `snapshot.show_global_ranking` | bool | no | the overall ranking is public only when true |
| `snapshot.season` `{id, name, slug, league, league_slug, regional_slots, invited_teams}` | | `id`, `name`, `league`, `league_slug` | `id` is the snapshot key (`season:<id>`) |
| `snapshot.regions[]` `{id, name, seq, slots, participations, ranking[]}` | list ≤ 50 | `id`, `name` | |
| `…ranking[]` / `snapshot.global_ranking[]` `{rank, team, team_id, region, region_id, wins, ballots, speaker_score, participations, advancing}` | list | `rank`, `team` | `advancing` marks teams above the line |

Publicly the standings appear under **Prehľad sezóny** only when the
*Postupy sezóny* category is switched on in Zverejňovanie.

## Matching people

Both endpoints use one policy (`registry/api/identity.py`):

1. A merge alias of a profile that was merged away.
2. `judge_profile_id` (external ID). An unknown ID falls back to the email.
3. Email, primary or additional.
4. Only for rows with neither ID nor email: a unique accent-insensitive name.
5. Otherwise a new profile is created.

Without an ID or email, `local_adjudicator_id` becomes the external ID
`<source_system>:adjudicator:<id>`.

An import fills a missing email or external ID and adds new emails as
additional emails. It never replaces a name the committee curated; the name is
only filled when the profile has none or still shows a placeholder (an email or
"Unknown judge"). Judging again reactivates a profile that was deactivated for
inactivity.

## Import log and privacy

Every request with an `Idempotency-Key` is visible in **Správa → Záznam
importov**, for both endpoints, with its status, linked judge or tournament and
error. Failed imports are counted on the dashboard.

Payloads are stored sanitized: only known fields are kept, keys that look like
IP addresses, URLs, cookies, sessions, passwords, secrets or tokens are
dropped, and any `http(s)://` value becomes `[redacted-url]`.

Server logs (`registry.api` logger) record client, endpoint, key and status for
every request, never the token.

## Judge profile for Compass

Compass sends the emails of its signed-in user and shows the HTML it gets back:

```json
{"emails": ["jana@example.com"], "language": "sk"}
```

The answer is `{"html": "…"}`, the body of *Môj profil* (`registration/judge_profile_body.html`).
Emails match primary and additional addresses and follow merged profiles. If they lead to no judge
or to more than one, the answer is 404 `judge_not_found`. No `Idempotency-Key` is needed.

Forward these query parameters from the Compass profile page to the API. Keep emails in the POST body.

| Parameter | Meaning |
| --- | --- |
| `posudky` | `ziskane` (default), `udelene`, `archivovane` or `expirovane` |
| `posudky_strana` | Page of received assessments in the selected category |
| `udelene_strana` | Page of given assessments. Without `posudky`, selects `udelene` for older links |

The response includes counts for all four categories and up to 50 records for the selected one.
Compass sends `"preload_posudky": true` in the POST body to include the first page of each
other category in the same response. Each `[data-posudky-panel]` holds its own pager. Only the
selected panel is visible on load. The category links also work without JavaScript.
A received assessment in a closed cycle is archived even if it has expired. Given assessments stay
together. Category links start on page one. The `#posudky` fragment keeps the browser at the
assessment section. Season and comment disclosures use native HTML `details` elements.

Compass has its own copy of the styles for this page (`.judge-profile` in its `app.css`): when you
add or rename a class in the body or its partials, update that too.
