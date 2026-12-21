import csv
import re
import unicodedata
import zlib
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone as datetime_timezone
from pathlib import Path

from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify
from openpyxl import load_workbook
from openpyxl.utils.cell import column_index_from_string, get_column_letter, range_boundaries

from .accreditation_date_import import (
    DERIVED_ACCREDITATION_DATE_SOURCE_CODE,
    MANUAL_ACCREDITATION_DATE_SOURCE_CODE,
)
from .models import (
    JudgeAccreditationMilestone,
    JudgeActivityRoundRecord,
    JudgeActivityStat,
    JudgeActivityTournament,
    JudgeProfile,
)
from .referee_activity_import import (
    LEGACY_ACTIVITY_SOURCE_SYSTEM,
    _clean_text,
    _normal_label,
    _profile_name_maps,
    _source_break_tournament_id,
    _source_season_id,
)
from .seasons import season_name_for_date
from .tournament_catalog import suggest_assignment, tournament_for_activity
from .services import (
    assign_activity_catalog_if_known,
    assign_milestone_seasons,
    normalize_person_name,
    resolve_merged_judge_profile,
    update_judge_activity,
)


REFEREE_OFFICIALS_SOURCE_SYSTEM = JudgeAccreditationMilestone.SOURCE_REFEREE_OFFICIALS
# Milestones written by the curated accreditation-date batches. They carry this
# importer's source_system but are not derived from the workbook, so a re-import
# must not delete them.
CURATED_MILESTONE_SOURCE_CODES = (
    MANUAL_ACCREDITATION_DATE_SOURCE_CODE,
    DERIVED_ACCREDITATION_DATE_SOURCE_CODE,
)
OFFICIALS_SHEET_NAME = "hlavná"
OFFICIALS_TABLE_NAME = "Roz_master"
LATEST_COMPLETE_OFFICIALS_SEASON = "2024/2025"
PENDING_OFFICIALS_SEASON = "2025/2026"


class RefereeOfficialsImportError(ValueError):
    pass


@dataclass(frozen=True)
class CalendarEvent:
    summary: str
    starts_on: date
    season: str
    codes: frozenset[str]
    normalized_summary: str


@dataclass(frozen=True)
class OfficialsRound:
    row_number: int
    name: str
    normalized_name: str
    round_number: int
    raw_value: str
    observed_level: int | None
    attended_without_judging: bool
    source_column: int
    source_column_header: str


@dataclass(frozen=True)
class OfficialsTournament:
    source_code: str
    code: str
    season: str
    label: str
    kind: str
    league: str
    tournament_name: str
    tournament_short_name: str
    starts_on: date | None
    source_columns: tuple[int, ...]
    rounds: tuple[OfficialsRound, ...]
    calendar_summary: str = ""

    @property
    def judged_round_count(self):
        return sum(1 for row in self.rounds if row.observed_level is not None)

    @property
    def attendance_count(self):
        return sum(1 for row in self.rounds if row.attended_without_judging)


@dataclass
class RefereeOfficialsImportSummary:
    commit: bool
    seasons: set[str] = field(default_factory=set)
    tournament_count: int = 0
    round_record_count: int = 0
    judged_round_count: int = 0
    attendance_count: int = 0
    milestone_count: int = 0
    matched_profile_count: int = 0
    created_profile_names: list[str] = field(default_factory=list)
    created_tournament_count: int = 0
    updated_tournament_count: int = 0
    written_stat_count: int = 0
    written_round_record_count: int = 0
    written_milestone_count: int = 0
    calendar_matched_count: int = 0
    calendar_unmatched_codes: list[str] = field(default_factory=list)
    invalid_values: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class _TournamentColumn:
    source_code: str
    round_number: int
    source_column: int
    source_column_header: str
    label: str
    season: str


def _normalize_search(value):
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(character for character in text if not unicodedata.combining(character))
    text = re.sub(r"[^0-9a-zA-Z]+", " ", text.casefold())
    return " ".join(text.split())


def _school_year_for_date(value):
    return season_name_for_date(value)


