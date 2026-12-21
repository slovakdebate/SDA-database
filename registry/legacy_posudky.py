import csv
import re
import unicodedata
import zlib
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone as datetime_timezone
from pathlib import Path

from django.db import transaction
from django.utils.text import slugify
from django.utils import timezone

from .models import AccreditationCycle, Feedback, JudgeProfile, Tournament
from .tournament_catalog import suggest_assignment
from .services import payload_hash, replace_answers, resolve_merged_judge_profile


SOURCE_SYSTEM = "legacy-referee-table-25-26"
SHEET_NAME = "posudky"
UNKNOWN_SEASON = "Neznáma"
PROCESS_COLUMNS = range(6, 39, 3)
POSITIVE_CODE_TARGETS = {"j": 1, "d": 2, "t": 3}
ASSESSOR_ALIASES = {
    "Sára": "Sára Provazníková",
    "Gromoczski": "Anton Gromoczki",
    "Marie": "Marie Bullová",
    "Ondrej": "Ondrej Schütz",
    "Schulz": "Ondrej Schütz",
    "Schultz": "Ondrej Schütz",
    "Kšenza": "Katarína Kšenzakovičová",
    "Ksenzakovicovs": "Katarína Kšenzakovičová",
    "Ksenza": "Katarína Kšenzakovičová",
    "Kanriková": "Katarína Kandriková",
    "Kandiková": "Katarína Kandriková",
    "Marley": "Marley Boba",
    "Krištofk": "Stanislav Jozef Krištofík",
    "Filčak": "Jakub Andrej Filčák",
}
JUDGE_NAME_ALIASES = {
    "Juliana Salonnová": "Julianna Salonnová",
    "Lilien  Hana Vonderčíková": "Lilien Hana Vonderčíková",
}
ASSESSMENT_LABELS = {
    Feedback.ASSESSMENT_POSITIVE: "Pozitívny",
    Feedback.ASSESSMENT_NEGATIVE: "Negatívny",
}


@dataclass
class LegacyIssue:
    row_number: int
    assessment_number: str
    judge_name: str
    status: str
    raw_date: str
    raw_code: str
    raw_assessor: str
    problem: str
    action: str


@dataclass
class LegacyAssessment:
    row_number: int
    assessment_number: int
    judge_name: str
    status: str
    current_level: int | None
    start_level: int | None
    raw_date: object
    raw_code: object
    raw_assessor: object
    source_created_at: datetime | None
    date_issue: str
    adjudicator_assessment: str
    assessment_target_level: int
    source_feedback_id: str
    idempotency_key: str
    season: str
    ignored: bool

    @property
    def raw_code_text(self):
        return clean_text(self.raw_code)

    @property
    def raw_assessor_text(self):
        return clean_text(self.raw_assessor)


@dataclass
class LegacyProcess:
    row_number: int
    judge_name: str
    status: str
    current_level: int | None
    start_level: int | None
    target_level: int | None
    assessments: list[LegacyAssessment] = field(default_factory=list)

    @property
    def is_open(self):
        return self.status == "Otvorený"


@dataclass
class LegacyImportSummary:
    processes_seen: int = 0
    processes_with_assessments: int = 0
    feedback_seen: int = 0
    feedback_importable: int = 0
    feedback_created: int = 0
    feedback_updated: int = 0
    feedback_counting: int = 0
    cycles_created: int = 0
    cycles_updated: int = 0
    tournaments_created: int = 0
    tournaments_updated: int = 0
    issues: list[LegacyIssue] = field(default_factory=list)

    def as_dict(self):
        return {
            "processes_seen": self.processes_seen,
            "processes_with_assessments": self.processes_with_assessments,
            "feedback_seen": self.feedback_seen,
            "feedback_importable": self.feedback_importable,
            "feedback_created": self.feedback_created,
            "feedback_updated": self.feedback_updated,
            "feedback_counting": self.feedback_counting,
            "cycles_created": self.cycles_created,
            "cycles_updated": self.cycles_updated,
            "tournaments_created": self.tournaments_created,
            "tournaments_updated": self.tournaments_updated,
            "issues": len(self.issues),
        }


