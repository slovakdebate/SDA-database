import csv
import math
import re
import unicodedata
import zlib
from dataclasses import dataclass, field
from datetime import date, datetime, time, timezone as datetime_timezone
from pathlib import Path

from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify
from openpyxl import load_workbook

from .models import JudgeActivityStat, JudgeActivityTournament, JudgeProfile, JudgeProfileMergeAlias
from .seasons import season_name_for_date
from .tournament_catalog import suggest_assignment, tournament_for_activity
from .services import (
    assign_activity_catalog_if_known,
    normalize_person_name,
    resolve_merged_judge_profile,
    update_judge_activity,
)


LEGACY_ACTIVITY_SOURCE_SYSTEM = "legacy-referee-table"
DEFAULT_CURRENT_REFEREE_SEASON = "2025/2026"


class RefereeActivityImportError(ValueError):
    pass


@dataclass(frozen=True)
class RefereeActivityRow:
    row_number: int
    name: str
    normalized_name: str
    count: int


@dataclass(frozen=True)
class RefereeActivityCalendarEvent:
    summary: str
    starts_on: date
    season: str
    codes: frozenset[str]
    normalized_summary: str


@dataclass(frozen=True)
class RefereeActivityTournamentData:
    sheet_name: str
    season: str
    source_code: str
    code: str
    kind: str
    league: str
    tournament_name: str
    tournament_short_name: str
    starts_on: date | None
    rows: tuple[RefereeActivityRow, ...]

    @property
    def debate_count(self):
        return sum(row.count for row in self.rows)


@dataclass
class RefereeActivityImportSummary:
    commit: bool
    seasons: set[str] = field(default_factory=set)
    tournament_count: int = 0
    stat_count: int = 0
    debate_count: int = 0
    matched_profile_count: int = 0
    created_profile_names: list[str] = field(default_factory=list)
    created_tournament_count: int = 0
    updated_tournament_count: int = 0
    written_stat_count: int = 0


def _normal_label(value):
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(character for character in text if not unicodedata.combining(character))
    text = re.sub(r"[^0-9A-Za-z]+", " ", text.casefold())
    return " ".join(text.split())


def _clean_text(value):
    return re.sub(r"\s+", " ", str(value or "").strip())


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and not math.isnan(value)


def _positive_int(value):
    if not _is_number(value) or value <= 0:
        return 0
    rounded = int(value)
    if rounded != value:
        raise RefereeActivityImportError(f"Počet debát musí byť celé číslo: {value!r}")
    return rounded


def _school_year_for_date(value):
    return season_name_for_date(value)


def _season_end_year(season):
    match = re.fullmatch(r"(\d{4})/(\d{4})", season)
    if not match:
        return None
    return int(match.group(2))


def _date_to_datetime(value):
    if value is None:
        return None
    return datetime.combine(value, time(hour=12), tzinfo=datetime_timezone.utc)


def _parse_ics_datetime(value):
    if not value:
        return None
    raw = value[:8]
    if not re.fullmatch(r"\d{8}", raw):
        return None
    return datetime.strptime(raw, "%Y%m%d").date()


def _unescape_ics(value):
    return (
        value.replace("\\n", " ")
        .replace("\\,", ",")
        .replace("\\;", ";")
        .replace("\\\\", "\\")
    )


def _is_final_summary(summary):
    normalized = _normal_label(summary)
    return (
        "finale slovenskej debatnej ligy" in normalized
        and "konzultacia" not in normalized
        and "finalova debata" not in normalized
    )


def parse_activity_calendar_events(path):
    if not path:
        return []
    lines = []
    for raw_line in Path(path).read_text(encoding="utf-8").splitlines():
        if raw_line.startswith((" ", "\t")) and lines:
            lines[-1] += raw_line[1:]
        else:
            lines.append(raw_line)

    events = []
    current = None
    for line in lines:
        if line == "BEGIN:VEVENT":
            current = {}
            continue
        if line == "END:VEVENT":
            if current:
                starts_on = _parse_ics_datetime(current.get("DTSTART", ""))
                summary = _unescape_ics(current.get("SUMMARY", ""))
                if starts_on and summary:
                    codes = {
                        code.upper()
                        for code in re.findall(r"\(([A-Za-z]{1,5}\d{2,3})\b", summary)
                    }
                    if _is_final_summary(summary):
                        codes.add(f"FSDL{str(starts_on.year)[-2:]}")
                    events.append(
                        RefereeActivityCalendarEvent(
                            summary=summary,
                            starts_on=starts_on,
                            season=_school_year_for_date(starts_on),
                            codes=frozenset(codes),
                            normalized_summary=_normal_label(summary),
                        )
                    )
            current = None
            continue
        if current is not None and ":" in line:
            key, value = line.split(":", 1)
            key = key.split(";", 1)[0]
            if key in {"SUMMARY", "DTSTART"}:
                current[key] = value
    return events


