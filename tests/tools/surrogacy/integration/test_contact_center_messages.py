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
    passed = nodes["Q__SQ_PASS"]
    assert passed["say"][0].startswith(PASS_MESSAGE) and passed["say_verbatim"] is True
    assert "altruista" in _text(passed) and "compensaciones económicas por etapas" in _text(passed)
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


def test_voice_says_the_policy_and_then_asks_the_authorization():
    """Voice says the policy (literal), then asks the authorization (literal question); a no ends the call."""
    nodes = _nodes(VOICE)
    assert "Política de Privacidad" in _text(nodes["O__OP_POLICY"])
    assert "O__OP_ASK_CONSENT" in _targets(nodes["O__OP_POLICY"])
    assert "¿Nos das tu autorización para continuar?" in _text(nodes["O__OP_ASK_CONSENT"])
    assert "O__OP_NO_CONSENT" in _targets(nodes["O__OP_DEC_CONSENT"])
    assert "O__OP_AFTER_CONSENT" in _targets(nodes["O__OP_DEC_CONSENT"])
    assert "O__OP_ASK_PROG" in _targets(nodes["O__OP_AFTER_CONSENT"])


def test_voice_gate_asks_the_authorization_when_it_was_skipped():
    """No personal question starts without the authorization: the gate sends back to the question."""
    nodes = _nodes(VOICE)
    assert "O__OP_WAIT" in _targets(nodes["O__OP_CONSENT_GATE"])
    assert "O__OP_POLICY" in _targets(nodes["O__OP_CONSENT_GATE"])
    assert "O__OP_CONSENT_GATE" in _targets(nodes["O__OP_DEC_START"])
    assert "O__OP_CONSENT_GATE" in _targets(nodes["O__OP_DEC_TALK"])


@pytest.mark.parametrize("slug", [TEXT, VOICE])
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


def test_voice_does_not_take_a_real_answer_for_no_input():
    """'Are you still there?' only fires on silence or noise: an answer with words (even with fillers) is an answer."""
    graph = json.loads((BUNDLES / VOICE / "graph.json").read_text(encoding="utf-8"))
    handler = next(h for h in graph["global_router"]["handlers"] if h["node_id"] == "HNDLR_NO_INPUT")
    assert "__NO_MATCH__" not in handler["trigger"]
    assert any("fillers" in str(t) for t in handler["trigger"])
    policies = " ".join(graph["say_policies"])
    assert "FILLERS" in policies


def test_voice_never_narrates_what_it_saves():
    """The spoken policies forbid announcing or repeating what was saved, without quoting the phrases to avoid."""
    graph = json.loads((BUNDLES / VOICE / "graph.json").read_text(encoding="utf-8"))
    policies = " ".join(graph["say_policies"] + graph["judgment_policies"]).lower()
    assert "never announce, confirm or repeat what you saved" in policies
    for quoted in ("he guardado", "he registrado", "system_note", "volver a llamarme", "darte de baja"):
        assert quoted not in policies, f"the prompt must not quote the phrase to avoid: {quoted}"


@pytest.mark.parametrize("slug", [TEXT, VOICE])
def test_the_city_instruction_does_not_clash_with_the_covered_cities(slug):
    """Madrid is a covered municipality: the instruction must not give 'Madrid, España' as the example of a foreign place."""
    graph = (BUNDLES / slug / "graph.json").read_text(encoding="utf-8")
    assert "Madrid, Espa" not in graph
    assert "is that city (Madrid is Madrid, Cundinamarca)" in graph


def test_the_city_retry_is_one_short_open_question():
    """The retry does not read the list of cities nor ask a yes/no question that offers two options."""
    voice = _nodes(VOICE)["Q__SQ_ASK_CITY_RETRY"]
    assert voice["say"] == ["No te entendí. ¿Me repites en qué ciudad o municipio vives?"]
    assert "<CITIES>" not in " ".join(_nodes(TEXT)["Q__SQ_ASK_CITY_RETRY"]["say"])


