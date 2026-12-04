"""GoHighLevel tools carry the -ghl suffix and Google Calendar tools the -google suffix."""

from tests.tools.apps import desk_app as app

SCHEDULING = (
    "get-available-slots",
    "book-appointment",
    "find-appointment",
    "edit-appointment",
    "cancel-appointment",
)


def _paths() -> set[str]:
    return {path.removeprefix("/api/v1/") for path in app.openapi()["paths"]}


def test_scheduling_tools_have_suffixes():
    """Every scheduling tool exists with a -ghl and a -google suffix."""
    paths = _paths()
    for name in SCHEDULING:
        assert f"{name}-ghl" in paths, name
        assert f"{name}-google" in paths, name
    assert "resolve-event-link-ghl" in paths


def test_no_unsuffixed_scheduling_route():
    """No scheduling route exists without a suffix."""
    paths = _paths()
    assert [name for name in SCHEDULING if name in paths] == []
    assert "resolve-event-link" not in paths


def test_ghl_routes_use_ghl_code():
    """The -ghl routes use the GoHighLevel implementation."""
    from desk.api.v1.endpoints import book_appointment_ghl, ghl_scheduling

    assert hasattr(book_appointment_ghl, "ghl_create_appointment")
    # availability is the shared tool of agent_backend.ghl_scheduling, mounted alone: booking is this plugin's own
    assert [route.path for route in ghl_scheduling.router.routes] == ["/get-available-slots-ghl"]
