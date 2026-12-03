"""Both BabyNova pre-qualification agents tag the contact by interest and by current participation."""

import json
from pathlib import Path

import pytest

BUNDLES = Path(__file__).resolve().parents[4] / "companies" / "babynova" / "bundles"
AGENTS = ["babynova_surrogate_questions_text", "babynova_surrogate_questions_voice"]
TAG_STATES = {
    "O__OP_TAG_INT_YES": "sofia - gestante interesada",
    "O__OP_TAG_INT_NO": "sofia - gestante no interesada",
    "O__OP_TAG_PROG": "sofia - paciente activa",
}


def _nodes(slug: str) -> dict[str, dict]:
    graph = json.loads((BUNDLES / slug / "graph.json").read_text(encoding="utf-8"))
    return {n["node_id"]: n for n in graph["graph"]["nodes"]}


@pytest.mark.parametrize("slug", AGENTS)
@pytest.mark.parametrize(("node_id", "tag"), TAG_STATES.items())
def test_tag_states_add_the_tag(slug, node_id, tag):
    """Each tag state calls add_tags with its tag and the contact id."""
    node = _nodes(slug)[node_id]
    assert node["execute"] == "add_tags"
    assert f"tags = ['{tag}']" in node["do"]
    assert "contact_id = [contact.contact_id]" in node["do"]


def _targets(node: dict) -> set[str]:
    return {r["target"] for r in [*node["route"], *node["fallback"]]}


@pytest.mark.parametrize("slug", AGENTS)
def test_the_answers_go_through_their_tag(slug):
    """The interest syncs and the participation answer pass through the tag before they continue."""
    nodes = _nodes(slug)
    assert "O__OP_TAG_INT_YES" in _targets(nodes["O__OP_SYNC_INT_YES"])
    assert "O__OP_TAG_INT_NO" in _targets(nodes["O__OP_SYNC_INT_NO"])
    assert "O__OP_TAG_PROG" in _targets(nodes["O__OP_DEC_PROG"])
    assert "O__OP_TAG_INT_YES" not in _targets(nodes["O__OP_SYNC_INT_MAYBE"])
