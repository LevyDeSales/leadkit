"""Consulta unificada por envio nas fronteiras HTTP e MCP, sem geração externa."""

import pytest
from admin_api_support import api_client, url_of
from test_admin import login
from test_admin_capture_reading import stored_capture


@pytest.mark.parametrize(
    "role,opt_in", [("leitura", False), ("leitura", True), ("total", False), ("total", True)]
)
def test_center_api_and_mcp_protect_identity(deps, tmp_path, role, opt_in):
    from admin_mcp_live import Live

    submission_id = stored_capture(deps)
    client = api_client(deps, role=role)
    for path in ("/admin/api/v1/submissions", f"/admin/api/v1/submissions/{submission_id}"):
        response = client.get(path)
        assert response.status_code == 200
        assert "marina@example.test" not in response.text
        response = client.get(path, params={"include_lead_data": True})
        assert response.status_code == (200 if role == "total" else 403)
    for params in ({"q": "Marina"}, {"order": "name_asc"}, {"order": "name_desc"}):
        assert client.get("/admin/api/v1/submissions", params=params).status_code == 403
    live = Live(client, tmp_path, lead_data=opt_in)
    try:
        state = live.ok("list_submissions", {})
        assert state["items"][0]["lead_data"] is None
        if role == "total" and opt_in:
            page = live.ok(
                "list_submissions", {"include_lead_data": True, "q": "marina", "order": "name_asc"}
            )
            assert page["items"][0]["submission_id"] == submission_id
            detail = live.ok(
                "get_submission", {"submission_id": submission_id, "include_lead_data": True}
            )
            assert detail["lead_data"]["answers"]["preferencias"] == ["b", "a"]
        else:
            schema = live.tools["list_submissions"].input_schema["properties"]
            assert "q" not in schema
            assert schema["order"]["enum"] == ["newest", "oldest"]
            for params in ({"q": "Marina"}, {"include_lead_data": True}, {"order": "name_asc"}):
                assert live.call("list_submissions", params).is_error
    finally:
        live.close()


def test_center_lists_and_reads_historical_submission(deps):
    submission_id = stored_capture(deps)
    client = api_client(deps)
    page = client.get(url_of("list_submissions"))
    assert page.status_code == 200
    item = page.json()["items"][0]
    assert item["submission_id"] == submission_id
    assert item["generation"] == "none"
    assert item["status"] == "captured"
    assert item["lead_data"] is None
    detail = client.get(
        url_of("get_submission", submission_id=submission_id), params={"include_lead_data": True}
    )
    assert detail.status_code == 200
    assert detail.json()["lead_data"]["identity"]["email"] == "marina@example.test"
    assert detail.json()["lead_data"]["answer_rows"]


def test_center_ui_lists_and_reads_without_losing_selection(deps):
    submission_id = stored_capture(deps)
    client = api_client(deps)
    assert login(client).status_code == 303
    page = client.get("/admin/responses?form=capture-test&order=oldest")
    assert page.status_code == 200
    assert submission_id in page.text
    assert "Marina" in page.text
    assert "1 envio" in page.text
    assert "/admin?form=capture-test" in page.text and "/admin/captures" in page.text
    detail = client.get(f"/admin/responses/{submission_id}?form=capture-test&order=oldest")
    assert detail.status_code == 200
    assert "Quais caminhos?" in detail.text
    assert "order=oldest" in detail.text
    assert "marina@example.test" in detail.text
    invalid = client.get("/admin/responses?received_from=sem-fuso")
    assert invalid.status_code == 422
    assert "filtros" in invalid.text.lower()
    assert 'value="sem-fuso"' in invalid.text
    assert 'href="#response-received_from"' in invalid.text


def test_invalid_version_error_targets_and_describes_the_preserved_field(deps):
    import re

    client = api_client(deps)
    assert login(client).status_code == 303
    page = client.get("/admin/responses?form_version=0")
    assert page.status_code == 422
    target = re.search(r'href="#([^"]+)">Revisar filtro', page.text)[1]
    field = re.search(r'<input[^>]+name="form_version"[^>]*>', page.text)[0]
    assert f'id="{target}"' in field
    assert f'for="{target}"' in page.text
    assert 'value="0"' in field
    assert 'aria-invalid="true"' in field
    assert 'aria-describedby="response-filter-error"' in field


