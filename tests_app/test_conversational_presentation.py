"""Modo conversacional é uma opção de apresentação sem mudar respostas ou contrato de envio."""

from conftest import legacy_definition

from app.admin.form_editor import FormEdit
from app.forms.definition import compile_definition
from app.forms.definition.changes import llm_fingerprint
from app.web.templating import templates


def test_conversational_compiles_without_changing_answer_contract() -> None:
    standard = legacy_definition("demo")
    conversational = {**standard, "presentation": "conversational"}
    before = compile_definition(standard)
    after = compile_definition(conversational)
    assert before.screen.presentation == "standard"
    assert after.screen.presentation == "conversational"
    assert tuple(before.answers_model.model_fields) == tuple(after.answers_model.model_fields)
    assert llm_fingerprint(standard) == llm_fingerprint(conversational)


def test_editor_roundtrip_keeps_conversational_choice() -> None:
    document = {**legacy_definition("demo"), "presentation": "conversational"}
    assert FormEdit.of_document(document).screen()["presentation"] == "conversational"


def test_opening_has_start_only_for_conversational_mode() -> None:
    document = legacy_definition("demo")
    standard = compile_definition(document)
    conversational = compile_definition({**document, "presentation": "conversational"})
    template = templates.env.get_template("public/_hero.html")
    before = template.render(spec=standard, screen=standard.screen)
    after = template.render(spec=conversational, screen=conversational.screen)
    assert "data-conversational-start" not in before
    assert "data-conversational-start" in after
    assert ">Iniciar</button>" in after