def _season_from_sheet_name(sheet_name):
    match = re.fullmatch(r"\s*(\d{4})-(\d{4})\s*", sheet_name)
    if match:
        return f"{match.group(1)}/{match.group(2)}"
    return _clean_text(sheet_name)


def _season_sort_key(season):
    match = re.search(r"(\d{4})\D+(\d{4})", season)
    if not match:
        return (0, season)
    return (int(match.group(1)), int(match.group(2)))


def _season_activity_datetime(season, now=None):
    now = now or timezone.now()
    match = re.search(r"(\d{4})\D+(\d{4})", season)
    if not match:
        return now
    end_year = int(match.group(2))
    season_end = datetime(end_year, 6, 30, 12, tzinfo=datetime_timezone.utc)
    return min(season_end, now)


def _find_tournament_layout(sheet):
    for row in range(1, min(sheet.max_row, 8) + 1):
        for column in range(1, sheet.max_column + 1):
            value = sheet.cell(row=row, column=column).value
            if not isinstance(value, str):
                continue
            compact = _normal_label(value).replace(" ", "")
            if "turnaj" in compact and "sezon" in compact:
                return {
                    "header_row": row,
                    "code_row": row + 1,
                    "data_start_row": row + 3,
                    "start_column": column,
                }
    return None


def _ordinal(value):
    return f"{value}."


def _short_regional_label(order, league):
    region_names = {
        "Západ": "západ",
        "Stred": "stred",
        "Východ": "východ",
    }
    return f"{_ordinal(order)} {region_names[league]}"


def _classify_tournament_code(code, season):
    normalized = _normal_label(code)
    compact = normalized.replace(" ", "")
    upper_code = _clean_text(code).upper()

    if not code or compact in {"rs", "turnaje"}:
        return None
    if "seminar" in normalized and "rozh" in normalized:
        return None
    if upper_code == "FSDL":
        return {
            "kind": "final",
            "league": "FSDL",
            "name": f"Finále Slovenskej debatnej ligy {season}",
            "short": "finále",
        }
    if re.fullmatch(r"SN\d+", upper_code):
        return {
            "kind": "beginner",
            "league": "Neligové",
            "name": f"Začiatočnícky seminár {upper_code} {season}",
            "short": "začiatočnícky",
        }
    if re.fullmatch(r"SC\d+", upper_code) or "celoslovak" in normalized or re.match(r"^\d+csonline", compact):
        return {
            "kind": "national",
            "league": "Neligové",
            "name": f"Celoslovenský turnaj {_clean_text(code)} {season}",
            "short": "celoslovák",
        }
    if "zac" in normalized or re.match(r"^\d+zaconline", compact):
        return {
            "kind": "beginner",
            "league": "Neligové",
            "name": f"Začiatočnícky seminár {_clean_text(code)} {season}",
            "short": "začiatočnícky",
        }

    region_match = re.fullmatch(r"(\d+)([ZSV])", upper_code)
    if not region_match:
        region_match = re.match(r"^(\d+)([zsv])ronline", compact)
    if region_match:
        order = region_match.group(1)
        region_code = region_match.group(2).upper()
        region_names = {
            "Z": ("západoslovenský", "Západ"),
            "S": ("stredoslovenský", "Stred"),
            "V": ("východoslovenský", "Východ"),
        }
        adjective, league = region_names[region_code]
        return {
            "kind": "regional",
            "league": league,
            "name": f"{_ordinal(order)} {adjective} turnaj {season}",
            "order": order,
            "short": _short_regional_label(order, league),
        }

    return None


def _code_from_event(event, classification, fallback_code):
    prefixes = {
        "final": "FSDL",
        "national": "SC",
        "beginner": "SN",
        "regional": {
            "Západ": "SZ",
            "Stred": "SS",
            "Východ": "SV",
        }.get(classification["league"], ""),
    }
    prefix = prefixes.get(classification["kind"], "")
    for code in sorted(event.codes):
        if code.startswith(prefix):
            return code
    return fallback_code


