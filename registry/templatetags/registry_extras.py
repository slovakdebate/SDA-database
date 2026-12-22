import html
import json
import re

from django import template
from django.utils.html import strip_tags
from django.utils.translation import gettext as _

from registry.judge_profile_parts import accreditation_percent

register = template.Library()
register.filter(accreditation_percent)


@register.filter
def compact_json(value):
    if value in ("", None):
        return ""
    return json.dumps(value, ensure_ascii=False)


@register.filter
def html_to_text(value):
    """Plain text of a Tabbycat rich-text field; unmarked text stays as it is.

    The result is not marked safe, so templates still escape it.
    """
    if not re.search(r"</?[a-z]", value, re.I):
        return value
    text = re.sub(r"\s+", " ", value)
    text = re.sub(r"<br\b[^>]*>|</(?:p|div|li|h[1-6]|tr)>", "\n", text, flags=re.I)
    lines = html.unescape(strip_tags(text)).replace("\xa0", " ").split("\n")
    return "\n".join(line.strip() for line in lines if line.strip())


@register.filter
def display_value(value):
    if value in ("", None):
        return "–"
    if isinstance(value, bool):
        return _("Áno") if value else _("Nie")
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False)
    return value


@register.filter
def counting_status_label(value):
    labels = {
        "Ignored": _("Ignorované"),
        "ignored": _("Ignorované"),
        "archived cycle": _("Archivovaný cyklus"),
        "expired": _("Expirované"),
        "neutral assessment": _("Neutrálny posudok"),
        "missing assessment result": _("Chýba výsledok posudku"),
        "missing source created_at": _("Chýba dátum posudku"),
        "missing assessor profile": _("Chýba profil pre posudzovanie"),
        "assessor level is not eligible for target level": _("Profil nemá oprávnenie"),
        "assessor is not authorized for target level": _("Profil nemá oprávnenie"),
        "legacy abnormality": _("Nezrovnalosť v staršom importe"),
        "legacy closed cycle": _("Uzatvorený starší cyklus"),
        "legacy not counted": _("Neráta sa zo staršieho importu"),
        "max accreditation level": _("Najvyšší stupeň"),
        "Neráta sa": _("Neráta sa"),
        "Ráta sa": _("Ráta sa"),
        "Archivovaný cyklus": _("Archivovaný cyklus"),
        "Expirovaný": _("Expirované"),
    }
    return labels.get(value, value)


@register.filter
def source_type_label(value):
    labels = {
        "team": _("Spätná väzba"),
        "adjudicator": _("Posudok"),
        "unknown": _("Neznámy zdroj"),
    }
    return labels.get(value, value)


@register.filter
def accreditation_status_label(value):
    labels = {
        "active": _("Akreditácia aktívna"),
        "suspended": _("Akreditácia pozastavená"),
    }
    return labels.get(value, value)


@register.simple_tag(takes_context=True)
def paged_url(context, page_param, page_number):
    """Build a URL that moves one paginator without disturbing the others."""
    params = context.get("page_query", context["request"].GET).copy()
    params[page_param] = page_number
    return f"?{params.urlencode()}"


@register.simple_tag(takes_context=True)
def query_url(context, **updates):
    request = context["request"]
    params = request.GET.copy()
    params.pop("page", None)
    for key, value in updates.items():
        if value in ("", None):
            params.pop(key, None)
        else:
            params[key] = value
    encoded = params.urlencode()
    return f"?{encoded}" if encoded else "?"


@register.filter
def complaint_status_chip(value):
    """Map a complaint status onto the shared status-chip vocabulary.

    Magenta is reserved for suspended accreditation, so an open complaint is
    pending (gold) rather than urgent.
    """
    return {
        "open": "status-pending",
        "resolved": "status-met",
        "dismissed": "status-info",
    }.get(value, "status-info")


@register.simple_tag
def slovak_count(count, one, few, many):
    """Render a Slovak count phrase with the correct plural form.

    Slovak takes three forms: 1 prípad, 2-4 prípady, 0 and 5+ prípadov.
    Returning the whole phrase keeps the number and its noun together instead
    of concatenating fragments in the template.
    """
    try:
        number = int(count)
    except (TypeError, ValueError):
        return f"{count} {many}"
    if abs(number) == 1:
        word = one
    elif 2 <= abs(number) <= 4:
        word = few
    else:
        word = many
    return f"{number} {word}"


@register.filter
def accreditation_level_label(value):
    if value in ("", None):
        return _("Najvyšší stupeň")
    try:
        level = int(value)
    except (TypeError, ValueError):
        return value
    return _("%(level)s. stupeň") % {"level": level}