def clean_text(value):
    if value is None:
        return ""
    return str(value).strip()


def normalize_lookup(value):
    text = unicodedata.normalize("NFKD", clean_text(value).casefold())
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


NORMALIZED_ASSESSOR_ALIASES = {
    normalize_lookup(alias): normalize_lookup(judge_name)
    for alias, judge_name in ASSESSOR_ALIASES.items()
}


def parse_level(value):
    try:
        level = int(value)
    except (TypeError, ValueError):
        return None
    return level if level in {0, 1, 2, 3} else None


def parse_legacy_date(value, now=None):
    now = now or timezone.now()
    if isinstance(value, datetime):
        parsed = value
    else:
        raw = clean_text(value)
        if not raw:
            return None, "nečitateľný dátum"
        cleaned = raw.replace(",", ".").replace("¨", "")
        cleaned = re.sub(r"\s+", "", cleaned).rstrip(".")
        compact = re.fullmatch(r"(\d{1,2})\.(\d{1,2})(\d{2})", cleaned)
        if compact:
            cleaned = f"{compact.group(1)}.{compact.group(2)}.{compact.group(3)}"
        match = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{2}|\d{4})", cleaned)
        if not match:
            return None, "nečitateľný dátum"
        day, month, year = (int(part) for part in match.groups())
        if year < 100:
            year = 2000 + year if year <= 50 else 1900 + year
        try:
            parsed = datetime.combine(
                datetime(year, month, day).date(), time.min
            )
        except ValueError:
            return None, "nečitateľný dátum"

    if timezone.is_naive(parsed):
        parsed = parsed.replace(tzinfo=datetime_timezone.utc)
    else:
        parsed = parsed.astimezone(datetime_timezone.utc)
    if parsed > now + timedelta(days=1):
        return parsed, "podozrivý budúci dátum"
    return parsed, ""


def derive_season(source_created_at):
    if not source_created_at:
        return UNKNOWN_SEASON
    year = source_created_at.year
    if source_created_at.month >= 9:
        return f"{year}/{year + 1}"
    return f"{year - 1}/{year}"


def tournament_id_for_season(season):
    digest = zlib.crc32(f"{SOURCE_SYSTEM}:{season}".encode("utf-8"))
    return 10_000_000 + digest


def row_target_level(status, start_level, current_level):
    if (
        status == "Dokončený"
        and start_level is not None
        and current_level is not None
        and current_level > start_level
    ):
        return current_level
    if start_level in {0, 1, 2}:
        return start_level + 1
    return None


def assessment_from_code(code, fallback_target_level):
    normalized = clean_text(code).casefold()
    if normalized == "0":
        return Feedback.ASSESSMENT_NEGATIVE, fallback_target_level
    if normalized in POSITIVE_CODE_TARGETS:
        return Feedback.ASSESSMENT_POSITIVE, POSITIVE_CODE_TARGETS[normalized]
    return "", None


def issue_from_assessor_resolution(resolution):
    if resolution == "ambiguous":
        return "nejednoznačný profil pre posudzovanie"
    if resolution == "missing":
        return "nenájdený profil pre posudzovanie"
    return ""


def build_assessor_lookup(judges, resolver=None):
    full_name_map = {}
    surname_map = defaultdict(dict)
    for judge in judges:
        mapped_judge = resolver(judge) if resolver else judge
        normalized_name = normalize_lookup(judge.name)
        full_name_map[normalized_name] = mapped_judge
        parts = normalized_name.split()
        if parts:
            surname_map[parts[-1]][mapped_judge.pk] = mapped_judge
    return full_name_map, {
        surname: list(candidates.values())
        for surname, candidates in surname_map.items()
    }