def _date_to_datetime(value):
    if value is None:
        return None
    return datetime.combine(value, time(hour=12), tzinfo=datetime_timezone.utc)


def _source_tournament_id(season, code):
    digest = zlib.crc32(f"{LEGACY_ACTIVITY_SOURCE_SYSTEM}:{season}:{code}".encode("utf-8"))
    return digest or 1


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


def parse_calendar_events(path):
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
                    codes = {code.upper() for code in re.findall(r"\(([A-Za-z]{1,5}\d{2,3})\b", summary)}
                    if _is_final_summary(summary):
                        codes.add(f"FSDL{str(starts_on.year)[-2:]}")
                    events.append(
                        CalendarEvent(
                            summary=summary,
                            starts_on=starts_on,
                            season=_school_year_for_date(starts_on),
                            codes=frozenset(codes),
                            normalized_summary=_normalize_search(summary),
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


def _is_final_summary(summary):
    normalized = _normalize_search(summary)
    return (
        "finale slovenskej debatnej ligy" in normalized
        and "konzultacia" not in normalized
        and "finalova debata" not in normalized
    )


def _table_bounds(sheet):
    if OFFICIALS_TABLE_NAME not in sheet.tables:
        raise RefereeOfficialsImportError(f"V sheete {OFFICIALS_SHEET_NAME!r} chýba tabuľka {OFFICIALS_TABLE_NAME!r}.")
    return range_boundaries(sheet.tables[OFFICIALS_TABLE_NAME].ref)


def _season_from_debate_header(header):
    match = re.fullmatch(r"deb\s+(\d{2})[_-](\d{2})", _clean_text(header), flags=re.I)
    if not match:
        return None
    return f"20{match.group(1)}/20{match.group(2)}"


def _header_column_index(headers, header):
    for column, value in headers.items():
        if value == header:
            return column
    return None


def _season_bands(sheet, min_col, header_row):
    headers = {column: _clean_text(sheet.cell(header_row, column).value) for column in range(min_col, sheet.max_column + 1)}
    bands = []
    data_row = header_row + 1
    for column, header in headers.items():
        season = _season_from_debate_header(header)
        if season is None:
            continue
        formula = str(sheet.cell(data_row, column).value or "")
        range_match = re.search(r"\b([A-Z]{1,3})\d+:([A-Z]{1,3})\d+\b", formula)
        if range_match:
            start_col = column_index_from_string(range_match.group(1))
            end_col = column_index_from_string(range_match.group(2))
            bands.append((start_col, end_col, season))
            continue
        structured_match = re.search(r"\[([^][]+)\]:\[([^][]+)\]", formula)
        if structured_match:
            start_col = _header_column_index(headers, structured_match.group(1))
            end_col = _header_column_index(headers, structured_match.group(2))
            if start_col and end_col:
                bands.append((start_col, end_col, season))
    return sorted(bands)


def _season_for_column(column, code, bands):
    for start_col, end_col, season in bands:
        if start_col <= column <= end_col:
            return season
    if code.upper().startswith("FSDL"):
        previous = [band for band in bands if band[1] < column]
        if previous:
            return previous[-1][2]
    match = re.search(r"(\d{2})", code)
    if match:
        year = 2000 + int(match.group(1))
        return f"{year - 1}/{year}"
    return ""


def _row18_group_map(sheet, raw_start_col, max_col):
    group_by_column = {}
    for cell_range in sheet.merged_cells.ranges:
        if cell_range.min_row <= 18 <= cell_range.max_row and cell_range.max_col >= raw_start_col:
            columns = tuple(range(cell_range.min_col, cell_range.max_col + 1))
            for column in columns:
                if column <= max_col:
                    group_by_column[column] = columns
    return group_by_column


def _parse_source_header(header):
    text = _clean_text(header).upper()
    match = re.fullmatch(r"([A-Z]{2,5}\d{2,3})-(\d+)", text)
    if match:
        return match.group(1), match.group(2)
    if re.fullmatch(r"[A-Z]{2,5}\d{2,3}", text):
        return text, ""
    return None, ""


def _raw_start_column(sheet, min_col, max_col, header_row):
    for column in range(min_col, max_col + 1):
        code, _round = _parse_source_header(sheet.cell(header_row, column).value)
        if code:
            return column
    return None


def _column_groups(sheet, min_col, max_col, header_row, bands):
    raw_start = _raw_start_column(sheet, min_col, max_col, header_row)
    if raw_start is None:
        return []

    group_by_column = _row18_group_map(sheet, raw_start, max_col)
    consumed = set()
    groups = []
    column = raw_start
    while column <= max_col:
        if column in consumed:
            column += 1
            continue
        code, _round = _parse_source_header(sheet.cell(header_row, column).value)
        if not code:
            column += 1
            continue

        candidate_columns = group_by_column.get(column, (column,))
        parsed = []
        for candidate in candidate_columns:
            candidate_code, _candidate_round = _parse_source_header(sheet.cell(header_row, candidate).value)
            if candidate_code:
                parsed.append((candidate, candidate_code))

        if len({candidate_code for _candidate, candidate_code in parsed}) == 1:
            selected_columns = [candidate for candidate, _candidate_code in parsed]
        elif len(candidate_columns) > 1:
            selected_columns = [
                candidate
                for candidate, candidate_code in parsed
                if candidate_code == code
            ]
        else:
            selected_columns = [column]
            next_column = column + 1
            while next_column <= max_col:
                next_code, _next_round = _parse_source_header(sheet.cell(header_row, next_column).value)
                if next_code != code:
                    break
                selected_columns.append(next_column)
                next_column += 1

        label = _clean_text(sheet.cell(18, min(selected_columns)).value)
        if not label:
            label = _clean_text(sheet.cell(18, column).value)
        season = _season_for_column(min(selected_columns), code, bands)
        for index, selected_column in enumerate(selected_columns, start=1):
            header = _clean_text(sheet.cell(header_row, selected_column).value)
            groups.append(
                _TournamentColumn(
                    source_code=code,
                    round_number=index,
                    source_column=selected_column,
                    source_column_header=header,
                    label=label,
                    season=season,
                )
            )
            consumed.add(selected_column)
        column += 1

    grouped = defaultdict(list)
    for item in groups:
        grouped[(item.source_code, item.season, item.label)].append(item)
    return [
        tuple(sorted(columns, key=lambda item: item.source_column))
        for columns in grouped.values()
    ]


def _season_end_year(season):
    match = re.fullmatch(r"(\d{4})/(\d{4})", season)
    if not match:
        return None
    return int(match.group(2))


def _canonical_code(source_code, season):
    if source_code.upper().startswith("FSDL"):
        end_year = _season_end_year(season)
        if end_year:
            return f"FSDL{str(end_year)[-2:]}"
    return source_code.upper()


def _classify_group(code, label):
    normalized = _normal_label(f"{code} {label}")
    if code.startswith("FSDL") or "fsdl" in normalized:
        return "final", "FSDL"
    if code.startswith("SC") or "celoslovak" in normalized:
        return "national", "Neligové"
    if code.startswith("SN") or "novac" in normalized or "zaciat" in normalized:
        return "beginner", "Neligové"
    if code.startswith("SS") or "stred" in normalized:
        return "regional", "Stred"
    if code.startswith("SV") or "vychod" in normalized:
        return "regional", "Východ"
    if code.startswith("SZ") or "zapad" in normalized:
        return "regional", "Západ"
    return "other", ""


def _short_label(label, kind, league):
    normalized = _normal_label(label)
    number_match = re.search(r"\b(\d+)\b", normalized)
    prefix = f"{number_match.group(1)}. " if number_match else ""
    if kind == "final":
        return "finále"
    if kind == "national":
        return f"{prefix}celoslovák".strip()
    if kind == "beginner":
        return f"{prefix}začiatočnícky".strip()
    if league == "Stred":
        return f"{prefix}stred".strip()
    if league == "Východ":
        return f"{prefix}východ".strip()
    if league == "Západ":
        return f"{prefix}západ".strip()
    return _clean_text(label).lower()


def _derived_name(code, season, label, kind, league):
    short = _short_label(label, kind, league)
    if kind == "final":
        return f"Finále Slovenskej debatnej ligy {season}"
    if kind == "regional":
        region_names = {
            "Stred": "stredoslovenský",
            "Východ": "východoslovenský",
            "Západ": "západoslovenský",
        }
        number = short.split(".", 1)[0] if "." in short else ""
        if number:
            return f"{number}. {region_names.get(league, league.lower())} turnaj {season}"
    if kind == "national":
        return f"Celoslovenský turnaj {code} {season}"
    if kind == "beginner":
        return f"Začiatočnícky turnaj {code} {season}"
    return f"{code} {season}"


def _matches_order(normalized_summary, order):
    order_tokens = {
        "1": ("1", "prvy", "prva", "prve"),
        "2": ("2", "druhy", "druha", "druhe"),
        "3": ("3", "treti", "tretia", "tretie"),
    }
    return any(
        re.search(rf"\b{re.escape(token)}\b", normalized_summary)
        for token in order_tokens.get(order, (order,))
    )


def _tournament_chronology_dates(tournaments):
    tournaments_by_season = defaultdict(list)
    for order, tournament in enumerate(tournaments):
        tournaments_by_season[tournament.season].append((order, tournament))

    chronology_dates = {}
    for season, season_tournaments in tournaments_by_season.items():
        index = 0
        while index < len(season_tournaments):
            _order, tournament = season_tournaments[index]
            key = (tournament.season, tournament.code)
            if tournament.starts_on:
                chronology_dates[key] = tournament.starts_on
                index += 1
                continue

            run_start = index
            while index < len(season_tournaments) and season_tournaments[index][1].starts_on is None:
                index += 1
            missing_run = season_tournaments[run_start:index]
            previous_date = None
            if run_start > 0:
                previous_tournament = season_tournaments[run_start - 1][1]
                previous_date = chronology_dates.get(
                    (previous_tournament.season, previous_tournament.code)
                )
            next_date = None
            if index < len(season_tournaments):
                next_date = season_tournaments[index][1].starts_on

            if next_date:
                first_date = next_date - timedelta(days=len(missing_run))
                if previous_date and first_date <= previous_date:
                    first_date = previous_date + timedelta(days=1)
            elif previous_date:
                first_date = previous_date + timedelta(days=1)
            else:
                first_date = _season_fallback_date(season)

            for offset, (_missing_order, missing_tournament) in enumerate(missing_run):
                chronology_dates[(missing_tournament.season, missing_tournament.code)] = (
                    first_date + timedelta(days=offset)
                )
    return chronology_dates


def _match_calendar_event(tournament, events):
    by_code = [event for event in events if tournament["code"] in event.codes]
    filtered_code = [
        event
        for event in by_code
        if event.season == tournament["season"] or tournament["code"].startswith("FSDL")
    ]
    if len(filtered_code) == 1:
        return filtered_code[0]

    kind = tournament["kind"]
    league = tournament["league"]
    label = _normal_label(tournament["label"])
    order_match = re.search(r"\b(\d+)\b", label)
    order = order_match.group(1) if order_match else ""
    candidates = [event for event in events if event.season == tournament["season"]]
    if kind == "final":
        candidates = [event for event in candidates if _is_final_summary(event.summary)]
    elif kind == "national":
        candidates = [
            event
            for event in candidates
            if (
                "celoslovensk" in event.normalized_summary
                or ("sdp" in event.normalized_summary and "turnaj sezony" in event.normalized_summary)
            )
            and "zaciat" not in event.normalized_summary
            and "jdl" not in event.normalized_summary
        ]
        if order:
            ordered_candidates = [
                event
                for event in candidates
                if _matches_order(event.normalized_summary, order)
            ]
            if ordered_candidates:
                candidates = ordered_candidates
    elif kind == "beginner":
        candidates = [
            event
            for event in candidates
            if "zaciat" in event.normalized_summary or "novac" in event.normalized_summary
            if "debatia" not in event.normalized_summary and "jdl" not in event.normalized_summary
        ]
    elif kind == "regional":
        region_token = {
            "Stred": "stred",
            "Východ": "vychod",
            "Západ": "zapad",
        }.get(league, "")
        candidates = [
            event
            for event in candidates
            if region_token in event.normalized_summary
            and (not order or _matches_order(event.normalized_summary, order))
            and "debatia" not in event.normalized_summary
            and "jdl" not in event.normalized_summary
        ]
    if len(candidates) == 1:
        return candidates[0]
    return None


def _clean_round_value(value):
    if value in (None, ""):
        return None
    text = _clean_text(value).lower()
    if text in {"0", "1", "2", "3", "x"}:
        return text
    if isinstance(value, (int, float)) and not isinstance(value, bool) and int(value) == value and int(value) in {0, 1, 2, 3}:
        return str(int(value))
    return None


def parse_referee_officials_workbook(path, *, calendar_ics_path=None):
    workbook_formulas = load_workbook(Path(path), data_only=False, read_only=False)
    workbook_values = load_workbook(Path(path), data_only=True, read_only=False)
    if OFFICIALS_SHEET_NAME not in workbook_formulas.sheetnames:
        raise RefereeOfficialsImportError(f"V zošite chýba sheet {OFFICIALS_SHEET_NAME!r}.")
    sheet = workbook_formulas[OFFICIALS_SHEET_NAME]
    values_sheet = workbook_values[OFFICIALS_SHEET_NAME]
    min_col, header_row, max_col, max_row = _table_bounds(sheet)
    bands = _season_bands(sheet, min_col, header_row)
    calendar_events = parse_calendar_events(calendar_ics_path) if calendar_ics_path else []
    invalid_values = []
    tournaments = []

    for columns in _column_groups(sheet, min_col, max_col, header_row, bands):
        first = columns[0]
        if not first.season:
            continue
        code = _canonical_code(first.source_code, first.season)
        kind, league = _classify_group(code, first.label)
        short_label = _short_label(first.label, kind, league)
        tournament_info = {
            "code": code,
            "season": first.season,
            "label": first.label,
            "kind": kind,
            "league": league,
        }
        event = _match_calendar_event(tournament_info, calendar_events)
        starts_on = event.starts_on if event else None
        name = event.summary if event else _derived_name(code, first.season, first.label, kind, league)
        rows = []
        for row_number in range(header_row + 1, max_row + 1):
            name_value = _clean_text(values_sheet.cell(row_number, min_col).value)
            if not name_value:
                continue
            normalized_name = normalize_person_name(name_value)
            if not normalized_name:
                continue
            for column in columns:
                formula_cell_value = sheet.cell(row_number, column.source_column).value
                if isinstance(formula_cell_value, str) and formula_cell_value.startswith("="):
                    invalid_values.append(
                        {
                            "row": row_number,
                            "column": get_column_letter(column.source_column),
                            "header": column.source_column_header,
                            "name": name_value,
                            "value": formula_cell_value,
                        }
                    )
                    continue
                raw_cell_value = values_sheet.cell(row_number, column.source_column).value
                raw_value = _clean_round_value(raw_cell_value)
                if raw_value is None:
                    if raw_cell_value not in (None, ""):
                        invalid_values.append(
                            {
                                "row": row_number,
                                "column": get_column_letter(column.source_column),
                                "header": column.source_column_header,
                                "name": name_value,
                                "value": _clean_text(raw_cell_value),
                            }
                        )
                    continue
                observed_level = None if raw_value == "x" else int(raw_value)
                rows.append(
                    OfficialsRound(
                        row_number=row_number,
                        name=name_value,
                        normalized_name=normalized_name,
                        round_number=column.round_number,
                        raw_value=raw_value,
                        observed_level=observed_level,
                        attended_without_judging=raw_value == "x",
                        source_column=column.source_column,
                        source_column_header=column.source_column_header,
                    )
                )
        if rows:
            tournaments.append(
                OfficialsTournament(
                    source_code=first.source_code,
                    code=code,
                    season=first.season,
                    label=first.label,
                    kind=kind,
                    league=league,
                    tournament_name=name,
                    tournament_short_name=f"{code} · {short_label}"[:80],
                    starts_on=starts_on,
                    source_columns=tuple(column.source_column for column in columns),
                    rounds=tuple(rows),
                    calendar_summary=event.summary if event else "",
                )
            )
    return tournaments, invalid_values


def _resolve_profile_plan(tournaments):
    profile_map, alias_map = _profile_name_maps()
    required_names = {}
    for tournament in tournaments:
        for row in tournament.rounds:
            required_names.setdefault(row.normalized_name, row.name)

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
        raise RefereeOfficialsImportError(f"Nejednoznačné profily podľa mena: {details}")

    created_names = [
        required_names[normalized_name]
        for normalized_name, profile_id in plan.items()
        if profile_id is None
    ]
    return plan, required_names, created_names


def _derive_milestones(tournaments, profiles_by_name):
    rounds_by_profile = defaultdict(list)
    chronology_dates = _tournament_chronology_dates(tournaments)
    tournament_order = {
        (tournament.season, tournament.code): index
        for index, tournament in enumerate(tournaments)
    }
    for tournament in tournaments:
        for row in tournament.rounds:
            if row.observed_level is None:
                continue
            rounds_by_profile[row.normalized_name].append((tournament, row))

    milestones = []
    for normalized_name, rows in rounds_by_profile.items():
        profile = profiles_by_name[normalized_name]
        max_level = 0
        debates_since_previous = 0
        shadow_since_previous = 0
        cumulative_debates = 0
        previous_tournament_code = None
        rows = sorted(
            rows,
            key=lambda item: (
                item[0].season,
                chronology_dates.get(
                    (item[0].season, item[0].code),
                    item[0].starts_on or _season_fallback_date(item[0].season),
                ),
                tournament_order.get((item[0].season, item[0].code), 99999),
                item[1].round_number,
                item[1].row_number,
            ),
        )
        for tournament, row in rows:
            if row.observed_level > max_level:
                starts_on = tournament.starts_on or chronology_dates.get(
                    (tournament.season, tournament.code),
                    _season_fallback_date(tournament.season),
                )
                achieved_on = starts_on
                if previous_tournament_code != tournament.code:
                    achieved_on = starts_on - timedelta(days=1)
                first_level = max_level + 1
                for level in range(first_level, row.observed_level + 1):
                    milestones.append(
                        {
                            "judge_profile": profile,
                            "level": level,
                            "achieved_on": achieved_on,
                            "activity_tournament_code": tournament.code,
                            "debates_since_previous_level": debates_since_previous
                            if level == first_level
                            else 0,
                            "shadow_debates_since_previous_level": shadow_since_previous
                            if level == first_level and level == 1
                            else 0,
                            "cumulative_debates": cumulative_debates,
                            "source_code": tournament.code,
                            "note": (
                                f"Odvodené z {tournament.code}, "
                                f"kolo {row.round_number}, hodnota {row.raw_value}."
                            ),
                        }
                    )
                    debates_since_previous = 0
                    shadow_since_previous = 0
                max_level = row.observed_level
            counts_for_progress = row.observed_level > 0 or max_level == 0
            if counts_for_progress:
                cumulative_debates += 1
                debates_since_previous += 1
                if row.observed_level == 0:
                    shadow_since_previous += 1
            previous_tournament_code = tournament.code
    return milestones


def _season_fallback_date(season):
    end_year = _season_end_year(season) or timezone.now().year
    return datetime(end_year, 6, 30).date()


def _report_rows(report_path, tournaments, created_names, invalid_values):
    if report_path is None:
        return
    with Path(report_path).open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["type", "season", "tournament", "name", "count", "detail"],
        )
        writer.writeheader()
        for tournament in tournaments:
            writer.writerow(
                {
                    "type": "tournament",
                    "season": tournament.season,
                    "tournament": tournament.code,
                    "name": tournament.tournament_name,
                    "count": tournament.judged_round_count,
                    "detail": "calendar" if tournament.starts_on else "missing_calendar_date",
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
                    "detail": "",
                }
            )
        for value in invalid_values:
            writer.writerow(
                {
                    "type": "invalid_value",
                    "season": "",
                    "tournament": value["header"],
                    "name": value["name"],
                    "count": "",
                    "detail": f"{value['column']}{value['row']}: {value['value']}",
                }
            )


def import_referee_officials_workbook(path, *, calendar_ics_path=None, commit=False, report_path=None):
    tournaments, invalid_values = parse_referee_officials_workbook(
        path, calendar_ics_path=calendar_ics_path
    )
    if not tournaments:
        raise RefereeOfficialsImportError("V zošite sa nenašli žiadne importovateľné round-level dáta.")

    profile_plan, display_names, created_names = _resolve_profile_plan(tournaments)
    summary = RefereeOfficialsImportSummary(
        commit=commit,
        seasons={tournament.season for tournament in tournaments},
        tournament_count=len(tournaments),
        round_record_count=sum(len(tournament.rounds) for tournament in tournaments),
        judged_round_count=sum(tournament.judged_round_count for tournament in tournaments),
        attendance_count=sum(tournament.attendance_count for tournament in tournaments),
        matched_profile_count=sum(1 for profile_id in profile_plan.values() if profile_id is not None),
        created_profile_names=created_names,
        calendar_matched_count=sum(1 for tournament in tournaments if tournament.starts_on),
        calendar_unmatched_codes=[
            tournament.code for tournament in tournaments if tournament.starts_on is None
        ],
        invalid_values=invalid_values,
    )

    _report_rows(report_path, tournaments, created_names, invalid_values)
    if not commit:
        profiles_by_name = {
            normalized_name: None for normalized_name in profile_plan
        }
        summary.milestone_count = len(_derive_milestones_for_dry_run(tournaments, profiles_by_name))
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
            profile = JudgeProfile.objects.create(name=display_name, active=False)
            profiles_by_name[normalized_name] = profile

        seasons_to_replace = {
            season for season in summary.seasons if season <= LATEST_COMPLETE_OFFICIALS_SEASON
        }
        old_tournaments = JudgeActivityTournament.objects.select_for_update().filter(
            source_system=LEGACY_ACTIVITY_SOURCE_SYSTEM,
            tournament_season__in=seasons_to_replace,
        )
        JudgeActivityRoundRecord.objects.filter(activity_tournament__in=old_tournaments).delete()
        JudgeAccreditationMilestone.objects.filter(
            source_system=REFEREE_OFFICIALS_SOURCE_SYSTEM
        ).exclude(source_code__in=CURATED_MILESTONE_SOURCE_CODES).delete()
        old_tournaments.delete()

        tournaments_by_code = {}
        for tournament_data in tournaments:
            if tournament_data.season > LATEST_COMPLETE_OFFICIALS_SEASON:
                continue
            defaults = {
                "source_tournament_id": _source_tournament_id(tournament_data.season, tournament_data.code),
                "season_slug": slugify(tournament_data.season)[:120] or _source_season_id(tournament_data.season),
                "season_name": f"Historické debaty {tournament_data.season}",
                "league": tournament_data.league,
                "tournament_slug": slugify(f"{tournament_data.season}-{tournament_data.code}")[:120],
                "tournament_name": tournament_data.tournament_name,
                "tournament_short_name": tournament_data.tournament_short_name,
                "tournament_season": tournament_data.season[:40],
                "season": tournament_data.season[:40],
                "is_fsdl": tournament_data.code.upper().startswith("FSDL"),
                "counts_for_break": True,
                "frozen_at": _date_to_datetime(tournament_data.starts_on)
                or _date_to_datetime(_season_fallback_date(tournament_data.season)),
            }
            activity_tournament = JudgeActivityTournament.objects.create(
                source_system=LEGACY_ACTIVITY_SOURCE_SYSTEM,
                source_season_id=_source_season_id(tournament_data.season),
                source_break_tournament_id=_source_break_tournament_id(tournament_data.code),
                **defaults,
            )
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
            summary.created_tournament_count += 1
            tournaments_by_code[tournament_data.code] = activity_tournament

            stats_by_profile = {}
            round_records = []
            for row in tournament_data.rounds:
                profile = profiles_by_name[row.normalized_name]
                values = stats_by_profile.setdefault(
                    profile.pk,
                    {
                        "profile": profile,
                        "source_name": row.name,
                        "unknown_count": 0,
                        "fsdl_count": 0,
                        "trainee_count": 0,
                        "attendance_count": 0,
                    },
                )
                if row.attended_without_judging:
                    values["attendance_count"] += 1
                elif row.observed_level == 0:
                    values["trainee_count"] += 1
                elif row.observed_level in {1, 2, 3}:
                    if tournament_data.code.upper().startswith("FSDL"):
                        values["fsdl_count"] += 1
                    else:
                        values["unknown_count"] += 1
                round_records.append(
                    JudgeActivityRoundRecord(
                        activity_tournament=activity_tournament,
                        judge_profile=profile,
                        source_system=REFEREE_OFFICIALS_SOURCE_SYSTEM,
                        source_name=row.name,
                        round_number=row.round_number,
                        raw_value=row.raw_value,
                        observed_level=row.observed_level,
                        attended_without_judging=row.attended_without_judging,
                        source_row=row.row_number,
                        source_column=row.source_column,
                        source_column_header=row.source_column_header,
                    )
                )

            stats = [
                JudgeActivityStat(
                    activity_tournament=activity_tournament,
                    judge_profile=values["profile"],
                    source_name=values["source_name"],
                    unknown_count=values["unknown_count"],
                    fsdl_count=values["fsdl_count"],
                    trainee_count=values["trainee_count"],
                    attendance_count=values["attendance_count"],
                    total_count=values["unknown_count"],
                )
                for values in stats_by_profile.values()
            ]
            JudgeActivityStat.objects.bulk_create(stats)
            JudgeActivityRoundRecord.objects.bulk_create(round_records)
            summary.written_stat_count += len(stats)
            summary.written_round_record_count += len(round_records)

            for values in stats_by_profile.values():
                if values["unknown_count"] > 0 or values["fsdl_count"] > 0 or values["trainee_count"] > 0:
                    update_judge_activity(
                        values["profile"],
                        activity_tournament.frozen_at,
                        activate=False,
                    )

        milestones = _derive_milestones(tournaments, profiles_by_name)
        milestone_objects = []
        for milestone in milestones:
            activity_tournament = tournaments_by_code.get(milestone["activity_tournament_code"])
            if activity_tournament is None:
                continue
            milestone_objects.append(
                JudgeAccreditationMilestone(
                    judge_profile=milestone["judge_profile"],
                    level=milestone["level"],
                    achieved_on=milestone["achieved_on"],
                    activity_tournament=activity_tournament,
                    source_system=REFEREE_OFFICIALS_SOURCE_SYSTEM,
                    source_code=milestone["source_code"],
                    debates_since_previous_level=milestone["debates_since_previous_level"],
                    shadow_debates_since_previous_level=milestone[
                        "shadow_debates_since_previous_level"
                    ],
                    cumulative_debates=milestone["cumulative_debates"],
                    note=milestone["note"],
                )
            )
        JudgeAccreditationMilestone.objects.bulk_create(
            assign_milestone_seasons(milestone_objects)
        )
        summary.milestone_count = len(milestone_objects)
        summary.written_milestone_count = len(milestone_objects)

    return summary


def _derive_milestones_for_dry_run(tournaments, profiles_by_name):
    class _DryProfile:
        pk = None

    resolved = {
        row.normalized_name: _DryProfile()
        for tournament in tournaments
        for row in tournament.rounds
    }
    resolved.update({key: value for key, value in profiles_by_name.items() if value is not None})
    return _derive_milestones(tournaments, resolved)