def test_an_unknown_city_is_asked_once_more_and_then_goes_on():
    """Text counts every pass as a try; voice has no counters and the retry is limited to two asks by a plain condition."""
    assert _nodes(TEXT)["Q__SQ_DEC_CITY"]["do"] == ["[q__city_try] = [q__city_try] + 1"]
    voice = _nodes(VOICE)["Q__SQ_DECIDE_CITY"]
    assert voice["do"] == [] and voice["eval"] == "llm"
    assert any("this step has been tried fewer than 2 times" in str(r.get("condition_text")) for r in voice["route"])


@pytest.mark.parametrize(("slug", "node_id", "date_slot", "time_slot"), [
    (TEXT, "SC__SC_SEND_BOOKED", "[sc__appointment_date]", "[sc__appointment_time]"),
    (VOICE, "SC__SC_SEND_BOOKED", "[sc__appointment_date]", "[sc__appointment_time]"),
])
def test_the_booking_template_node_spells_out_its_arguments(slug, node_id, date_slot, time_slot):
    """The node that sends sofia_booking says which values go in body_variables, so the tool argument can stay generic."""
    do = " ".join(_nodes(slug)[node_id]["do"])
    assert "body_variables = [[sc__appointment_date], [sc__appointment_time]]" in do
    assert "array of exactly 2 strings" in do
    assert f"index 0 = {date_slot}" in do and f"index 1 = {time_slot}" in do
    assert "a single element" in do and "Shape only" in do


@pytest.mark.parametrize(("slug", "node_id"), [
    (TEXT, "Q__SQ_SEND_INFO"),
    (VOICE, "Q__SQ_SEND_PROP_TEMPLATE"),
])
def test_templates_without_variables_say_so(slug, node_id):
    """The nodes that send a template with no variables say that no body_variables are sent."""
    assert "do not send body_variables" in " ".join(_nodes(slug)[node_id]["do"])


def test_voice_barge_in_rule_does_not_contradict_the_bare_answer_rule():
    """A short reply that answers the pending question is the answer, even when it arrives while the agent speaks."""
    graph = json.loads((BUNDLES / VOICE / "graph.json").read_text(encoding="utf-8"))
    policies = " ".join(graph["say_policies"])
    assert "IS her answer whenever it answers that question" in policies
    assert "never repeat a question that already received a valid answer" in policies
    assert "pause and continue" in policies and "'sí': pause and continue" not in policies


@pytest.mark.parametrize("slug", [TEXT, VOICE])
def test_the_scheduling_asks_the_clock_only_once(slug):
    """The calendar comes from one time_now before the days are offered; choosing a day or a time does not ask again."""
    nodes = _nodes(slug)
    for removed in ("SC__SC_DAY_NOW", "SC__SC_TIME"):
        assert removed not in nodes
    assert nodes["SC__SC_CAL"]["execute"] == "time_now"
    assert [n for n in nodes if n.startswith("SC__") and nodes[n].get("execute") == "time_now"] == ["SC__SC_CAL"]
    assert "SC__SC_NORM_D" in _targets(nodes["SC__SC_ASK_D"])


def test_the_last_birth_date_uses_the_clock_taken_at_the_start():
    """Relative dates ('hace dos años') use the time captured when the questions began, not a new call."""
    assert "Q__SQ_GET_CURRENT_TIME" not in _nodes(VOICE)
    assert "Q__SQ_LB_NOW" not in _nodes(TEXT)
    for slug in (VOICE, TEXT):
        assert _nodes(slug)["Q__SQ_TIME_START"]["execute"] == "time_now"


def test_identification_does_not_call_time_now():
    """The identification agent needs no clock: the classification works out the months since the last birth."""
    nodes = _nodes(IDENT)
    assert "I__ID_TIME_START" not in nodes
    assert not [n for n in nodes.values() if n.get("execute") == "time_now"]