@pytest.mark.parametrize(
    "name,query",
    [
        ("ZÉLIA", "zélia"),
        ("zélia", "ZÉLIA"),
        ("ÂNGELA ÇÃO", "ângela ção"),
        ("ângela ção", "ÂNGELA ÇÃO"),
    ],
)
def test_accented_case_search_and_order_are_consistent(deps, name, query):
    from test_admin import new_lead_job

    wanted = new_lead_job(deps, name, "accent@example.test")
    first = new_lead_job(deps, "ANA", "ana@example.test")
    mirror = new_lead_job(deps, query, "mirror@example.test")
    client = api_client(deps)
    result = client.get("/admin/api/v1/submissions", params={"include_lead_data": True, "q": query})
    assert result.status_code == 200
    assert {row["submission_id"] for row in result.json()["items"]} == {
        str(wanted.submission_id),
        str(mirror.submission_id),
    }
    # Caixa equivalente deve empatar e usar recebimento, em vez dos bytes da maiúscula.
    for order, expected in (
        ("name_asc", [first, wanted, mirror]),
        ("name_desc", [mirror, wanted, first]),
    ):
        page = client.get(
            "/admin/api/v1/submissions", params={"include_lead_data": True, "order": order}
        )
        assert [row["submission_id"] for row in page.json()["items"]] == [
            str(job.submission_id) for job in expected
        ]


@pytest.mark.parametrize("order", ["newest", "oldest", "name_asc", "name_desc"])
def test_center_cursor_has_stable_ties_and_excludes_concurrent_arrivals(deps, order):
    from datetime import UTC, datetime
    from uuid import UUID

    from test_admin import new_lead_job

    from app.models import Submission

    ids = []
    for number in range(3):
        job = new_lead_job(deps, "Mesmo nome", f"p{number}@example.test")
        ids.append(str(job.submission_id))
    with deps.sessions.begin() as session:
        for submission_id in ids:
            session.get_one(Submission, UUID(submission_id)).created_at = datetime(
                2026, 1, 1, tzinfo=UTC
            )
    ids.sort(reverse=order in ("newest", "name_desc"))
    client = api_client(deps)
    params = {"order": order, "include_lead_data": True, "limit": 1}
    page = client.get("/admin/api/v1/submissions", params=params).json()
    assert [row["submission_id"] for row in page["items"]] == ids[:1]
    new_lead_job(deps, "Chegada concorrente", "new@example.test")
    cursor = page["next_cursor"]
    seen = ids[:1]
    while cursor:
        page = client.get("/admin/api/v1/submissions", params={**params, "cursor": cursor}).json()
        assert page["total"] == 3
        seen.extend(row["submission_id"] for row in page["items"])
        cursor = page["next_cursor"]
    assert seen == ids
    # Cursor de outra seleção não pode deslocar a leitura.
    first = client.get("/admin/api/v1/submissions", params=params).json()
    refused = client.get(
        "/admin/api/v1/submissions",
        params={**params, "cursor": first["next_cursor"], "form": "other"},
    )
    assert refused.status_code == 422


def test_center_combines_filters_preserves_attempts_and_distinguishes_same_contact(deps):
    from datetime import UTC, datetime

    from test_admin import new_lead_job

    from app import jobs
    from app.models import Job, Submission

    capture_id = stored_capture(deps)
    job = new_lead_job(deps, "Marina", "marina@example.test")
    second = new_lead_job(deps, "Marina", "outro@example.test")
    with deps.sessions.begin() as session:
        # Dois envios são distintos mesmo se o cadastro compartilhado muda depois.
        first_submission = session.get_one(Submission, job.submission_id)
        other_submission = session.get_one(Submission, second.submission_id)
        other_submission.lead_id = first_submission.lead_id
        first_submission.created_at = datetime(2026, 1, 1, 3, tzinfo=UTC)
        jobs.fail(session, job.id, 1, "internal", "Falha sintética")
    with deps.sessions.begin() as session:
        assert (
            jobs.reprocess(session, job.id, actor="operadora", reason="Nova tentativa sintética")
            == 2
        )
        session.get_one(Job, job.id).status = "failed"
    client = api_client(deps)
    all_rows = client.get("/admin/api/v1/submissions").json()
    assert all_rows["total"] == 3
    assert len({row["submission_id"] for row in all_rows["items"]}) == 3
    assert capture_id in {row["submission_id"] for row in all_rows["items"]}
    params = {
        "form": "demo",
        "form_version": 1,
        "received_from": "2026-01-01T00:00:00-03:00",
        "received_until": "2026-01-02T00:00:00-03:00",
        "generation": "pdf",
        "status": "failed",
        "q": "MARINA",
        "include_lead_data": True,
    }
    page = client.get("/admin/api/v1/submissions", params=params)
    assert page.status_code == 200
    assert page.json()["total"] == 1
    item = page.json()["items"][0]
    assert item["submission_id"] == str(job.submission_id)
    assert item["attempt"] == 2
    assert item["lead_data"]["identity"]["email"] == "marina@example.test"
    for changed in (
        {"form_version": 2},
        {"status": "queued"},
        {"generation": "none"},
        {"q": "%"},
        {"received_until": "2026-01-01T00:00:00-03:00", "received_from": None},
    ):
        response = client.get(
            "/admin/api/v1/submissions",
            params={k: v for k, v in {**params, **changed}.items() if v is not None},
        )
        assert response.status_code == 200
        assert response.json()["items"] == []


