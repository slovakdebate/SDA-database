# Results API contract (v1)

`POST /api/v1/results/`: the complete results of **one tournament** sent by
the SDA Tabbycat fork. It is the contract between `tabbycat/feedbackexport`
(the sender) and Databáza SDA (the receiver), and both are built against this
document.

Status: **implemented on both sides**: the sender in slovakdebate/tabbycat#8
(off by default) and the receiver in `registry/api/ingest/results.py`. Changes to this
document must be made in both repositories. The section *Clarifications from
the sender* records the decisions taken while implementing it.

## Transport

Authentication, idempotency, errors and the response envelope are the same as
the other v1 endpoints (see [tabbycat-api.md](tabbycat-api.md)), with these
differences:

| | |
| --- | --- |
| Scope | `results:write` (the `tabbycat` client) |
| Snapshot key | `tournament:<tournament.id>`: a request **replaces everything** previously stored for that tournament, in one transaction |
| Idempotency-Key | `tabbycat-sda:results:<tournament.id>:<content hash>:v1` (a new key whenever the content changes) |
| Body size | up to 10 MB; send `Content-Encoding: gzip` for anything larger than 1 MB |
| Success | `201 imported` (first snapshot), `201 updated` (replaced an older snapshot), `200 replayed` |
| Replay of an older snapshot | the key is content-addressed, so reverting a correction (A → B → A) resends A under A's old key. If that snapshot is not the tournament's **current** one, the receiver applies it again (answering `201 updated`) instead of only replaying |

The sender exports a tournament when an operator asks for it, usually after
it ends, and again whenever results are corrected. Only **confirmed** ballots
are included; draft, discarded and unconfirmed ballots are never sent.

## Identifiers

All `id` fields are Tabbycat primary keys, unique within this
`source_system`. They are only used to link objects *inside one payload*
and to recognise the same object across re-exports of the same tournament.
People are matched to existing records by email and name, as described under
*People*.

## Top level

| Field | Type | Req. | Notes |
| --- | --- | --- | --- |
| `source_system` | string | yes | `tabbycat-sda` |
| `version` | int | yes | `1` |
| `idempotency_key` | string | no | equals the header if sent |
| `generated_at` | ISO 8601 | yes | when the snapshot was built |
| `tournament` | object | yes | see below |
| `institutions` | list | yes | may be empty |
| `break_categories` | list | yes | may be empty |
| `speaker_categories` | list | yes | may be empty |
| `teams` | list | yes | with their speakers |
| `adjudicators` | list | yes | |
| `rounds` | list | yes | with motions |
| `debates` | list | yes | only debates with a confirmed ballot |
| `team_standings` | list | yes | final team tab after the last preliminary round |
| `speaker_standings` | list | yes | final speaker tab, the open tab plus one per speaker category |
| `breaks` | list | yes | breaking teams per break category |

## `tournament`

| Field | Type | Req. | Notes |
| --- | --- | --- | --- |
| `id` | int | yes | |
| `slug`, `name`, `short_name` | string | yes, yes, no | |
| `season` | string | no | e.g. `2026/2027`; derived from the dates when missing |
| `league`, `league_slug` | string | no | from `seasonbreaks.BreakLeague` |
| `starts_on`, `ends_on` | date | no | first and last round date if known |
| `format` | object | yes | `teams_per_debate` (2 or 4), `speakers_per_team` (int), `reply_speeches` (bool), `uses_cross_examination` (bool), optional `adjudicator_weighting` (Tabbycat preference, e.g. `"weighted-to-three"`: speech scores are then weighted panel totals and DR divides them by the panel's `votes_possible`, as Tabbycat's speaker tab does) |
| `break_tournament` | object | no | same shape as in the activity payload: `counts_for_break`, `frozen_at`, `region {name, slug}`, `season {slug, name}` |

## `institutions[]`

`id`, `name`, `code` (short name), `region` (string or null).

## `break_categories[]` and `speaker_categories[]`

`id`, `slug`, `name`. Break categories also carry `is_general` (bool) and
`break_size` (int).

## `teams[]`

| Field | Type | Req. | Notes |
| --- | --- | --- | --- |
| `id` | int | yes | |
| `name` | string | yes | long name as shown on the tab |
| `short_name`, `code_name` | string | no | |
| `institution_id` | int | no | |
| `season_team` | object | no | `{id, name}` of the `seasonbreaks.BreakTeam` this team is linked to, so the same team can be followed across a season |
| `break_category_ids` | list of int | yes | may be empty |
| `speakers` | list | yes | see below |

`teams[].speakers[]`

| Field | Type | Req. | Notes |
| --- | --- | --- | --- |
| `id` | int | yes | Tabbycat `Speaker.id` |
| `name` | string | yes | full name |
| `email` | string | no | used to recognise the person across tournaments |
| `anonymous` | bool | yes | Tabbycat's "anonymous" flag; Databáza SDA never shows the name publicly when it is true |
| `speaker_category_ids` | list of int | yes | may be empty |