def _summary_matches_order(normalized_summary, order):
    order_tokens = {
        "1": ("1", "prvy", "prva", "prve"),
        "2": ("2", "druhy", "druha", "druhe"),
        "3": ("3", "treti", "tretia", "tretie"),
        "4": ("4", "stvrty", "stvrta", "stvrte"),
    }
    return any(
        re.search(rf"\b{re.escape(token)}\b", normalized_summary)
        for token in order_tokens.get(str(order), (str(order),))
    )


def _match_activity_calendar_event(raw_code, season, classification, calendar_events):
    upper_code = _clean_text(raw_code).upper()
    code_matches = [
        event
        for event in calendar_events
        if event.season == season and upper_code and upper_code in event.codes
    ]
    if len(code_matches) == 1:
        return code_matches[0]

    candidates = [event for event in calendar_events if event.season == season]
    kind = classification["kind"]
    if kind == "final":
        candidates = [event for event in candidates if _is_final_summary(event.summary)]
    elif kind == "national":
        candidates = [
            event
            for event in candidates
            if "celoslovensk" in event.normalized_summary
            and "zaciat" not in event.normalized_summary
            and "jdl" not in event.normalized_summary
        ]
    elif kind == "beginner":
        candidates = [
            event
            for event in candidates
            if ("zaciat" in event.normalized_summary or "novac" in event.normalized_summary)
            and "debatia" not in event.normalized_summary
            and "jdl" not in event.normalized_summary
        ]
    elif kind == "regional":
        region_token = {
            "Západ": "zapad",
            "Stred": "stred",
            "Východ": "vychod",
        }.get(classification["league"], "")
        order = classification.get("order", "")
        candidates = [
            event
            for event in candidates
            if region_token in event.normalized_summary
            and (not order or _summary_matches_order(event.normalized_summary, order))
            and "debatia" not in event.normalized_summary
            and "jdl" not in event.normalized_summary
        ]
    if len(candidates) == 1:
        return candidates[0]
    return None


def _short_label_from_event(event, classification):
    normalized = event.normalized_summary if event else ""
    kind = classification["kind"]
    if kind == "final":
        return "finále"
    if kind == "national":
        return "celoslovák"
    if kind == "beginner":
        if "seminar" in normalized:
            return "začiatočnícky seminár"
        if "turnaj" in normalized:
            return "začiatočnícky turnaj"
        return classification["short"]
    if kind == "regional":
        return classification["short"]
    return classification["short"]


def _canonical_tournament_data(raw_code, season, classification, calendar_events):
    event = _match_activity_calendar_event(raw_code, season, classification, calendar_events)
    code = _clean_text(raw_code).upper()
    if event:
        code = _code_from_event(event, classification, code)
    short = _short_label_from_event(event, classification) if event else classification["short"]
    name = event.summary if event else classification["name"]
    return {
        "code": code,
        "name": name,
        "short_name": f"{code} · {short}"[:80],
        "starts_on": event.starts_on if event else None,
    }


def parse_referee_activity_workbook(path, *, calendar_ics_path=None, only_season=None):
    workbook = load_workbook(Path(path), data_only=True, read_only=False)
    calendar_events = parse_activity_calendar_events(calendar_ics_path) if calendar_ics_path else []
    tournaments = []
    for sheet in workbook.worksheets:
        season = _season_from_sheet_name(sheet.title)
        if only_season and season != only_season:
            continue
        layout = _find_tournament_layout(sheet)
        if layout is None:
            continue

        for column in range(layout["start_column"], sheet.max_column + 1):
            raw_code = sheet.cell(row=layout["code_row"], column=column).value
            code = _clean_text(raw_code)
            classification = _classify_tournament_code(code, season)
            if classification is None:
                continue
            canonical = _canonical_tournament_data(
                code, season, classification, calendar_events
            )

            rows = []
            for row_number in range(layout["data_start_row"], sheet.max_row + 1):
                name = _clean_text(sheet.cell(row=row_number, column=1).value)
                if not name:
                    continue
                count = _positive_int(sheet.cell(row=row_number, column=column).value)
                if not count:
                    continue
                normalized_name = normalize_person_name(name)
                if normalized_name:
                    rows.append(
                        RefereeActivityRow(
                            row_number=row_number,
                            name=name,
                            normalized_name=normalized_name,
                            count=count,
                        )
                    )

            if rows:
                tournaments.append(
                    RefereeActivityTournamentData(
                        sheet_name=sheet.title,
                        season=season,
                        source_code=code,
                        code=canonical["code"],
                        kind=classification["kind"],
                        league=classification["league"],
                        tournament_name=canonical["name"],
                        tournament_short_name=canonical["short_name"],
                        starts_on=canonical["starts_on"],
                        rows=tuple(rows),
                    )
                )
    return tournaments