def test_the_relative_birth_date_instruction_has_no_concrete_date_to_copy():
    """A date written as an example was copied by the model as if it were today: the instruction is symbolic."""
    do = " ".join(_nodes(VOICE)["Q__SQ_DEC_LB"]["do"])
    assert "2026-11-13" not in do and "2024/11/13" not in do
    assert "never from any example" in do


@pytest.mark.parametrize("slug", [TEXT, VOICE])
def test_the_agent_only_handles_the_surrogate_prequalification(slug):
    """Anything outside the pre-qualification of women interested in being surrogate carriers is politely declined."""
    graph = json.loads((BUNDLES / slug / "graph.json").read_text(encoding="utf-8"))
    policies = " ".join([*graph["say_policies"], *graph["judgment_policies"]])
    assert "you only handle the pre-qualification of women interested in being surrogate carriers" in policies


def test_the_bmi_node_has_no_height_value_to_copy():
    """A height written as an example (160) was repeated by the model as if she had said it."""
    do = " ".join(_nodes(VOICE)["Q__SQ_CALCULATE_BMI"]["do"])
    assert "160" not in do and "1.60" not in do
    assert "multiplying by 100" in do


def test_voice_asks_the_candidate_to_wait_before_the_questions_start():
    """After she agrees to the questions, the agent says one moment: the next steps run several tools before the first question."""
    nodes = _nodes(VOICE)
    wait = nodes["O__OP_WAIT"]
    assert wait["say"] == ["Un momento, por favor."] and wait["say_verbatim"] is True
    assert _targets(wait) == {"O__OP_TO_Q"}
    assert "O__OP_CONSENT_GATE" in _targets(nodes["O__OP_DEC_TALK"]) and "O__OP_CONSENT_GATE" in _targets(nodes["O__OP_DEC_START"])
    assert "O__OP_TO_Q" not in _targets(nodes["O__OP_DEC_TALK"])


def test_the_voice_agent_has_no_counters_for_the_model_to_keep():
    """The retry counters were taken for fields to save and spoken: the limits are plain conditions now."""
    nodes = _nodes(VOICE)
    arithmetic = [
        (node_id, line)
        for node_id, node in nodes.items()
        for line in [*(node.get("do") or []), *(node.get("store") or [])]
        if "] + 1" in line or line.endswith("= 0'") or "_try]" in line
    ]
    assert arithmetic == []
    graph = (BUNDLES / VOICE / "graph.json").read_text(encoding="utf-8")
    assert "repeat_count" not in graph and "_try]" not in graph


def test_the_voice_rules_keep_internal_variables_out_of_the_tools():
    """Only the nodes that list a field call update_custom_field, and the attempts are counted from the conversation."""
    graph = json.loads((BUNDLES / VOICE / "graph.json").read_text(encoding="utf-8"))
    policies = " ".join([*graph["say_policies"], *graph["judgment_policies"]])
    assert "memory slots, retry limits and any other internal variable are never saved with a tool" in policies
    assert "there are no counters to keep" in policies


def test_repeats_and_silences_are_counted_in_a_row_so_isolated_ones_never_end_the_call():
    """The no-input handlers end the call only after a run of repeats or silences, not after a few over the whole call."""
    handlers = {h["node_id"]: h for h in json.loads((BUNDLES / VOICE / "graph.json").read_text(encoding="utf-8"))["global_router"]["handlers"]}
    for node_id in ("HNDLR_REPEAT", "HNDLR_NO_INPUT"):
        text = " ".join(str(r.get("condition_text")) for r in handlers[node_id]["route"])
        assert "in a row" in text and "repeat_count" not in text


def _fields_and_tags_saved_by_the_voice_nodes():
    import re

    fields, tags = set(), set()
    for node in _nodes(VOICE).values():
        do = " ".join(node.get("do") or [])
        if node.get("execute") == "update_custom_field":
            fields.update(re.findall(r"name = '([a-z_]+)'", do))
        if node.get("execute") in ("add_tags", "remove_tags"):
            tags.update(re.findall(r"tags = \['([^']+)'\]", do))
    return fields, tags


