"""The two areas of the site ("Dve dvere") and their menus.

Every page belongs to an area: the public **Výsledky** or the internal
**Správa**. Menu items list the URL names they cover, so the header knows
which item is current without long template conditions, and a new page is
added to the menu here, in one place.
"""

from dataclasses import dataclass
from typing import Callable, Optional

from django.urls import NoReverseMatch, reverse
from django.utils.translation import gettext_lazy as _

from .domain import publication


AREA_RESULTS = "vysledky"
AREA_ADMIN = "sprava"
# Staff opening / land in Správa; links that mean "show me Výsledky" carry this flag.
RESULTS_QUERY = "?vysledky"


@dataclass(frozen=True)
class MenuItem:
    key: str
    label: str
    url_name: str
    covers: frozenset
    visible: Callable
    query: str = ""


def _perm(codename):
    return lambda user: user.is_authenticated and user.has_perm(codename)


def _can_access_tools(user):
    from .views import user_can_access_management_hub

    return user.is_authenticated and user_can_access_management_hub(user)


def _public_category(key):
    return lambda user: publication.can_show(user, key)


ADMIN_MENU = (
    MenuItem(
        "overview", _("Prehľad"), "dashboard", frozenset({"dashboard"}), _perm("registry.view_dashboard")
    ),
    MenuItem(
        "accreditation",
        _("Akreditácie"),
        "accreditation_proposal_list",
        frozenset({
            "accreditation_proposal_list",
            "accreditation_proposal_detail",
            "accreditation_candidate_list",
            "accreditation_review_list",
            "accreditation_review_detail",
            "accreditation_assessor_ranking",
        }),
        _perm("registry.decide_accreditationproposal"),
    ),
    MenuItem(
        "people",
        _("Ľudia"),
        "judge_list",
        frozenset({
            "judge_list",
            "judge_detail",
            "judge_detail_section",
            "judge_profile_edit",
            "judge_profile_create",
            "judge_merge",
            "judge_feedback_create",
            "judge_activity_detail",
        }),
        _perm("registry.view_judgeprofile"),
    ),
    MenuItem(
        "activity",
        _("Aktivita"),
        "debate_activity_list",
        frozenset({"debate_activity_list", "statistics_dashboard"}),
        _perm("registry.view_judgeprofile"),
    ),
    MenuItem(
        "records",
        _("Záznamy"),
        "feedback_list",
        frozenset({"feedback_list", "feedback_edit"}),
        _perm("registry.view_feedback"),
    ),
    MenuItem(
        "tools",
        _("Nástroje"),
        "management_hub",
        frozenset({
            "management_hub",
            "import_log_list",
            "bulk_accreditation_actions",
            "assessor_authorization_list",
            "judge_activity_management",
            "judge_activity_deactivation",
            "judge_activity_tournament_management",
            "judge_duplicate_profiles",
            "publication_settings",
            "publication_tournaments",
        }),
        _can_access_tools,
    ),
)

RESULTS_MENU = (
    MenuItem(
        "home", _("Domov"), "public_home", frozenset({"public_home"}), lambda user: True, RESULTS_QUERY
    ),
    MenuItem(
        "season",
        _("Prehľad sezóny"),
        "season_overview",
        frozenset({"season_overview", "season_region", "season_global"}),
        _public_category("league_standings"),
    ),
    MenuItem(
        "tournaments",
        _("Turnaje"),
        "tournament_list",
        frozenset({"tournament_list", "tournament_detail"}),
        lambda user: publication.any_tournament_visible(user),
    ),
    MenuItem(
        "motions",
        _("Tézy"),
        "motion_archive",
        frozenset({"motion_archive"}),
        _public_category("motion_statistics"),
    ),
    MenuItem(
        "people",
        _("Ľudia"),
        "person_list",
        frozenset({"person_list", "person_detail"}),
        _public_category("person_pages"),
    ),
)

# Pages that are neither area's menu item but clearly belong to Správa.
ADMIN_URL_PREFIXES = ("/sprava", "/administration", "/judges", "/accreditation", "/feedback", "/imports", "/debates", "/statistics")


def user_sees_admin(user):
    return any(item.visible(user) for item in ADMIN_MENU)


def admin_home_url(user):
    """The first Správa page the user may open, or None."""
    for item in ADMIN_MENU:
        if item.visible(user):
            return reverse(item.url_name)
    return None


def area_for(request):
    match = getattr(request, "resolver_match", None)
    url_name = match.url_name if match else None
    if any(url_name in item.covers for item in ADMIN_MENU):
        return AREA_ADMIN
    if any(url_name in item.covers for item in RESULTS_MENU):
        return AREA_RESULTS
    if request.path.startswith(ADMIN_URL_PREFIXES):
        return AREA_ADMIN
    return None  # account pages, login, errors: neutral


def _items(menu, request):
    match = getattr(request, "resolver_match", None)
    current = match.url_name if match else None
    items = []
    for item in menu:
        if not item.visible(request.user):
            continue
        try:
            url = reverse(item.url_name)
        except NoReverseMatch:
            continue
        items.append({"label": item.label, "url": url + item.query, "current": current in item.covers})
    return items


@dataclass
class SiteNav:
    area: Optional[str]
    results_menu: list
    admin_menu: list
    can_switch: bool

    @property
    def in_admin(self):
        return self.area == AREA_ADMIN

    @property
    def menu(self):
        return self.admin_menu if self.in_admin else self.results_menu


def site_nav(request):
    user = request.user
    admin_menu = _items(ADMIN_MENU, request) if user.is_authenticated else []
    return SiteNav(
        area=area_for(request),
        results_menu=_items(RESULTS_MENU, request),
        admin_menu=admin_menu,
        can_switch=bool(admin_menu),
    )
