"""The BabyNova identification agent (text) starts from a WhatsApp template: document type, number, EPS, then confirm or cancel."""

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


def _targets(node: dict) -> set[str]:
    return {r["target"] for r in [*node["route"], *node["fallback"]]}


def test_the_conversation_starts_from_the_template_answer_without_greeting_or_consent(nodes):
    """The platform already sent the template (with the data policy): the first message is the document-type answer."""
    assert "O__OP_GREET" not in nodes and "O__OP_ASK_CONSENT" not in nodes and "O__OP_GET_CRM" not in nodes
    assert _targets(nodes["O__OP_TO_ID"]) == {"I__ID_START"}
    first = nodes["I__ID_READ_FIRST"]
    assert first["eval"] == "llm"
    assert {"I__ID_SET_CC", "I__ID_SET_PPT", "I__ID_SET_OTHER", "I__ID_ASK_DOC_TYPE"} == _targets(first)


@pytest.mark.parametrize(
    ("node_id", "value"),
    [("I__ID_SET_CC", "cedula_ciudadania"), ("I__ID_SET_PPT", "ppt"), ("I__ID_SET_OTHER", "other")],
)
def test_the_button_chosen_is_saved_as_the_document_type(nodes, node_id, value):
    """The three buttons map to the three values of the document_type field, which is then saved in GHL."""
    assert f"[i__doc_type] = '{value}'" in " ".join(nodes[node_id]["store"])
    assert _targets(nodes[node_id]) == {"I__ID_SYNC_DOC_TYPE"}
    sync = nodes["I__ID_SYNC_DOC_TYPE"]
    assert sync["execute"] == "update_custom_field" and "name = 'document_type'" in _do(sync)


def test_a_document_that_is_not_accepted_cancels_the_appointment_with_the_rejected_tag(nodes):
    """Other document: reason documentation, tag 'sofia - rechazada', find and cancel the appointment, remove 'cita agendada'."""
    assert "I__ID_SET_REASON_DOC" in _targets(nodes["I__ID_DEC_DOC_TYPE_VALID"])
    assert "I__ID_DOC_LABEL" in _targets(nodes["I__ID_DEC_DOC_TYPE_VALID"])
    assert "tags = ['sofia - rechazada']" in nodes["I__ID_TAG_REJECTED"]["do"]
    assert nodes["I__ID_TAG_REJECTED"]["execute"] == "add_tags"
    assert "I__ID_TAG_REJECTED" in _targets(nodes["I__ID_DEC_REJECT_TAG"])
    chain = ["I__ID_FIND_APPT", "I__ID_PICK_APPT", "I__ID_DEC_APPT", "I__ID_CANCEL_APPT", "I__ID_MARK_CANCELLED", "I__ID_TAG_CITA_RM"]
    assert nodes["I__ID_FIND_APPT"]["execute"] == "find_appointment"
    assert nodes["I__ID_CANCEL_APPT"]["execute"] == "cancel_appointment"
    for before, after in zip(chain, chain[1:], strict=False):
        assert after in _targets(nodes[before]), (before, after)
    assert nodes["I__ID_TAG_CITA_RM"]["execute"] == "remove_tags"
    assert "tags = ['sofia - cita agendada']" in nodes["I__ID_TAG_CITA_RM"]["do"]  # a cancelled appointment was only scheduled


def test_the_number_format_is_judged_by_the_shared_tool_not_by_the_agent(nodes):
    """The number goes to validate_document_number; a number that is not valid is asked again, a valid one is looked up."""
    step = nodes["I__ID_VALIDATE_NUM"]
    assert step["execute"] == "validate_document_number"
    assert "document_type = [i__doc_type]" in step["do"] and "document_number = [i__doc_number]" in step["do"]
    assert "I__ID_STORE_NUM" in _targets(step) and "I__ID_DEC_INVALID" in _targets(step)
    assert "I__ID_ASK_DOC_AGAIN" in _targets(nodes["I__ID_DEC_INVALID"])
    assert "I__ID_BYE_INCOMPLETE" in _targets(nodes["I__ID_DEC_INVALID"])
    assert _targets(nodes["I__ID_SYNC_DOC_NUM"]) == {"I__ID_CHECK_ADRES"}
    assert "I__ID_FMT_CHECK" not in nodes  # the old judgment by the model is gone