def _profile_name_maps():
    profile_map = {}
    for judge in JudgeProfile.objects.only("id", "public_id", "name", "active", "notes"):
        normalized = normalize_person_name(judge.name)
        if normalized:
            profile_map.setdefault(normalized, set()).add(judge.pk)

    alias_map = {}
    for alias in JudgeProfileMergeAlias.objects.select_related("target_profile").only(
        "source_name", "target_profile"
    ):
        normalized = normalize_person_name(alias.source_name)
        if normalized:
            alias_map.setdefault(normalized, set()).add(resolve_merged_judge_profile(alias.target_profile).pk)
    return profile_map, alias_map


def _resolve_profile_plan(tournaments, current_season):
    profile_map, alias_map = _profile_name_maps()
    required_names = {}
    active_seasons_by_name = {}
    for tournament in tournaments:
        for row in tournament.rows:
            required_names.setdefault(row.normalized_name, row.name)
            active_seasons_by_name.setdefault(row.normalized_name, set()).add(tournament.season)

    plan = {}
    ambiguous = []
    all_profile_ids = {
        profile_id
        for profile_ids in profile_map.values()
        for profile_id in profile_ids
    } | {
        profile_id
        for profile_ids in alias_map.values()
        for profile_id in profile_ids
    }
    profiles_by_id = {
        judge.pk: resolve_merged_judge_profile(judge)
        for judge in JudgeProfile.objects.filter(pk__in=all_profile_ids)
    }

    for normalized_name, display_name in required_names.items():
        candidate_ids = set()
        candidate_ids.update(profile_map.get(normalized_name, set()))
        candidate_ids.update(alias_map.get(normalized_name, set()))
        resolved_ids = {
            profiles_by_id[profile_id].pk
            for profile_id in candidate_ids
            if profile_id in profiles_by_id and profiles_by_id[profile_id] is not None
        }
        if len(resolved_ids) > 1:
            candidate_names = [
                profiles_by_id[profile_id].name
                for profile_id in sorted(candidate_ids)
                if profile_id in profiles_by_id
            ]
            ambiguous.append((display_name, candidate_names))
        elif len(resolved_ids) == 1:
            plan[normalized_name] = next(iter(resolved_ids))
        else:
            plan[normalized_name] = None

    if ambiguous:
        details = "; ".join(
            f"{name}: {', '.join(candidates)}" for name, candidates in ambiguous
        )
        raise RefereeActivityImportError(f"Nejednoznačné profily podľa mena: {details}")

    created_names = [
        required_names[normalized_name]
        for normalized_name, profile_id in plan.items()
        if profile_id is None
    ]
    return plan, required_names, active_seasons_by_name, created_names


def _source_tournament_id(season, code):
    digest = zlib.crc32(f"{LEGACY_ACTIVITY_SOURCE_SYSTEM}:{season}:{code}".encode("utf-8"))
    return digest or 1


def _source_season_id(season):
    return season.replace("/", "-")


def _source_break_tournament_id(code):
    return slugify(code)[:120] or str(_source_tournament_id("code", code))


def _report_rows(report_path, tournaments, created_names):
    if report_path is None:
        return
    with Path(report_path).open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["type", "season", "tournament", "name", "count"],
        )
        writer.writeheader()
        for tournament in tournaments:
            writer.writerow(
                {
                    "type": "tournament",
                    "season": tournament.season,
                    "tournament": tournament.code,
                    "name": tournament.tournament_name,
                    "count": tournament.debate_count,
                }
            )
        for name in created_names:
            writer.writerow(
                {
                    "type": "created_profile",
                    "season": "",
                    "tournament": "",
                    "name": name,
                    "count": "",
                }
            )


