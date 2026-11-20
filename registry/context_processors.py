from .domain.publication import PublicationView


def publication(request):
    """``pub`` in every template: ``{% if pub.team_tab %}``, ``pub.hidden.team_tab``.

    Lazy: the settings row is read only when a template asks.
    """
    return {"pub": PublicationView(getattr(request, "user", None))}


def navigation(request):
    """``nav``: the current area (Výsledky or Správa) and its menu."""
    from .navigation import site_nav

    if not hasattr(request, "user"):
        return {}
    return {"nav": site_nav(request)}