@pytest.mark.parametrize("status", ["queued", "running", "completed", "failed"])
def test_center_keeps_pdf_submissions_in_every_generation_state(deps, status):
    from test_admin import new_lead_job

    from app.models import Job

    job = new_lead_job(deps, "Histórica", "historic@example.test")
    with deps.sessions.begin() as session:
        session.get_one(Job, job.id).status = status
    client = api_client(deps)
    page = client.get("/admin/api/v1/submissions", params={"status": status, "generation": "pdf"})
    assert page.status_code == 200
    assert page.json()["total"] == 1
    assert page.json()["items"][0]["submission_id"] == str(job.submission_id)


def test_center_without_history_keeps_raw_values_and_never_guesses_current_identity(deps):
    from uuid import UUID

    from app.models import Lead, Submission

    submission_id = stored_capture(deps)
    with deps.sessions.begin() as session:
        row = session.get_one(Submission, UUID(submission_id))
        row.form_version_number = 99
        session.get_one(Lead, row.lead_id).name = "Cadastro atual proibido"
        row.answers = {
            "zero": 0,
            "false": False,
            "empty": "",
            "multiple": ["b", "a"],
            "html": "<script>privado</script>",
        }
    client = api_client(deps)
    result = client.get(
        f"/admin/api/v1/submissions/{submission_id}", params={"include_lead_data": True}
    )
    assert result.status_code == 200
    item = result.json()
    assert item["generation"] == "unknown" and item["status"] == "captured"
    assert item["historical_version_available"] is False
    assert item["lead_data"]["identity"] is None
    assert {row["name"]: row["value_text"] for row in item["lead_data"]["answer_rows"]} == {
        "zero": "0",
        "false": "false",
        "empty": "Resposta vazia",
        "multiple": '["b", "a"]',
        "html": "<script>privado</script>",
    }
    assert "Cadastro atual proibido" not in result.text
    assert login(client).status_code == 303
    page = client.get(f"/admin/responses/{submission_id}")
    assert "Versão histórica indisponível" in page.text
    assert "&lt;script&gt;privado&lt;/script&gt;" in page.text
    assert "<script>privado" not in page.text


@pytest.mark.parametrize(
    "params",
    [
        {"form_version": 0},
        {"generation": "invalid"},
        {"status": "invalid"},
        {"order": "invalid"},
        {"received_from": "2026-01-01T00:00:00"},
        {"received_from": "2026-02-01T00:00:00Z", "received_until": "2026-01-01T00:00:00Z"},
        {"cursor": "invalid"},
        {"limit": 0},
        {"limit": 201},
    ],
)
def test_center_rejects_invalid_query_with_safe_errors(deps, params):
    client = api_client(deps)
    response = client.get("/admin/api/v1/submissions", params=params)
    assert response.status_code == 422
    assert response.json()["code"] == "validation_failed"


def test_center_orders_and_searches_historical_identity_not_shared_contact(deps):
    from test_admin import new_lead_job

    from app.models import Lead, Submission

    first = new_lead_job(deps, "Zélia", "zelia@example.test")
    second = new_lead_job(deps, "ana", "ana@example.test")
    with deps.sessions.begin() as session:
        submission = session.get_one(Submission, first.submission_id)
        session.get_one(Lead, submission.lead_id).name = "AAA cadastro atual"
    client = api_client(deps)
    for order, expected in (("name_asc", [second, first]), ("name_desc", [first, second])):
        response = client.get(
            "/admin/api/v1/submissions", params={"include_lead_data": True, "order": order}
        )
        assert [row["submission_id"] for row in response.json()["items"]] == [
            str(job.submission_id) for job in expected
        ]
    for q, expected in (
        ("zÉLia", [first]),
        ("zelia@", [first]),
        (str(second.submission_id), [second]),
        (first.public_id, [first]),
        ("AAA cadastro atual", []),
    ):
        response = client.get(
            "/admin/api/v1/submissions", params={"include_lead_data": True, "q": q}
        )
        assert [row["submission_id"] for row in response.json()["items"]] == [
            str(job.submission_id) for job in expected
        ]


