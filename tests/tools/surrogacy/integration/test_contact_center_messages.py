"""The messages the contact center wrote reach the BabyNova agents as they wrote them, and the new steps are wired."""

import json
from pathlib import Path

import pytest

BUNDLES = Path(__file__).resolve().parents[4] / "companies" / "babynova" / "bundles"
TEXT = "babynova_surrogate_questions_text"
VOICE = "babynova_surrogate_questions_voice"
IDENT = "babynova_surrogate_identification_text"

PASS_MESSAGE = (
    "¡Muchas gracias por compartir tu información! De acuerdo con las respuestas que nos indicaste, "
    "cumples con los criterios de precalificación inicial para continuar con el proceso."
)
PART_QUESTION = "¿Te interesa participar como gestante subrogada?"
DRUGS_QUESTION = "¿Usas o has usado sustancias psicoactivas?"


def _nodes(slug: str) -> dict[str, dict]:
    graph = json.loads((BUNDLES / slug / "graph.json").read_text(encoding="utf-8"))
    return {n["node_id"]: n for n in graph["graph"]["nodes"]}


def _targets(node: dict) -> set[str]:
    return {r["target"] for r in [*node["route"], *node["fallback"]]}


def _text(node: dict) -> str:
    return " ".join(node["say"])


@pytest.mark.parametrize("slug", [TEXT, VOICE])
def test_the_precalification_messages_are_literal(slug):
    """The pass message and the drugs question go out exactly as written by the contact center."""
    nodes = _nodes(slug)
    assert nodes["Q__SQ_PASS"]["say"] == [PASS_MESSAGE] and nodes["Q__SQ_PASS"]["say_verbatim"] is True
    assert nodes["Q__SQ_ASK_DRUGS"]["say"] == [DRUGS_QUESTION] and nodes["Q__SQ_ASK_DRUGS"]["say_verbatim"] is True


@pytest.mark.parametrize("slug", [TEXT, VOICE])
def test_the_program_question_decides_the_interest(slug):
    """After 'still interested?', the explanation and the question about taking part; its answer saves the interest."""
    nodes = _nodes(slug)
    assert PART_QUESTION in _text(nodes["O__OP_ASK_PART"]) and nodes["O__OP_ASK_PART"]["say_verbatim"] is True
    assert "O__OP_ASK_PART" in _targets(nodes["O__OP_DEC_INT"])
    assert "O__OP_SYNC_INT_YES" in _targets(nodes["O__OP_DEC_PART"])
    assert "O__OP_SYNC_INT_NO" in _targets(nodes["O__OP_DEC_PART"])
    assert "O__OP_SYNC_INT_NO" in _targets(nodes["O__OP_DEC_INT"])


@pytest.mark.parametrize("slug", [TEXT, VOICE])
def test_the_up_front_contract_keeps_the_no_without_changing_the_interest(slug):
    """A 'no' to the up-front contract closes kindly: it neither changes the interest nor adds the not-interested tag."""
    nodes = _nodes(slug)
    contract = "O__OP_ASK_CONTRACT" if slug == TEXT else "O__OP_ASK_TALK"
    decision = "O__OP_DEC_CONTRACT" if slug == TEXT else "O__OP_DEC_TALK"
    start = "O__OP_ASK_START"
    assert nodes[contract]["node_type"] == "question" and start in nodes
    assert "O__OP_SYNC_INT_NO" not in _targets(nodes[decision])
    assert "O__OP_BYE_LATER" in _targets(nodes[decision])


def test_voice_asks_the_authorization_after_the_policy():
    """Voice says the policy and then asks for the authorization; a no ends the call."""
    nodes = _nodes(VOICE)
    assert "O__OP_ASK_CONSENT" in _targets(nodes["O__OP_POLICY"])
    assert "autorización" in _text(nodes["O__OP_ASK_CONSENT"])
    assert "O__OP_NO_CONSENT" in _targets(nodes["O__OP_DEC_CONSENT"])
    assert "O__OP_ASK_PROG" in _targets(nodes["O__OP_DEC_CONSENT"])