def resolve_assessor(raw_assessor, full_name_map, surname_map):
    normalized = normalize_lookup(raw_assessor)
    if not normalized:
        return None, "missing", []
    if normalized in full_name_map:
        return full_name_map[normalized], "matched", []
    alias_target = NORMALIZED_ASSESSOR_ALIASES.get(normalized)
    if alias_target and alias_target in full_name_map:
        return full_name_map[alias_target], "matched", []
    candidates = surname_map.get(normalized, [])
    if len(candidates) == 1:
        return candidates[0], "matched", []
    if len(candidates) > 1:
        return None, "ambiguous", candidates
    return None, "missing", []


def raw_value_for_report(value):
    if isinstance(value, datetime):
        return value.date().isoformat()
    return clean_text(value)


def parse_workbook(path, now=None):
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise RuntimeError("Na import starších XLSX súborov je potrebné openpyxl.") from exc

    now = now or timezone.now()
    workbook = load_workbook(path, read_only=True, data_only=True)
    if SHEET_NAME not in workbook.sheetnames:
        raise ValueError(f"Workbook does not contain sheet {SHEET_NAME!r}.")
    sheet = workbook[SHEET_NAME]
    processes = []
    issues = []
    for row_number, row in enumerate(
        sheet.iter_rows(min_row=5, values_only=True), start=5
    ):
        judge_name = clean_text(row[2] if len(row) > 2 else "")
        if not judge_name or judge_name.startswith("("):
            continue

        status = clean_text(row[0] if len(row) > 0 else "")
        current_level = parse_level(row[3] if len(row) > 3 else None)
        start_level = parse_level(row[4] if len(row) > 4 else None)
        target_level = row_target_level(status, start_level, current_level)
        process = LegacyProcess(
            row_number=row_number,
            judge_name=judge_name,
            status=status,
            current_level=current_level,
            start_level=start_level,
            target_level=target_level,
        )

        raw_assessment_count = 0
        for assessment_number, date_col in enumerate(PROCESS_COLUMNS, start=1):
            index = date_col - 1
            raw_date = row[index] if index < len(row) else None
            raw_code = row[index + 1] if index + 1 < len(row) else None
            raw_assessor = row[index + 2] if index + 2 < len(row) else None
            if raw_date is None and raw_code is None and raw_assessor is None:
                continue
            raw_assessment_count += 1
            assessment_result, assessment_target = assessment_from_code(
                raw_code, target_level
            )
            if not assessment_result or assessment_target not in {1, 2, 3}:
                issues.append(
                    LegacyIssue(
                        row_number,
                        str(assessment_number),
                        judge_name,
                        status,
                        raw_value_for_report(raw_date),
                        raw_value_for_report(raw_code),
                        raw_value_for_report(raw_assessor),
                        "chýbajúci alebo neznámy kód posudku",
                        "preskočené",
                    )
                )
                continue

            source_created_at, date_issue = parse_legacy_date(raw_date, now=now)
            ignored = bool(date_issue) or status in {"STORNO", "OPRAVIT"}
            source_feedback_id = f"posudky:r{row_number}:p{assessment_number}"
            assessment = LegacyAssessment(
                row_number=row_number,
                assessment_number=assessment_number,
                judge_name=judge_name,
                status=status,
                current_level=current_level,
                start_level=start_level,
                raw_date=raw_date,
                raw_code=raw_code,
                raw_assessor=raw_assessor,
                source_created_at=source_created_at,
                date_issue=date_issue,
                adjudicator_assessment=assessment_result,
                assessment_target_level=assessment_target,
                source_feedback_id=source_feedback_id,
                idempotency_key=f"{SOURCE_SYSTEM}:{source_feedback_id}",
                season=derive_season(source_created_at),
                ignored=ignored,
            )
            process.assessments.append(assessment)
            if date_issue:
                issues.append(
                    LegacyIssue(
                        row_number,
                        str(assessment_number),
                        judge_name,
                        status,
                        raw_value_for_report(raw_date),
                        raw_value_for_report(raw_code),
                        raw_value_for_report(raw_assessor),
                        date_issue,
                        "importované ako ignorované",
                    )
                )
            if status in {"STORNO", "OPRAVIT"}:
                issues.append(
                    LegacyIssue(
                        row_number,
                        str(assessment_number),
                        judge_name,
                        status,
                        raw_value_for_report(raw_date),
                        raw_value_for_report(raw_code),
                        raw_value_for_report(raw_assessor),
                        status,
                        "importované ako ignorované",
                    )
                )

        if raw_assessment_count == 0:
            issues.append(
                LegacyIssue(
                    row_number,
                    "",
                    judge_name,
                    status,
                    "",
                    "",
                    "",
                    "riadok bez posudkov",
                    "preskočené",
                )
            )
        processes.append(process)
    return processes, issues


