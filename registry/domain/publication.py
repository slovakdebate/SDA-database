"""What the public part of Databáza SDA may show.

Every public page and section asks ``can_show`` (or uses the ``pub`` object
in templates) instead of deciding on its own. Staff — anyone who can open
the internal dashboard — always see everything, and templates mark what the
public cannot see.

Categories are defined here, not in the database schema: the settings row
stores ``{key: bool}`` and a missing key means "off".
"""

from dataclasses import dataclass, field

from django.http import Http404
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext_lazy as _


STAFF_PERMISSION = "registry.view_dashboard"
MANAGE_PERMISSION = "registry.manage_publication"


@dataclass(frozen=True)
class Category:
    key: str
    label: str
    help: str
    group: str
    requires: tuple = field(default_factory=tuple)


GROUP_TOURNAMENTS = "tournaments"
GROUP_SEASONS = "seasons"
GROUP_PEOPLE = "people"
GROUPS = (
    (GROUP_TOURNAMENTS, _("Turnaje")),
    (GROUP_SEASONS, _("Sezóny a štatistiky")),
    (GROUP_PEOPLE, _("Ľudia")),
)

CATEGORIES = (
    Category(
        "tournaments",
        _("Turnaje"),
        _("Zoznam turnajov a ich stránky s názvom, dátumom a ligou. Bez neho sa nezobrazí nič z turnajov."),
        GROUP_TOURNAMENTS,
    ),
    Category(
        "round_results",
        _("Výsledky kôl"),
        _("Kto s kým debatoval, na ktorej strane a kto vyhral."),
        GROUP_TOURNAMENTS,
        ("tournaments",),
    ),
    Category(
        "team_tab",
        _("Tab tímov"),
        _("Konečné poradie tímov s výhrami a bodmi."),
        GROUP_TOURNAMENTS,
        ("tournaments",),
    ),
    Category(
        "speaker_tab",
        _("Tab rečníkov"),
        _("Poradie rečníkov vrátane kategórií a replík."),
        GROUP_TOURNAMENTS,
        ("tournaments",),
    ),
    Category(
        "speaker_scores",
        _("Body rečníkov"),
        _("Body za jednotlivé reči v debatách a súčty v tabe rečníkov."),
        GROUP_TOURNAMENTS,
        ("tournaments",),
    ),
    Category(
        "motions",
        _("Tézy"),
        _("Tézy kôl a ich info slajdy."),
        GROUP_TOURNAMENTS,
        ("tournaments",),
    ),
    Category(
        "breaks",
        _("Postup a pavúk"),
        _("Kto postúpil do vyraďovacích kôl a ako dopadli."),
        GROUP_TOURNAMENTS,
        ("tournaments",),
    ),
    Category(
        "adjudicators",
        _("Rozhodcovia v debatách"),
        _("Mená rozhodcov pri jednotlivých debatách."),
        GROUP_TOURNAMENTS,
        ("tournaments",),
    ),
    Category(
        "league_standings",
        _("Postupy sezóny"),
        _("Postupové tabuľky podľa regiónov presne tak, ako ich zverejní Tabbycat (sezónne postupy). Nič sa neprepočítava."),
        GROUP_SEASONS,
    ),
    Category(
        "season_rankings",
        _("Rebríček rečníkov sezóny"),
        _("Najlepší rečníci naprieč turnajmi sezóny."),
        GROUP_SEASONS,
    ),
    Category(
        "motion_statistics",
        _("Archív téz a úspešnosť strán"),
        _("Vyhľadávanie v tézach a ako často vyhráva Súhlas a Nesúhlas."),
        GROUP_SEASONS,
    ),
    Category(
        "person_pages",
        _("Stránky osôb"),
        _("Verejná stránka osoby s menom, tímami a turnajmi, na ktorých sa zúčastnila."),
        GROUP_PEOPLE,
    ),
    Category(
        "debater_careers",
        _("Kariéra debatéra"),
        _("Súhrn výsledkov debatéra (výhry a prehry, body rečníka, umiestnenia) na jeho verejnej stránke."),
        GROUP_PEOPLE,
        ("person_pages",),
    ),
    Category(
        "judge_list",
        _("Zoznam rozhodcov"),
        _("Meno, stupeň a stav akreditácie. Posudky ani spätná väzba nie sú verejné nikdy."),
        GROUP_PEOPLE,
    ),
)
CATEGORY_BY_KEY = {category.key: category for category in CATEGORIES}

