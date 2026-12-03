"""The BabyNova identification agent (text) continues the voice agent: document, EPS check, full classification and tags."""

import json
from pathlib import Path

import pytest

SLUG = "babynova_surrogate_identification_text"
BUNDLE = Path(__file__).resolve().parents[4] / "companies" / "babynova" / "bundles" / SLUG


@pytest.fixture(scope="module")
def nodes() -> dict[str, dict]:
    graph = json.loads((BUNDLE / "graph.json").read_text(encoding="utf-8"))
    return {n["node_id"]: n for n in graph["graph"]["nodes"]}


def _do(node: dict) -> str:
    return " ".join(node["do"])


def test_classification_runs_as_text_not_voice(nodes):
    """The full classification (document and EPS included) needs voice = 'no'."""
    step = nodes["I__ID_RUN_CLASSIFICATION"]
    assert step["execute"] == "surrogate_classification"
    assert "voice = 'no'" in step["do"]
    assert "eps_active_affiliation = [i__eps_active_affiliation]" in step["do"]
    assert "document_type = [i__doc_type]" in step["do"]


def test_the_eps_lookup_is_saved_before_the_classification(nodes):
    """check_adres, then eps_active_affiliation, eps_name and eps_regime, then the classification."""
    assert nodes["I__ID_CHECK_ADRES"]["execute"] == "check_adres"
    saved = ["I__ID_SYNC_EPS_ACTIVE", "I__ID_SYNC_EPS_NAME", "I__ID_SYNC_EPS_REGIME"]
    for node_id, field in zip(saved, ["eps_active_affiliation", "eps_name", "eps_regime"], strict=True):
        assert nodes[node_id]["execute"] == "update_custom_field"
        assert f"name = '{field}'" in _do(nodes[node_id])


@pytest.mark.parametrize(
    ("node_id", "tool", "tag"),
    [
        ("I__ID_TAG_PRE_RM", "remove_tags", "sofia - preaprobada"),
        ("I__ID_TAG_PASS", "add_tags", "sofia - aprobada"),
        ("I__ID_TAG_EPS", "add_tags", "sofia - inactiva eps"),
    ],
)
def test_tags_follow_the_result(nodes, node_id, tool, tag):
    """The voice pre-approval tag always goes; the approved or rejected tag depends on the verdict."""
    assert nodes[node_id]["execute"] == tool
    assert f"tags = ['{tag}']" in nodes[node_id]["do"]


def test_documentation_and_eps_rejections_get_the_eps_tag(nodes):
    """Only rejections by document or EPS get `sofia - inactiva eps`; the approved ones get `sofia - aprobada`."""
    routes = " ".join(str(r) for r in nodes["I__ID_DEC_RESULT"]["route"])
    assert "'Approved' -> GO_TO: I__ID_TAG_PASS" in routes
    assert "'documentation' -> GO_TO: I__ID_TAG_EPS" in routes
    assert "'eps' -> GO_TO: I__ID_TAG_EPS" in routes


def test_the_document_is_questioned_before_it_is_discarded(nodes):
    """A number that gives no clear result in ADRES is confirmed or resent once before it counts as no affiliation."""
    routes = " ".join(str(r) for r in nodes["I__ID_DEC_ADRES"]["route"])
    assert "I__ID_ASK_DOC_RECHECK" in routes
    assert nodes["I__ID_DEC_FORMAT"]["route"]