def test_the_voice_field_list_is_exactly_what_its_nodes_save():
    """The closed list of fields and tags in the policies is the one the nodes use, so a slot can never pass for a field."""
    import re

    graph = json.loads((BUNDLES / VOICE / "graph.json").read_text(encoding="utf-8"))
    policy = next(p for p in [*graph["say_policies"], *graph["judgment_policies"]] if p.startswith("FIELD LIST:"))
    listed_fields = set(re.search(r"accepts only these names: (.*?)\. add_tags", policy).group(1).split(", "))
    listed_tags = set(re.search(r"only these tags: (.*?)\. Any other", policy).group(1).split(", "))
    fields, tags = _fields_and_tags_saved_by_the_voice_nodes()
    assert listed_fields == fields
    assert listed_tags == tags


def test_voice_never_says_the_interval_between_the_times():
    """The times are offered from the first to the last, without 'cada diez minutos' (it would reveal how long the slots are)."""
    graph = (BUNDLES / VOICE / "graph.json").read_text(encoding="utf-8")
    assert "cada every_minutes" not in graph
    assert "never say the interval between the times" in graph


def test_the_text_agent_does_not_ask_why_she_is_not_interested():
    """A no to the program closes at once in text, as in voice: the reason is not asked."""
    nodes = _nodes(TEXT)
    assert "O__OP_ASK_NOI" not in nodes
    assert _targets(nodes["O__OP_TAG_INT_NO"]) == {"O__OP_END_NO"}


@pytest.mark.parametrize("slug", [TEXT, VOICE])
def test_the_booking_close_names_the_attendance_compensation_and_the_eps_appointment(slug):
    """The close says the 20,000 is a compensation (never a bonus) and recommends the preconception appointment."""
    done = " ".join(_nodes(slug)["SC__SC_DONE"]["say"]).lower()
    assert ("compensación" in done or "compensation" in done) and "bono" not in done and "bonus" not in done
    assert "preconcepcional" in done or "preconception" in done


def test_the_text_agent_sends_its_own_compensation_template():
    """Text sends sofia_compensations_text, voice sends sofia_compensations; the file lists both with the same PDF."""
    text_graph = (BUNDLES / TEXT / "graph.json").read_text(encoding="utf-8")
    voice_graph = (BUNDLES / VOICE / "graph.json").read_text(encoding="utf-8")
    assert "sofia_compensations_text" in text_graph and "sofia_compensations_text" not in voice_graph
    assert "sofia_compensations" in voice_graph
    templates = (BUNDLES.parent / "shared" / "whatsapp_templates.yaml").read_text(encoding="utf-8")
    assert templates.count("infografia-compensacion-pg.pdf") == 2


@pytest.mark.parametrize("slug", [TEXT, VOICE])
def test_a_rejection_by_the_classification_adds_the_rejected_tag_before_the_goodbye(slug):
    """When the classification rejects the candidate, the agent adds the tag 'sofia - rechazada' and then says goodbye."""
    nodes = _nodes(slug)
    tag = nodes["Q__SQ_TAG_REJECTED"]
    assert tag["execute"] == "add_tags" and "sofia - rechazada" in " ".join(tag["do"])
    assert _targets(tag) == {"Q__SQ_BYE_NOFIT"}
    assert "Q__SQ_TAG_REJECTED" in _targets(nodes["Q__SQ_DEC_ELIGIBILITY"])
    # the only way to say goodbye without the tag is an incomplete classification, which is not a rejection
    direct = [r for r in nodes["Q__SQ_DEC_ELIGIBILITY"]["route"] if r["target"] == "Q__SQ_BYE_NOFIT"]
    assert all("Inconclusive" in r["condition_text"] for r in direct)