## `adjudicators[]`

`id`, `name`, `email`, `institution_id`, `anonymous`, `trainee`,
`independent`, `adj_core` (booleans), and `judge_profile_id` when the fork
knows the person's Databáza SDA external ID (same meaning as in the feedback
payload).

## `rounds[]`

| Field | Type | Req. | Notes |
| --- | --- | --- | --- |
| `id`, `seq` | int | yes | |
| `name`, `abbreviation` | string | yes | |
| `stage` | `preliminary` / `elimination` | yes | |
| `break_category_id` | int | no | elimination rounds only |
| `silent` | bool | yes | results of silent rounds are still sent; the receiver decides what is public |
| `starts_at` | ISO 8601 | no | |
| `motions` | list | yes | `id`, `seq`, `reference`, `text`, `info_slide` (may be empty) |

## `debates[]`

| Field | Type | Req. | Notes |
| --- | --- | --- | --- |
| `id` | int | yes | |
| `round_id` | int | yes | |
| `motion_id` | int | no | the motion actually debated |
| `forfeit` | bool | yes | |
| `teams` | list | yes | one entry per side |
| `adjudicators` | list | yes | `{adjudicator_id, role}`, with role `chair`, `panellist` or `trainee` |

`debates[].teams[]`

| Field | Type | Req. | Notes |
| --- | --- | --- | --- |
| `team_id` | int | yes | |
| `side` | int | yes | Tabbycat side sequence: 0 = affirmative/OG, 1 = negative/OO, 2 = CG, 3 = CO |
| `side_name` | string | no | as configured in the tournament, e.g. `Afirmácia` |
| `win` | bool | no | two-team formats |
| `points` | int | no | team points (BP: 3–0) |
| `score` | number | no | team total speaker score |
| `votes_given`, `votes_possible` | int | no | panel split, e.g. 2 of 3 |
| `speakers` | list | yes | see below |
| `cross_examination` | list | no | `{name, score}` per cross-examination criterion (SDA format) |

`debates[].teams[].speakers[]`

| Field | Type | Req. | Notes |
| --- | --- | --- | --- |
| `speaker_id` | int | yes | refers to `teams[].speakers[].id` (may belong to another team when a swing speaker stepped in) |
| `position` | int | yes | speaking position, 1-based; the reply has `reply: true` |
| `reply` | bool | yes | |
| `score` | number | no | |
| `rank` | int | no | rank within the debate when the format uses it |
| `ghost` | bool | yes | iron-man/duplicate score that does not count for the speaker tab |
| `criteria` | list | no | `{name, score}` per score criterion when used |

## `team_standings[]`

`team_id`, `rank` (int), `rank_tied` (bool), and `metrics`: an object of the
tab's metrics keyed by Tabbycat metric key (e.g. `wins`, `points`,
`speaks_sum`, `speaks_avg`, `draw_strength`, `margin_sum`), with numbers as
values. The receiver stores the metrics as they are and shows the ones it
knows.

## `speaker_standings[]`

`speaker_id`, `speaker_category_id` (null for the open tab), `rank`,
`rank_tied`, `metrics` (e.g. `total`, `average`, `stddev`, `count`;
`replies_avg` for the reply tab, sent as a separate entry with
`kind: "reply"`; ordinary entries have `kind: "substantive"`).

## `breaks[]`

`break_category_id`, `team_id`, `rank` (rank on the tab), `break_rank`
(position in the break, null if not breaking), `remark` (Tabbycat remark code
or null). How far a team got in elimination rounds is derived from
`debates` in elimination rounds.

## People

Speakers and adjudicators are matched to a **Person** in Databáza SDA:

1. For adjudicators, the same order as the feedback endpoint (merge alias,
   `judge_profile_id`, email, unique name).
2. For speakers, by email (primary or additional) and then a unique
   accent-insensitive name; otherwise a new Person is created.
3. The Tabbycat speaker ID is stored as an identifier
   `tabbycat-sda:speaker:<id>` so re-exports of the same tournament always
   resolve to the same Person, even after staff corrected a match by hand.

## Privacy

The payload carries only what the results need: names, optional emails,
team and institution, results and motions. No phone numbers, gender,
pronouns, URLs, IP addresses or private URLs. What becomes public is decided
in Databáza SDA (publication settings, per-tournament and per-person hiding,
and the `anonymous` flag), never by the payload.

## Example (shortened)

