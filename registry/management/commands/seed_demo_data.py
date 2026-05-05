from copy import deepcopy

from django.core.management.base import BaseCommand

from registry.models import JudgeProfile
from registry.services import import_feedback_payload


BASE_PAYLOAD = {
    "source_system": "tabbycat-sda",
    "version": 1,
    "created_at": "2026-05-05T12:00:00Z",
    "updated_at": "2026-05-05T12:05:00Z",
    "confirmed_at": "2026-05-05T12:05:00Z",
    "confirmed": True,
    "ignored": False,
    "tournament": {
        "id": 262,
        "slug": "SS-262",
        "name": "Slovenská debatná liga",
        "short_name": "SDL",
    },
    "round": {"seq": 3, "name": "Round 3", "abbreviation": "R3"},
    "debate": {"id": 987},
}


def target(profile_id, name, email, role="chair"):
    return {
        "judge_profile_id": profile_id,
        "local_adjudicator_id": profile_id,
        "name": name,
        "email": email,
        "role": role,
    }


def adjudicator_source(profile_id, local_id, name, email):
    return {
        "type": "adjudicator",
        "local_id": local_id,
        "display_name": name,
        "judge_profile_id": profile_id,
        "email": email,
    }


def team_source(local_id, name):
    return {"type": "team", "local_id": local_id, "display_name": name}


def assessment_answers(value, comment):
    return [
        {
            "question_reference": "assessment",
            "question_text": "Aký posudok dostal rozhodca?",
            "answer_type": "choice",
            "raw_value": value,
            "value": value,
        },
        {
            "question_reference": "assessment_comment",
            "question_text": "Odôvodnenie posudku",
            "answer_type": "text",
            "raw_value": comment,
            "value": comment,
        },
    ]


def team_answers(clarity, structure, comment):
    return [
        {
            "question_reference": "clarity",
            "question_text": "Ako zrozumiteľne rozhodca vysvetlil verdikt?",
            "answer_type": "integer",
            "raw_value": clarity,
            "value": clarity,
        },
        {
            "question_reference": "structure",
            "question_text": "Ako dobre bola spätná väzba štruktúrovaná?",
            "answer_type": "integer",
            "raw_value": structure,
            "value": structure,
        },
        {
            "question_reference": "comment",
            "question_text": "Komentár tímu",
            "answer_type": "text",
            "raw_value": comment,
            "value": comment,
        },
    ]


DEMO_FEEDBACKS = [
    {
        "feedback_id": 9001,
        "target": target("judge-anna", "Anna Nováková", "anna@example.com"),
        "source": adjudicator_source(
            "judge-peter", 77, "Peter Kováč", "peter@example.com"
        ),
        "answers": assessment_answers(
            "Pozitívny",
            "Výborne pomenovala váhu argumentov a dala jasné odporúčania do ďalšej debaty.",
        ),
    },
    {
        "feedback_id": 9002,
        "target": target("judge-anna", "Anna Nováková", "anna@example.com"),
        "source": adjudicator_source(
            "judge-jana", 78, "Jana Malíková", "jana@example.com"
        ),
        "answers": assessment_answers(
            "Neutrálny",
            "Verdikt bol správny, ale porovnanie rebuttalu mohlo byť konkrétnejšie.",
        ),
    },
    {
        "feedback_id": 9003,
        "target": target("judge-michal", "Michal Horváth", "michal@example.com"),
        "source": adjudicator_source(
            "judge-anna", 55, "Anna Nováková", "anna@example.com"
        ),
        "answers": assessment_answers(
            "Negatívny",
            "Chýbalo oddelenie hlavných stretov a ústne rozhodnutie bolo pre tímy ťažšie sledovateľné.",
        ),
    },
    {
        "feedback_id": 9004,
        "target": target("judge-anna", "Anna Nováková", "anna@example.com"),
        "source": team_source(88, "Gymnázium 1"),
        "answers": team_answers(
            5,
            4,
            "Feedback bol užitočný, hlavne vysvetlenie impactov a práca s POI.",
        ),
    },
    {
        "feedback_id": 9005,
        "target": target("judge-michal", "Michal Horváth", "michal@example.com"),
        "source": team_source(91, "Debatný klub Bratislava"),
        "answers": team_answers(
            3,
            3,
            "Rozhodnutie bolo pochopiteľné, ale chceli by sme viac konkrétnych príkladov z prejavov.",
        ),
    },
]

DEMO_JUDGES = [
    ("judge-anna", "Anna Nováková", "anna@example.com", 0),
    ("judge-michal", "Michal Horváth", "michal@example.com", 1),
    ("judge-peter", "Peter Kováč", "peter@example.com", 2),
    ("judge-jana", "Jana Malíková", "jana@example.com", 3),
]


class Command(BaseCommand):
    help = "Seed demo judges and feedback records for local UI review."

    def handle(self, *args, **options):
        for external_id, name, email, level in DEMO_JUDGES:
            JudgeProfile.objects.update_or_create(
                external_id=external_id,
                defaults={
                    "name": name,
                    "primary_email": email,
                    "accreditation_level": level,
                },
            )

        imported = 0
        for item in DEMO_FEEDBACKS:
            payload = deepcopy(BASE_PAYLOAD)
            payload.update(item)
            payload["idempotency_key"] = (
                f"{payload['source_system']}:feedback:{payload['feedback_id']}:demo-v2"
            )
            import_feedback_payload(payload, payload["idempotency_key"])
            imported += 1

        self.stdout.write(self.style.SUCCESS(f"Seeded {imported} demo feedback records."))