@register.inclusion_tag("registry/includes/accreditation_level_badge.html")
def accreditation_level_badge(level, status="", size=""):
    try:
        level_int = int(level)
    except (TypeError, ValueError):
        level_int = 0
    level_int = max(0, min(level_int, 3))
    return {
        "level_int": level_int,
        "label": accreditation_level_label(level),
        "status": status,
        "suspended": status == "suspended",
        "size": size,
        "bricks": range(1, 4),
    }


@register.inclusion_tag("registry/includes/accreditation_criteria.html")
def accreditation_criteria(positive_count, assessor_count, ratio, mode="can"):
    thresholds = {
        "can": {
            "title": _("Minimum na návrh"),
            "positive_required": 3,
            "assessor_required": 2,
            "ratio_required": 0.6,
        },
        "must": {
            "title": _("Povinné odporúčanie"),
            "positive_required": 5,
            "assessor_required": 3,
            "ratio_required": 0.6,
        },
    }
    rule = thresholds.get(mode, thresholds["can"])
    try:
        positive = int(positive_count or 0)
    except (TypeError, ValueError):
        positive = 0
    try:
        assessors = int(assessor_count or 0)
    except (TypeError, ValueError):
        assessors = 0
    try:
        ratio_value = float(ratio or 0)
    except (TypeError, ValueError):
        ratio_value = 0

    positive_met = positive >= rule["positive_required"]
    assessor_met = assessors >= rule["assessor_required"]
    ratio_met = ratio_value >= rule["ratio_required"]
    return {
        "title": rule["title"],
        "all_met": positive_met and assessor_met and ratio_met,
        "positive": positive,
        "positive_required": rule["positive_required"],
        "positive_met": positive_met,
        "assessors": assessors,
        "assessor_required": rule["assessor_required"],
        "assessor_met": assessor_met,
        "ratio": ratio_value,
        "ratio_required": rule["ratio_required"],
        "ratio_met": ratio_met,
    }


@register.filter
def percent(value, decimals=0):
    try:
        number = float(value)
        precision = int(decimals)
    except (TypeError, ValueError):
        return value
    formatted = f"{number * 100:.{precision}f}".replace(".", ",")
    return f"{formatted} %"


@register.simple_tag
def positive_ratio_percent(positive, negative, decimals=0):
    try:
        positive_count = int(positive or 0)
        negative_count = int(negative or 0)
        precision = int(decimals)
    except (TypeError, ValueError):
        return "0 %"
    total = positive_count + negative_count
    ratio = positive_count / total if total else 0
    return percent(ratio, precision)


DEBATE_SORT_DEFAULT_DIRECTIONS = {
    "name": "asc",
    "tournaments": "desc",
    "accredited": "desc",
    "fsdl": "desc",
    "shadow": "desc",
    "total": "desc",
}


@register.simple_tag(takes_context=True)
def debate_sort_url(context, key):
    request = context["request"]
    params = request.GET.copy()
    params.pop("page", None)
    current_sort = request.GET.get("sort", "total")
    current_direction = request.GET.get(
        "dir", DEBATE_SORT_DEFAULT_DIRECTIONS.get(current_sort, "desc")
    )
    if current_sort == key:
        next_direction = "asc" if current_direction == "desc" else "desc"
    else:
        next_direction = DEBATE_SORT_DEFAULT_DIRECTIONS.get(key, "desc")
    params["sort"] = key
    params["dir"] = next_direction
    return f"?{params.urlencode()}"


@register.simple_tag(takes_context=True)
def debate_sort_indicator(context, key):
    request = context["request"]
    current_sort = request.GET.get("sort", "total")
    if current_sort != key:
        return "↕"
    direction = request.GET.get(
        "dir", DEBATE_SORT_DEFAULT_DIRECTIONS.get(current_sort, "desc")
    )
    return "↑" if direction == "asc" else "↓"


@register.simple_tag(takes_context=True)
def debate_sort_aria_label(context, key, label):
    request = context["request"]
    current_sort = request.GET.get("sort", "total")
    current_direction = request.GET.get(
        "dir", DEBATE_SORT_DEFAULT_DIRECTIONS.get(current_sort, "desc")
    )
    if current_sort == key:
        next_direction = "asc" if current_direction == "desc" else "desc"
    else:
        next_direction = DEBATE_SORT_DEFAULT_DIRECTIONS.get(key, "desc")
    if next_direction == "asc":
        return _("Zoradiť %(label)s vzostupne") % {"label": label}
    return _("Zoradiť %(label)s zostupne") % {"label": label}


@register.filter
def import_status_label(value):
    """Display label for an import event status (works on .values() rows)."""
    from registry.models import ImportEvent

    return dict(ImportEvent.STATUS_CHOICES).get(value, value)