def import_referee_activity_workbook(
    path,
    *,
    commit=False,
    current_season=DEFAULT_CURRENT_REFEREE_SEASON,
    report_path=None,
    calendar_ics_path=None,
    only_season=None,
):
    tournaments = parse_referee_activity_workbook(
        path,
        calendar_ics_path=calendar_ics_path,
        only_season=only_season,
    )
    if not tournaments:
        raise RefereeActivityImportError("V zošite sa nenašli žiadne importovateľné turnajové stĺpce.")

    profile_plan, display_names, seasons_by_name, created_names = _resolve_profile_plan(
        tournaments, current_season
    )
    summary = RefereeActivityImportSummary(
        commit=commit,
        seasons={tournament.season for tournament in tournaments},
        tournament_count=len(tournaments),
        stat_count=sum(len(tournament.rows) for tournament in tournaments),
        debate_count=sum(tournament.debate_count for tournament in tournaments),
        matched_profile_count=sum(1 for profile_id in profile_plan.values() if profile_id is not None),
        created_profile_names=created_names,
    )

    _report_rows(report_path, tournaments, created_names)
    if not commit:
        return summary

    with transaction.atomic():
        profiles_by_name = {}
        existing_profiles = {
            judge.pk: judge
            for judge in JudgeProfile.objects.select_for_update().filter(
                pk__in=[profile_id for profile_id in profile_plan.values() if profile_id]
            )
        }
        for normalized_name, profile_id in profile_plan.items():
            if profile_id is not None:
                profiles_by_name[normalized_name] = existing_profiles[profile_id]
                continue
            display_name = display_names[normalized_name]
            profile = JudgeProfile.objects.create(
                name=display_name,
                active=current_season in seasons_by_name.get(normalized_name, set()),
            )
            profiles_by_name[normalized_name] = profile

        if current_season in summary.seasons:
            JudgeActivityTournament.objects.select_for_update().filter(
                source_system=LEGACY_ACTIVITY_SOURCE_SYSTEM,
                season=current_season,
            ).delete()

        for tournament_data in tournaments:
            defaults = {
                "source_tournament_id": _source_tournament_id(tournament_data.season, tournament_data.code),
                "season_slug": slugify(tournament_data.season)[:120] or _source_season_id(tournament_data.season),
                "season_name": f"Historické debaty {tournament_data.season}",
                "league": tournament_data.league,
                "tournament_slug": slugify(f"{tournament_data.season}-{tournament_data.code}")[:120],
                "tournament_name": tournament_data.tournament_name,
                "tournament_short_name": tournament_data.tournament_short_name,
                "tournament_season": tournament_data.season[:40],
                "is_fsdl": tournament_data.kind == "final",
                "counts_for_break": True,
                "frozen_at": _date_to_datetime(tournament_data.starts_on)
                or _season_activity_datetime(tournament_data.season),
            }
            activity_tournament, created = JudgeActivityTournament.objects.get_or_create(
                source_system=LEGACY_ACTIVITY_SOURCE_SYSTEM,
                source_season_id=_source_season_id(tournament_data.season),
                source_break_tournament_id=_source_break_tournament_id(tournament_data.code),
                defaults={**defaults, "season": tournament_data.season[:40]},
            )
            if created:
                summary.created_tournament_count += 1
            else:
                changed_fields = []
                for field_name, value in defaults.items():
                    if getattr(activity_tournament, field_name) != value:
                        setattr(activity_tournament, field_name, value)
                        changed_fields.append(field_name)
                if not activity_tournament.season:
                    activity_tournament.season = tournament_data.season[:40]
                    changed_fields.append("season")
                if changed_fields:
                    activity_tournament.save(update_fields=[*changed_fields, "updated_at"])
                summary.updated_tournament_count += 1
            assign_activity_catalog_if_known(
                activity_tournament,
                league_name="SDL",
                season_name=tournament_data.season,
                region_name=tournament_data.league,
            )
            tournament, tournament_created = tournament_for_activity(activity_tournament)
            suggest_assignment(
                tournament,
                season_name=tournament_data.season,
                league_name="SDL",
                region_name=tournament_data.league,
                is_fsdl=activity_tournament.is_fsdl,
                created=tournament_created,
            )

            JudgeActivityStat.objects.filter(activity_tournament=activity_tournament).delete()
            stats_by_profile = {}
            for row in tournament_data.rows:
                profile = profiles_by_name[row.normalized_name]
                values = stats_by_profile.setdefault(
                    profile.pk,
                    {
                        "profile": profile,
                        "source_name": row.name,
                        "count": 0,
                    },
                )
                values["count"] += row.count

            stats = [
                JudgeActivityStat(
                    activity_tournament=activity_tournament,
                    judge_profile=values["profile"],
                    source_name=values["source_name"],
                    unknown_count=0 if tournament_data.kind == "final" else values["count"],
                    fsdl_count=values["count"] if tournament_data.kind == "final" else 0,
                    total_count=0 if tournament_data.kind == "final" else values["count"],
                )
                for values in stats_by_profile.values()
            ]
            JudgeActivityStat.objects.bulk_create(stats)
            summary.written_stat_count += len(stats)

            for values in stats_by_profile.values():
                update_judge_activity(
                    values["profile"],
                    activity_tournament.frozen_at,
                    activate=False,
                )

    return summary