def test_center_name_cursor_round_trips_long_valid_identity_without_copying_it(deps):
    from fastapi.testclient import TestClient
    from test_admin_capture_reading import reading_document

    from app.api.main import create_app

    document = reading_document()
    for step in document["steps"]:
        for question in step["questions"]:
            if question["name"] == "nome":
                question["max_length"] = 3000
    document["examples"]["answers"]["nome"] = "A" * 1600 + "B"
    first = stored_capture(deps, document)
    document["examples"]["answers"]["nome"] = "A" * 1600 + "C"
    with TestClient(create_app()) as public:
        response = public.post(
            "/v1/forms/capture-test/submissions",
            json={
                "answers": document["examples"]["answers"],
                "consent": {"privacy": True, "text_version": "capture-test-v1"},
            },
        )
    assert response.status_code == 202
    second = response.json()["submission_id"]
    client = api_client(deps)
    params = {"include_lead_data": True, "order": "name_asc", "limit": 1}
    page = client.get("/admin/api/v1/submissions", params=params)
    assert page.status_code == 200
    assert page.json()["items"][0]["submission_id"] == first
    cursor = page.json()["next_cursor"]
    assert len(cursor) < 2000
    following = client.get("/admin/api/v1/submissions", params={**params, "cursor": cursor})
    assert following.status_code == 200
    assert following.json()["items"][0]["submission_id"] == second


def test_center_keeps_labels_and_generation_of_each_published_version(deps):
    from copy import deepcopy

    import sqlalchemy as sa
    from fastapi.testclient import TestClient
    from test_admin_capture_reading import reading_document

    from app.api.main import create_app
    from app.forms.definition import fingerprint
    from app.models import Form, FormVersion

    document = reading_document()
    submission_id = stored_capture(deps, document)
    changed = deepcopy(document)
    changed["steps"][-1]["questions"][-2]["label"] = "Pergunta nova"
    changed["steps"][-1]["questions"][-2]["options"][0]["label"] = "Rótulo novo"
    with deps.sessions.begin() as session:
        form_id = session.scalar(sa.select(Form.id).where(Form.slug == "capture-test"))
        session.add(
            FormVersion(
                form_id=form_id,
                number=2,
                definition=changed,
                fingerprint=fingerprint(changed),
                note="Versão sintética",
                published_by="operadora",
            )
        )
    with TestClient(create_app()) as public:
        created = public.post(
            "/v1/forms/capture-test/submissions",
            json={
                "answers": changed["examples"]["answers"],
                "consent": {"privacy": True, "text_version": "capture-test-v1"},
            },
        )
    assert created.status_code == 202
    client = api_client(deps)
    old = client.get(
        f"/admin/api/v1/submissions/{submission_id}", params={"include_lead_data": True}
    )
    assert "Quais caminhos?" in old.text
    assert "Segundo caminho; Primeiro caminho" in old.text
    assert "Pergunta nova" not in old.text and "Rótulo novo" not in old.text
    current = client.get(
        f"/admin/api/v1/submissions/{created.json()['submission_id']}",
        params={"include_lead_data": True},
    )
    assert "Pergunta nova" in current.text and "Rótulo novo" in current.text
    assert client.get("/admin/api/v1/submissions", params={"form_version": 1}).json()["total"] == 1
    assert client.get("/admin/api/v1/submissions", params={"form_version": 2}).json()["total"] == 1


def test_center_reads_have_no_processing_or_delivery_effect(deps, monkeypatch, tmp_path):
    from admin_mcp_live import Live
    from test_admin import new_lead_job

    job = new_lead_job(deps, "Somente leitura", "read@example.test")
    stored_capture(deps)

    def forbidden(*args, **kwargs):
        raise AssertionError("Consulta não chama serviço externo")

    monkeypatch.setattr(deps.pdf, "render", forbidden)
    monkeypatch.setattr(deps.llm, "generate", forbidden)
    client = api_client(deps)
    before = client.get(f"/admin/api/v1/jobs/{job.public_id}").json()
    live = Live(client, tmp_path, lead_data=True)
    try:
        for _ in range(2):
            assert live.ok("list_submissions", {"include_lead_data": True})["total"] == 2
            assert (
                live.ok(
                    "get_submission",
                    {"submission_id": str(job.submission_id), "include_lead_data": True},
                )["attempt"]
                == 1
            )
    finally:
        live.close()
    assert login(client).status_code == 303
    assert client.get("/admin/responses").status_code == 200
    assert client.get(f"/admin/responses/{job.submission_id}").status_code == 200
    after = client.get(f"/admin/api/v1/jobs/{job.public_id}").json()
    assert before == after
    assert client.get("/admin/api/v1/submissions").json()["total"] == 2