def test_the_eps_lookup_is_saved_and_decides(nodes):
    """check_adres, then eps_active_affiliation, eps_name and eps_regime, then yes / no / unknown decide."""
    assert nodes["I__ID_CHECK_ADRES"]["execute"] == "check_adres"
    saved = ["I__ID_SYNC_EPS_ACTIVE", "I__ID_SYNC_EPS_NAME", "I__ID_SYNC_EPS_REGIME"]
    for node_id, field in zip(saved, ["eps_active_affiliation", "eps_name", "eps_regime"], strict=True):
        assert nodes[node_id]["execute"] == "update_custom_field"
        assert f"name = '{field}'" in _do(nodes[node_id])
    decision = nodes["I__ID_DEC_EPS"]
    assert "I__ID_SYNC_ELIGIBILITY_OK" in _targets(decision) and "I__ID_SET_REASON_EPS" in _targets(decision)
    assert decision["fallback"][0]["target"] == "I__ID_SET_REASON_EPS"  # unknown counts as no: she is rejected
    assert "I__ID_BYE_REVIEW" not in nodes


def test_an_active_eps_swaps_the_preapproved_tag_for_the_approved_one_and_confirms_the_appointment(nodes):
    """Active EPS: the appointment goes from scheduled to confirmed; the pre-approved tag becomes approved."""
    assert nodes["I__ID_TAG_PRE_RM"]["execute"] == "remove_tags"
    assert "tags = ['sofia - preaprobada', 'sofia - cita agendada']" in nodes["I__ID_TAG_PRE_RM"]["do"]
    assert nodes["I__ID_TAG_PASS"]["execute"] == "add_tags"
    assert "tags = ['sofia - aprobada', 'sofia - cita confirmada']" in nodes["I__ID_TAG_PASS"]["do"]
    assert _targets(nodes["I__ID_TAG_PASS"]) == {"I__ID_BYE_OK"}
    assert "scheduled" in " ".join(nodes["I__ID_BYE_OK"]["say"])


def test_an_inactive_eps_adds_the_inactive_tag_and_cancels_the_appointment(nodes):
    """No active EPS: tag 'sofia - inactiva eps', then the same find-and-cancel chain."""
    assert nodes["I__ID_TAG_EPS"]["execute"] == "add_tags"
    assert "tags = ['sofia - inactiva eps']" in nodes["I__ID_TAG_EPS"]["do"]
    assert "I__ID_TAG_EPS" in _targets(nodes["I__ID_DEC_REJECT_TAG"])
    assert _targets(nodes["I__ID_TAG_EPS"]) == {"I__ID_FIND_APPT"}


def test_the_agent_says_the_appointment_was_cancelled_only_when_it_was(nodes):
    """A failed search or cancellation goes to the 'the team will review it' messages, never to a cancelled one."""
    decision = nodes["I__ID_DEC_REJECT_MSG"]
    assert {"I__ID_MSG_DOC_CANCELLED", "I__ID_MSG_DOC_REVIEW", "I__ID_MSG_EPS_CANCELLED", "I__ID_MSG_EPS_REVIEW"} == _targets(decision)
    for node_id in ("I__ID_FIND_APPT", "I__ID_PICK_APPT", "I__ID_DEC_APPT", "I__ID_CANCEL_APPT"):
        assert nodes[node_id]["fallback"][0]["target"] == "I__ID_DEC_REJECT_MSG"
    assert "cancelled" not in " ".join(nodes["I__ID_MSG_DOC_REVIEW"]["say"]).lower()
    assert "cancelled" not in " ".join(nodes["I__ID_MSG_EPS_REVIEW"]["say"]).lower()
    assert "your appointment has been cancelled" in " ".join(nodes["I__ID_MSG_EPS_CANCELLED"]["say"]).lower()
    assert "only accept the cédula de ciudadanía and the PPT" in " ".join(nodes["I__ID_MSG_DOC_CANCELLED"]["say"])


def test_the_rejection_is_saved_in_the_eligibility_fields(nodes):
    """The reason (documentation or eps) is saved before the tag, as the classification used to do."""
    assert "value = 'rejected'" in _do(nodes["I__ID_SYNC_ELIGIBILITY_REJ"])
    assert "name = 'not_eligibility_reason'" in _do(nodes["I__ID_SYNC_ELIGIBILITY_REASON"])
    assert "value = 'approved'" in _do(nodes["I__ID_SYNC_ELIGIBILITY_OK"])


def test_the_document_is_questioned_before_it_is_discarded(nodes):
    """A number that gives no clear result in ADRES is confirmed or resent once, and validated again, before it counts."""
    routes = " ".join(str(r) for r in nodes["I__ID_DEC_ADRES"]["route"])
    assert "I__ID_ASK_DOC_RECHECK" in routes
    assert _targets(nodes["I__ID_APPLY_RECHECK"]) == {"I__ID_VALIDATE_NUM"}


def test_the_agent_no_longer_uses_the_classification_or_whatsapp_templates():
    """The verdict comes from the document and the EPS: no classification tool and no template to send."""
    graph = json.loads((BUNDLE / "graph.json").read_text(encoding="utf-8"))
    tools = {n.get("execute") for n in graph["graph"]["nodes"]}
    assert "surrogate_classification" not in tools and "send_whatsapp_template" not in tools and "get_contact" not in tools