ANONYMOUS_NAME = _("Anonymný rečník")


def _settings():
    from ..models import PublicationSettings

    return PublicationSettings.load()


def is_staff_viewer(user):
    return bool(user and user.is_authenticated and user.has_perm(STAFF_PERMISSION))


def category_enabled(key, settings=None, satisfied=frozenset()):
    """Whether a category is switched on for the public (ignores the viewer).

    ``satisfied`` lists requirements already met another way, e.g. a
    tournament published on its own satisfies "tournaments".
    """
    if key not in CATEGORY_BY_KEY:
        raise KeyError(f"Unknown publication category: {key}")
    settings = settings or _settings()
    if not settings.categories.get(key):
        return False
    return all(
        required in satisfied or category_enabled(required, settings, satisfied)
        for required in CATEGORY_BY_KEY[key].requires
    )


def tournament_public(tournament, settings=None):
    """Whether this tournament may appear publicly at all."""
    from ..models import Tournament

    settings = settings or _settings()
    if tournament.publication == Tournament.PUBLICATION_HIDDEN:
        return False
    if tournament.publication != Tournament.PUBLICATION_VISIBLE and not category_enabled(
        "tournaments", settings
    ):
        return False
    if settings.retention_seasons and tournament.season:
        if tournament.season not in recent_seasons(settings.retention_seasons):
            return False
    return True


def recent_seasons(count):
    from ..seasons import season_name_for_date
    from django.utils import timezone

    current = season_name_for_date(timezone.localdate())
    start = int(current.split("/")[0])
    return {f"{year}/{year + 1}" for year in range(start - count + 1, start + 1)}


def can_show(user, key, obj=None, settings=None):
    """Whether ``user`` may see category ``key`` (optionally of ``obj``)."""
    if is_staff_viewer(user):
        return True
    settings = settings or _settings()
    if not settings.site_public and not (user and user.is_authenticated):
        return False
    from ..models import Tournament

    if isinstance(obj, Tournament):
        if not tournament_public(obj, settings):
            return False
        if key == "tournaments":
            return True
        # The tournament itself is public; its sections still need their
        # own category switched on.
        return category_enabled(key, settings, satisfied=frozenset({"tournaments"}))
    return category_enabled(key, settings)


def hidden_from_public(key, obj=None, settings=None):
    """For staff markers: true when the public would not see this."""
    return not can_show(None, key, obj, settings)


def public_person_name(person, user, *, anonymous=False):
    """The name to print for a person, honouring hiding and Tabbycat's flag."""
    if is_staff_viewer(user):
        return person.name
    if anonymous or getattr(person, "hide_name_publicly", False):
        return ANONYMOUS_NAME
    return person.name


def require_public(request, key, obj=None):
    """Guard for public views: login when the site is private, 404 when hidden."""
    settings = _settings()
    if can_show(request.user, key, obj, settings):
        return
    if not settings.site_public and not request.user.is_authenticated:
        raise _LoginRequired()
    raise Http404


class _LoginRequired(Exception):
    pass


def public_view(key):
    """Decorator: the view runs only when ``key`` is publicly visible.

    The view itself checks object-level visibility (e.g. a tournament) with
    ``require_public(request, key, obj)``.
    """

    def decorator(view):
        from functools import wraps

        from django.contrib.auth.decorators import login_not_required

        @login_not_required
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            try:
                require_public(request, key)
                return view(request, *args, **kwargs)
            except _LoginRequired:
                return redirect(f"{reverse('login')}?next={request.path}")

        return wrapper

    return decorator


class PublicationView:
    """Template helper: ``{% if pub.team_tab %}`` and ``{{ pub.hidden.team_tab }}``."""

    def __init__(self, user):
        self.user = user
        self._settings = None

    @property
    def settings(self):
        if self._settings is None:
            self._settings = _settings()
        return self._settings

    @property
    def is_staff(self):
        return is_staff_viewer(self.user)

    def __getattr__(self, key):
        if key.startswith("_") or key not in CATEGORY_BY_KEY:
            raise AttributeError(key)
        return can_show(self.user, key, settings=self.settings)

    @property
    def hidden(self):
        """``pub.hidden.<key>``: true when the public cannot see it (staff marker)."""
        view = self

        class _Hidden:
            def __getattr__(self, key):
                if key not in CATEGORY_BY_KEY:
                    raise AttributeError(key)
                return not can_show(None, key, settings=view.settings)

        return _Hidden()