```json
{
  "source_system": "tabbycat-sda",
  "version": 1,
  "generated_at": "2026-11-21T18:00:00Z",
  "tournament": {
    "id": 349, "slug": "SN261-2", "name": "Začiatočnícky turnaj - Martinská",
    "season": "2026/2027", "league": "SDL", "league_slug": "sdl",
    "format": {"teams_per_debate": 2, "speakers_per_team": 3,
               "reply_speeches": false, "uses_cross_examination": true}
  },
  "institutions": [{"id": 12, "name": "Gymnázium Martinská", "code": "GMart", "region": "Západ"}],
  "break_categories": [{"id": 4, "slug": "open", "name": "Open", "is_general": true, "break_size": 4}],
  "speaker_categories": [],
  "teams": [{
    "id": 501, "name": "GMart A", "institution_id": 12, "break_category_ids": [4],
    "season_team": {"id": 77, "name": "GMart A"},
    "speakers": [{"id": 9001, "name": "Eva Nová", "email": null, "anonymous": false, "speaker_category_ids": []}]
  }],
  "adjudicators": [{"id": 301, "name": "Peter Kováč", "email": "peter@example.com",
                    "institution_id": null, "anonymous": false, "trainee": false,
                    "independent": true, "adj_core": false, "judge_profile_id": "judge-77"}],
  "rounds": [{"id": 1201, "seq": 1, "name": "Kolo 1", "abbreviation": "K1", "stage": "preliminary",
              "silent": false, "motions": [{"id": 88, "seq": 1, "reference": "Školy", "text": "...", "info_slide": ""}]}],
  "debates": [{
    "id": 7001, "round_id": 1201, "motion_id": 88, "forfeit": false,
    "adjudicators": [{"adjudicator_id": 301, "role": "chair"}],
    "teams": [{
      "team_id": 501, "side": 0, "side_name": "Afirmácia", "win": true, "score": 213.5,
      "votes_given": 1, "votes_possible": 1,
      "speakers": [{"speaker_id": 9001, "position": 1, "reply": false, "score": 71.5, "ghost": false}],
      "cross_examination": [{"name": "Krížové otázky", "score": 4}]
    }]
  }],
  "team_standings": [{"team_id": 501, "rank": 1, "rank_tied": false, "metrics": {"wins": 3, "speaks_sum": 640.5}}],
  "speaker_standings": [{"speaker_id": 9001, "speaker_category_id": null, "kind": "substantive",
                         "rank": 1, "rank_tied": false, "metrics": {"total": 214.5, "average": 71.5}}],
  "breaks": [{"break_category_id": 4, "team_id": 501, "rank": 1, "break_rank": 1, "remark": null}]
}
```

## How the receiver stores it

- Results attach to the same `Tournament` row the feedback import uses
  (`source_system` + Tabbycat ID). The tournament gains dates, format, the
  break-tournament data and a pointer to its current snapshot.
- Teams, speakers (`TeamMember` → `Person`), adjudicators
  (`TournamentAdjudicator` → the judge's `Person`), rounds, motions, debates,
  sides, speeches, panels, standings and break results are stored in
  `registry/results_models.py`. Standings keep the sender's metrics as JSON.
- The import log (`ResultsImportEvent`) keeps **only a summary**: tournament,
  version and counts. It holds no names, emails or scores. The idempotency
  hash still covers the whole payload.
- Every reference in the payload is checked. One broken reference rejects the
  whole snapshot with the field path (e.g. `debates[0].teams[0].team_id`),
  and nothing is stored.
- Imported rows are read-only in the admin. Corrections are made in Tabbycat
  and exported again.

## Clarifications from the sender

These were agreed while implementing the sender (slovakdebate/tabbycat#8). The
receiver follows them.

1. **Optional fields are always present.** They are `null` when unknown, and
   lists are empty rather than missing. `criteria` and `cross_examination`
   are always lists, and a speech's `rank` is `null` when unused.
2. **`adjudicators[].judge_profile_id`** is currently always `null`; the fork
   keeps no mapping to Databáza SDA profiles. Adjudicators are matched like
   feedback targets without an ID (email, then a unique name).
3. **Reply speeches** keep Tabbycat's raw `position` (e.g. `4` in a
   three-speaker format) with `reply: true`.
4. **`tournament.season`** is the Breaks season label or `null`. When it is
   `null`, the receiver derives the season from the round dates or
   `generated_at`.
5. **`tournament.break_tournament`** is
   `{id, counts_for_break, frozen_at, region: {id, name, slug} | null, season: {id, slug, name}}`.
6. **Standings:**
   - `rank` is `null` (and `rank_tied` `false`) for speakers who are
     ineligible under the missed-debates rule.
   - Metric values that are not numbers (`"n/a"`, NaN) are sent as `null`.
   - Entries are ordered by rank, then ID.
   - The reply tab uses `replies_avg`, `replies_stddev` and `replies_count`.
7. **`teams[]` includes every team**, bye-type teams too, so that debate
   references resolve. The tabs leave bye teams out.
8. **`adjudicators[]`** lists the tournament's adjudicators plus shared
   (tournament-less) adjudicators who sat on an exported panel.
9. **`debates[].motion_id`** is `null` when the ballot's motion is not
   attached to a round in `rounds[]`.
10. **`side_name`** is rendered in Slovak with a capital first letter (e.g.
    `Súhlas`).
11. A sender-side example generated from its test fixture is in the
    Tabbycat repository at `docs/features/dr-results-payload-example.json`;
    the receiver's tests use it as a fixture.