def test_identification_asks_the_authorization_before_the_document():
    """The identification agent asks for the data authorization before it asks for the document type."""
    nodes = _nodes(IDENT)
    assert "O__OP_ASK_CONSENT" in _targets(nodes["O__OP_GET_CRM"])
    assert "I__ID_START" in {t for t in _targets(nodes["O__OP_TO_ID"])}
    assert "O__OP_TO_ID" in _targets(nodes["O__OP_DEC_CONSENT"])


def test_identification_sends_templates_instead_of_text():
    """EPS active: confirmation line, then the template. EPS not active: find, cancel, remove the tags, then the template."""
    nodes = _nodes(IDENT)
    assert nodes["I__ID_SEND_OK"]["execute"] == "send_whatsapp_template"
    assert nodes["I__ID_SEND_NO"]["execute"] == "send_whatsapp_template"
    assert "template_name = <WA_ACCEPT>, language = 'es'" in nodes["I__ID_SEND_OK"]["do"]
    assert "template_name = <WA_REJECT>, language = 'es'" in nodes["I__ID_SEND_NO"]["do"]
    assert "I__ID_SEND_OK" in _targets(nodes["I__ID_BYE_OK"])
    chain = ["I__ID_FIND_APPT", "I__ID_PICK_APPT", "I__ID_DEC_APPT", "I__ID_CANCEL_APPT", "I__ID_TAG_CITA_RM", "I__ID_SEND_NO"]
    assert nodes["I__ID_FIND_APPT"]["execute"] == "find_appointment"
    assert nodes["I__ID_CANCEL_APPT"]["execute"] == "cancel_appointment"
    for before, after in zip(chain, chain[1:], strict=False):
        assert after in _targets(nodes[before]), (before, after)


def test_the_appointment_is_cancelled_only_for_an_eps_rejection():
    """A rejection by document type does not cancel anything, and a failed cancel never says it was cancelled."""
    nodes = _nodes(IDENT)
    assert "I__ID_FIND_APPT" in _targets(nodes["I__ID_DEC_EPS"])
    assert "I__ID_BYE_NOFIT" in nodes["I__ID_DEC_EPS"]["fallback"][0]["target"]
    assert nodes["I__ID_CANCEL_APPT"]["fallback"][0]["target"] == "I__ID_BYE_NOFIT"
    assert "I__ID_SEND_NO" not in _targets(nodes["I__ID_CANCEL_APPT"])


@pytest.mark.parametrize("slug", [TEXT, VOICE, IDENT])
def test_the_address_is_the_one_of_the_contact_center(slug):
    """Every agent uses the address of the document: building 9016, offices 606-607."""
    assets = (BUNDLES / slug / "graph.json").read_text(encoding="utf-8").lower()
    assert "consultorio 609" not in assets and "consultorio seiscientos nueve" not in assets
    assert "9016" in assets or "nueve mil dieciséis" in assets


def test_voice_closes_the_call_after_booking_without_asking_anything_else():
    """After the confirmation and the goodbye the call ends: there is no 'anything else I can help with?' question."""
    nodes = _nodes(VOICE)
    assert "SC__SC_LISTEN" not in nodes
    assert _targets(nodes["SC__SC_BYE"]) == {"SC__SC_TRUE_END"}
    assert nodes["SC__SC_TRUE_END"]["execute"] == "end_call"
    assert not any("algo más en lo que" in " ".join(n.get("say") or []) for n in nodes.values())


def test_text_closes_the_conversation_after_booking_without_asking_anything_else():
    """The text agent also ends after the booking goodbye: no 'anything else I can help with?' question."""
    nodes = _nodes(TEXT)
    assert "SC__SC_LISTEN" not in nodes
    assert _targets(nodes["SC__SC_BYE"]) == {"SC__SC_TRUE_END"}
    assert nodes["SC__SC_TRUE_END"]["execute"] == "end_call"
    assert not any("anything else i can help" in " ".join(n.get("say") or []).lower() for n in nodes.values())