@pytest.mark.parametrize("slug", [TEXT, VOICE])
def test_the_tags_carry_the_sofia_prefix(slug):
    """Every tag the agents add or remove starts with 'sofia - ' (the names created in GHL)."""
    import re

    graph = (BUNDLES / slug / "graph.json").read_text(encoding="utf-8")
    old = ["'gestante interesada'", "'paciente activa'", "'cita confirmada'", "'cita agendada'", "'pendiente agenda'", "'preaprobada voz'"]
    assert not [tag for tag in old if tag in graph]
    assert re.search(r"sofia - (cita agendada|cita confirmada)", graph) and re.search(r"sofia - pendiente agenda", graph)


def test_voice_only_schedules_the_appointment_it_does_not_confirm_it():
    """Voice adds 'sofia - cita agendada': the appointment is confirmed later, when identification verifies the EPS."""
    node = _nodes(VOICE)["SC__SC_TAG_SET"]
    assert node["execute"] == "add_tags" and "tags = ['sofia - cita agendada']" in " ".join(node["do"])
    assert "cita confirmada" not in (BUNDLES / VOICE / "graph.json").read_text(encoding="utf-8")


def test_text_confirms_the_appointment_at_once_because_the_eps_was_already_verified():
    """Text asks for the document and checks the EPS before booking, so it adds 'sofia - cita confirmada' directly."""
    node = _nodes(TEXT)["SC__SC_TAG_SET"]
    assert node["execute"] == "add_tags" and "tags = ['sofia - cita confirmada']" in " ".join(node["do"])
    assert "cita agendada" not in (BUNDLES / TEXT / "graph.json").read_text(encoding="utf-8")


def _handlers(slug: str) -> dict[str, dict]:
    graph = json.loads((BUNDLES / slug / "graph.json").read_text(encoding="utf-8"))
    return {h["node_id"]: h for h in graph["global_router"]["handlers"]}


def test_voice_handles_corrections_emergencies_legal_advice_and_bank_data():
    """Voice has its own answer for a correction, an emergency, legal advice and payments or bank details."""
    handlers = _handlers(VOICE)
    assert "Q__SQ_APPLY_CORRECTION" in _targets(handlers["HNDLR_CORRECTION"])
    assert _targets(handlers["HNDLR_EMERGENCY"]) == {"CALL_END"}
    assert "no damos asesoría legal" in " ".join(handlers["HNDLR_LEGAL_ADVICE"]["say"])
    assert "no manejamos pagos ni pedimos datos bancarios" in " ".join(handlers["HNDLR_PAYMENTS_DATA"]["say"])
    for hid in ("HNDLR_LEGAL_ADVICE", "HNDLR_PAYMENTS_DATA"):
        assert _targets(handlers[hid]) == {"[current_state]"}  # back to the question she was on


def test_voice_correction_updates_the_answer_and_runs_the_classification_again():
    """A corrected answer is saved and the pre-qualification is evaluated again with it."""
    nodes = _nodes(VOICE)
    apply_ = nodes["Q__SQ_APPLY_CORRECTION"]
    assert "[q__rechecking] = true" in " ".join(apply_["store"])
    fields = {r["condition_text"].split("'")[1] for r in nodes["Q__SQ_DEC_CORRECTION"]["route"]}
    assert {"age", "nationality", "city", "children", "birth", "birth_type", "csections", "abortions", "preeclampsia"} <= fields
    assert {"weight", "height", "drugs", "availability"} <= fields
    assert "Q__SQ_RUN_CLASSIFICATION" in _targets(nodes["Q__SQ_SYNC_NATIONALITY"])  # a corrected nationality does not re-ask the city


def test_identification_keeps_only_the_situations_that_make_sense_for_its_short_flow():
    """Identification does not handle wrong numbers, third parties or repeat requests, and it does handle legal advice."""
    handlers = _handlers(IDENT)
    assert not {"H_WRONG", "H_3P_PRIV", "H_REPEAT"} & set(handlers)
    assert "H_LEGAL_ADVICE" in handlers and _targets(handlers["H_LEGAL_ADVICE"]) == {"[current_state]"}
    assert "O__OP_BYE_WRONG" not in _nodes(IDENT)