class LegacyPosudkyImporter:
    def __init__(self, path, now=None):
        self.path = Path(path)
        self.now = now or timezone.now()
        self._tournament_cache = {}

    def run(self, commit=False, report_path=None):
        processes, parse_issues = parse_workbook(self.path, now=self.now)
        summary = LegacyImportSummary(
            processes_seen=len(processes), issues=parse_issues
        )
        merged_cache = {}

        def canonical_judge(judge):
            return resolve_merged_judge_profile(judge, cache=merged_cache)

        judges = list(JudgeProfile.objects.all())
        judge_by_name = {}
        for judge in judges:
            mapped_judge = canonical_judge(judge)
            judge_by_name[judge.name.casefold()] = mapped_judge
            judge_by_name.setdefault(mapped_judge.name.casefold(), mapped_judge)
        for alias, judge_name in JUDGE_NAME_ALIASES.items():
            target = judge_by_name.get(judge_name.casefold())
            if target:
                judge_by_name[alias.casefold()] = target
        full_name_map, surname_map = build_assessor_lookup(
            judges, resolver=canonical_judge
        )

        for process in processes:
            if process.assessments:
                summary.processes_with_assessments += 1
            target_judge = judge_by_name.get(process.judge_name.casefold())
            if not target_judge:
                for assessment in process.assessments:
                    summary.feedback_seen += 1
                    summary.issues.append(
                        LegacyIssue(
                            assessment.row_number,
                            str(assessment.assessment_number),
                            assessment.judge_name,
                            assessment.status,
                            raw_value_for_report(assessment.raw_date),
                            raw_value_for_report(assessment.raw_code),
                            raw_value_for_report(assessment.raw_assessor),
                            "nenájdený cieľový profil",
                            "preskočené",
                        )
                    )
                continue

            for assessment in process.assessments:
                summary.feedback_seen += 1
                source_judge, resolution, candidates = resolve_assessor(
                    assessment.raw_assessor_text, full_name_map, surname_map
                )
                assessor_issue = issue_from_assessor_resolution(resolution)
                if assessor_issue:
                    candidate_names = ", ".join(
                        candidate.name for candidate in candidates
                    )
                    problem = assessor_issue
                    if candidate_names:
                        problem = f"{problem}: {candidate_names}"
                    summary.issues.append(
                        LegacyIssue(
                            assessment.row_number,
                            str(assessment.assessment_number),
                            assessment.judge_name,
                            assessment.status,
                            raw_value_for_report(assessment.raw_date),
                            raw_value_for_report(assessment.raw_code),
                            raw_value_for_report(assessment.raw_assessor),
                            problem,
                            "importované s raw menom",
                        )
                    )

            if commit and process.assessments:
                self._commit_process(
                    process, target_judge, full_name_map, surname_map, summary
                )
            else:
                summary.feedback_importable += len(process.assessments)
                summary.feedback_counting += sum(
                    1
                    for assessment in process.assessments
                    if self._counts_now(process, assessment)
                )

        if report_path:
            write_issues_report(report_path, summary.issues)
        return summary

    @transaction.atomic
    def _commit_process(
        self, process, target_judge, full_name_map, surname_map, summary
    ):
        cycle = self._get_or_create_cycle(process, target_judge, summary)
        for assessment in process.assessments:
            source_judge, _, _ = resolve_assessor(
                assessment.raw_assessor_text, full_name_map, surname_map
            )
            tournament = self._get_or_create_tournament(assessment.season, summary)
            counts = self._counts_now(process, assessment)
            feedback = Feedback.objects.filter(
                source_system=SOURCE_SYSTEM,
                source_feedback_id=assessment.source_feedback_id,
            ).first()
            created = feedback is None
            if created:
                feedback = Feedback(
                    source_system=SOURCE_SYSTEM,
                    source_feedback_id=assessment.source_feedback_id,
                )
            if created:
                summary.feedback_created += 1
            else:
                summary.feedback_updated += 1
            if counts:
                summary.feedback_counting += 1
            raw_payload = self._raw_payload(process, assessment)
            feedback.idempotency_key = assessment.idempotency_key
            feedback.payload_version = 1
            feedback.judge_profile = target_judge
            feedback.source_judge_profile = source_judge
            feedback.tournament = tournament
            feedback.round_seq = assessment.assessment_number
            feedback.round_name = "Starší posudok"
            feedback.round_abbreviation = f"P{assessment.assessment_number}"
            feedback.debate_id = None
            feedback.source_type = Feedback.SOURCE_ADJUDICATOR
            feedback.source_local_id = ""
            feedback.source_display_name = assessment.raw_assessor_text
            feedback.target_judge_role = ""
            feedback.adjudicator_assessment = assessment.adjudicator_assessment
            feedback.assessment_expires_at = (
                assessment.source_created_at + timedelta(days=365)
                if assessment.source_created_at
                else None
            )
            feedback.assessment_cycle = cycle
            feedback.assessment_target_level = assessment.assessment_target_level
            feedback.assessor_accreditation_level = (
                source_judge.accreditation_level if source_judge else 0
            )
            feedback.assessment_counts_toward_accreditation = counts
            feedback.assessment_ineligibility_reason = self._ineligibility_reason(
                process, assessment, counts
            )
            feedback.confirmed = True
            feedback.ignored = assessment.ignored
            feedback.confirmed_at = assessment.source_created_at
            feedback.source_created_at = assessment.source_created_at
            feedback.source_updated_at = assessment.source_created_at
            feedback.raw_payload_hash = payload_hash(raw_payload)
            feedback.save()
            replace_answers(feedback, self._answers(process, assessment))
            summary.feedback_importable += 1

    def _get_or_create_tournament(self, season, summary):
        if season in self._tournament_cache:
            return self._tournament_cache[season]
        tabbycat_id = tournament_id_for_season(season)
        slug_season = slugify(season.replace("/", "-")) or "unknown"
        season_name = "" if season == UNKNOWN_SEASON else season
        defaults = {
            "slug": f"legacy-posudky-{slug_season}",
            "name": f"Staršie posudky {season}",
            "short_name": f"Staršie {season}"[:80],
            "source_season": season_name,
            "league_format": "Staršie dáta",
        }
        tournament, created = Tournament.objects.update_or_create(
            source_system=SOURCE_SYSTEM,
            tabbycat_id=tabbycat_id,
            defaults=defaults,
        )
        suggest_assignment(tournament, season_name=season_name, created=created)
        if created:
            summary.tournaments_created += 1
        else:
            summary.tournaments_updated += 1
        self._tournament_cache[season] = tournament
        return tournament

    def _get_or_create_cycle(self, process, target_judge, summary):
        prefix = f"posudky:r{process.row_number}:p"
        existing_feedback = (
            Feedback.objects.select_related("assessment_cycle")
            .filter(
                source_system=SOURCE_SYSTEM,
                source_feedback_id__startswith=prefix,
                assessment_cycle__isnull=False,
            )
            .first()
        )
        cycle = existing_feedback.assessment_cycle if existing_feedback else None
        if cycle is None and process.is_open:
            cycle = target_judge.accreditation_cycles.filter(
                ended_at__isnull=True
            ).first()
        if cycle is None:
            cycle = AccreditationCycle(judge_profile=target_judge)
            summary.cycles_created += 1
        else:
            summary.cycles_updated += 1

        valid_dates = [
            assessment.source_created_at
            for assessment in process.assessments
            if assessment.source_created_at
        ]
        started_at = min(valid_dates) if valid_dates else self.now
        ended_at = (
            None
            if process.is_open
            else (max(valid_dates) if valid_dates else started_at)
        )
        cycle.start_level = (
            process.start_level if process.start_level is not None else 0
        )
        cycle.target_level = process.target_level or self._fallback_target(process)
        cycle.started_at = started_at
        cycle.ended_at = ended_at
        cycle.end_reason = "" if process.is_open else AccreditationCycle.END_MANUAL
        cycle.notes = (
            f"Import starších posudkov, riadok {process.row_number}; "
            f"status={process.status}; current={process.current_level}; "
            f"start={process.start_level}"
        )
        cycle.save()
        return cycle

    def _fallback_target(self, process):
        for assessment in process.assessments:
            if assessment.assessment_target_level in {1, 2, 3}:
                return assessment.assessment_target_level
        return None

    def _counts_now(self, process, assessment):
        if not process.is_open or assessment.ignored:
            return False
        if not assessment.source_created_at:
            return False
        expires_at = assessment.source_created_at + timedelta(days=365)
        return expires_at > self.now

    def _ineligibility_reason(self, process, assessment, counts):
        if counts:
            return ""
        if assessment.ignored:
            return assessment.date_issue or "legacy abnormality"
        if not process.is_open:
            return "legacy closed cycle"
        if (
            assessment.source_created_at
            and assessment.source_created_at + timedelta(days=365) <= self.now
        ):
            return "expired"
        if not assessment.source_created_at:
            return "missing source created_at"
        return "legacy not counted"

    def _raw_payload(self, process, assessment):
        return {
            "source_system": SOURCE_SYSTEM,
            "row": assessment.row_number,
            "assessment_number": assessment.assessment_number,
            "judge_name": assessment.judge_name,
            "status": assessment.status,
            "current_level": process.current_level,
            "start_level": process.start_level,
            "raw_date": raw_value_for_report(assessment.raw_date),
            "raw_code": raw_value_for_report(assessment.raw_code),
            "raw_assessor": raw_value_for_report(assessment.raw_assessor),
            "target_level": assessment.assessment_target_level,
        }

    def _answers(self, process, assessment):
        label = ASSESSMENT_LABELS[assessment.adjudicator_assessment]
        comment = (
            f"Starší záznam zo sheetu posudky, riadok {assessment.row_number}, "
            f"posudok {assessment.assessment_number}, stav {process.status}."
        )
        return [
            {
                "question_reference": "assessment",
                "question_text": "Výsledok posudku",
                "answer_type": "legacy_code",
                "raw_value": raw_value_for_report(assessment.raw_code),
                "value": label,
            },
            {
                "question_reference": "assessment_comment",
                "question_text": "Poznámka k staršiemu importu",
                "answer_type": "text",
                "raw_value": comment,
                "value": comment,
            },
        ]


def write_issues_report(path, issues):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "riadok",
                "cislo_posudku",
                "profil",
                "stav_procesu",
                "raw_datum",
                "raw_kod",
                "raw_posudzovatel",
                "problem",
                "akcia",
            ],
        )
        writer.writeheader()
        for issue in issues:
            writer.writerow(
                {
                    "riadok": issue.row_number,
                    "cislo_posudku": issue.assessment_number,
                    "profil": issue.judge_name,
                    "stav_procesu": issue.status,
                    "raw_datum": issue.raw_date,
                    "raw_kod": issue.raw_code,
                    "raw_posudzovatel": issue.raw_assessor,
                    "problem": issue.problem,
                    "akcia": issue.action,
                }
            )


def issue_counts(issues):
    return Counter(issue.problem.split(":")[0] for issue in issues)
