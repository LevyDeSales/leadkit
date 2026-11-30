"""Arquivos reais pela fronteira pública, com dados sintéticos históricos."""

import csv
import io

import pytest
from admin_api_support import api_client
from test_admin_capture_reading import stored_capture


def csv_rows(response):
    assert response.status_code == 200, response.text
    assert response.content.startswith(b"\xef\xbb\xbf")
    assert response.headers["cache-control"] == "no-store"
    assert "attachment;" in response.headers["content-disposition"]
    return list(csv.reader(io.StringIO(response.content.decode("utf-8-sig")), delimiter=";"))


def test_csv_download_reads_historical_capture_and_requires_opt_in(deps):
    submission_id = stored_capture(deps)
    client = api_client(deps)
    path = f"/admin/api/v1/submissions/{submission_id}/export"
    assert client.get(path, params={"format": "csv"}).status_code == 403
    rows = csv_rows(client.get(path, params={"format": "csv", "include_lead_data": True}))
    assert len(rows) == 2
    assert rows[1][0] == submission_id
    assert "marina@example.test" in rows[1]
    assert any("Quais caminhos?" in column for column in rows[0])
    assert "Segundo caminho; Primeiro caminho" in rows[1]
    assert not any("token" in column.lower() for column in rows[0])


def test_excel_matches_csv_and_writes_text_not_formulas(deps):
    from uuid import UUID

    from openpyxl import load_workbook

    from app.models import Submission

    submission_id = stored_capture(deps)
    with deps.sessions.begin() as session:
        submission = session.get_one(Submission, UUID(submission_id))
        submission.answers = {
            **submission.answers,
            "observacao": ' \t=HYPERLINK("https://example.test")\nsegunda linha',
            "zero": 0,
            "false": False,
            "empty": "",
            "postal": "00123",
        }
    client = api_client(deps)
    path = f"/admin/api/v1/submissions/{submission_id}/export"
    rows = csv_rows(client.get(path, params={"format": "csv", "include_lead_data": True}))
    assert '\' \t=HYPERLINK("https://example.test")\nsegunda linha' in rows[1]
    assert "'00123" in rows[1]
    response = client.get(path, params={"format": "xlsx", "include_lead_data": True})
    assert response.status_code == 200, response.text
    book = load_workbook(io.BytesIO(response.content))
    sheet = book["Respostas"]
    assert sheet.freeze_panes == "A2"
    assert sheet.auto_filter.ref
    excel = list(sheet.values)
    assert list(excel[0]) == rows[0]
    assert excel[1][0] == submission_id
    assert "00123" in excel[1]
    assert "0" in excel[1] and "false" in excel[1]
    assert all(cell.data_type != "f" and cell.hyperlink is None for row in sheet for cell in row)
    assert "Dicionário" in book.sheetnames and "Metadados" in book.sheetnames


def test_ui_exports_and_historical_groups_are_usable(deps):
    from test_admin import login

    submission_id = stored_capture(deps)
    client = api_client(deps)
    assert login(client).status_code == 303
    page = client.get("/admin/responses?form=capture-test&order=oldest")
    assert "Baixar CSV" in page.text and "Baixar Excel" in page.text
    assert "datetime-local" in page.text
    assert "capture-test" in page.text
    detail = client.get(f"/admin/responses/{submission_id}?form=capture-test&order=oldest")
    assert "Localizar neste envio" in detail.text
    assert "data-response-group" in detail.text
    assert "order=oldest" in detail.text
    rows = csv_rows(client.get("/admin/responses/export?format=csv&form=capture-test&order=oldest"))
    assert rows[1][0] == submission_id
    failed = client.get(f"/admin/responses/{submission_id}/export?format=invalid&order=oldest")
    assert failed.status_code == 422
    assert "Nenhum arquivo parcial" in failed.text and "order=oldest" in failed.text


def test_exports_include_more_than_two_pages_in_api_order_and_mcp_private_files(deps, tmp_path):
    from datetime import UTC, datetime, timedelta
    from pathlib import Path
    from uuid import UUID

    from admin_mcp_live import Live
    from openpyxl import load_workbook

    from app.models import Submission

    original_id = stored_capture(deps)
    with deps.sessions.begin() as session:
        original = session.get_one(Submission, UUID(original_id))
        for index in range(405):
            session.add(
                Submission(
                    id=UUID(int=index + 1),
                    lead_id=original.lead_id,
                    form_slug=original.form_slug,
                    form_version=original.form_version,
                    form_version_number=1,
                    answers=original.answers,
                    consent={},
                    idempotency_key=f"export-{index}",
                    created_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=index),
                )
            )
    client = api_client(deps)
    params = {"form": "capture-test", "order": "oldest", "include_lead_data": True}
    ids = []
    cursor = None
    pages = 0
    while True:
        client.clock.advance(120)
        page = client.get(
            "/admin/api/v1/submissions",
            params={**params, "limit": 200, **({"cursor": cursor} if cursor else {})},
        ).json()
        ids.extend(row["submission_id"] for row in page["items"])
        pages += 1
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert pages == 3 and len(ids) == 406
    client.clock.advance(120)
    rows = csv_rows(
        client.get("/admin/api/v1/submissions/export", params={**params, "format": "csv"})
    )
    assert [row[0] for row in rows[1:]] == ids
    client.clock.advance(120)
    xlsx = client.get("/admin/api/v1/submissions/export", params={**params, "format": "xlsx"})
    assert xlsx.status_code == 200, xlsx.text
    book = load_workbook(io.BytesIO(xlsx.content))
    assert [row[0] for row in list(book["Respostas"].values)[1:]] == ids
    live = Live(client, tmp_path, lead_data=True, pace=True)
    try:
        for format in ("csv", "xlsx"):
            output = live.call("export_submissions", {**params, "format": format})
            assert not output.is_error, output.text
            assert "marina@example.test" not in output.text
            path = Path(
                next(
                    line.removeprefix("caminho: ")
                    for line in output.text.splitlines()
                    if line.startswith("caminho: ")
                )
            )
            assert path.suffix == "." + format and path.stat().st_mode & 0o777 == 0o600
            assert len(path.read_bytes()) > 0 and "sha256:" in output.text
    finally:
        live.close()


@pytest.mark.parametrize("role,opt_in", [("leitura", False), ("leitura", True), ("total", False)])
def test_export_pii_cannot_be_downloaded_without_authority(deps, tmp_path, role, opt_in):
    from admin_mcp_live import Live

    stored_capture(deps)
    client = api_client(deps, role=role)
    if role != "total":
        assert (
            client.get("/admin/api/v1/submissions/export?include_lead_data=true").status_code == 403
        )
    live = Live(client, tmp_path, lead_data=opt_in)
    try:
        assert "export_submissions" not in live.tools
        assert "export_submission" not in live.tools
    finally:
        live.close()


def test_excel_refuses_long_cells_but_csv_conserves_content(deps):
    from uuid import UUID

    from app.models import Submission

    submission_id = stored_capture(deps)
    with deps.sessions.begin() as session:
        submission = session.get_one(Submission, UUID(submission_id))
        submission.answers = {**submission.answers, "observacao": "á" * 32768}
    client = api_client(deps)
    path = f"/admin/api/v1/submissions/{submission_id}/export"
    refused = client.get(path, params={"format": "xlsx", "include_lead_data": True})
    assert refused.status_code == 422 and "CSV" in refused.json()["detail"]
    rows = csv_rows(client.get(path, params={"format": "csv", "include_lead_data": True}))
    assert "á" * 32768 in rows[1]


def test_columns_reuse_only_identical_historical_questions(deps):
    from copy import deepcopy
    from uuid import UUID, uuid4

    import sqlalchemy as sa
    from openpyxl import load_workbook
    from test_admin import new_lead_job
    from test_admin_capture_reading import reading_document

    from app.forms.definition import fingerprint
    from app.models import Form, FormVersion, Submission

    document = reading_document()
    original_id = stored_capture(deps, document)
    with deps.sessions.begin() as session:
        original = session.get_one(Submission, UUID(original_id))
        form_id = session.scalar(sa.select(Form.id).where(Form.slug == "capture-test"))
        for version in (2, 3):
            changed = deepcopy(document)
            changed["steps"][-1]["questions"].append(
                {
                    "name": "genero",
                    "kind": "text",
                    "label": "Seu gênero",
                    "required": False,
                    "max_length": 100,
                }
            )
            if version == 3:
                changed["steps"][-1]["questions"][-3]["options"][0]["label"] = (
                    "Opção mudou; integral"
                )
            session.add(
                FormVersion(
                    form_id=form_id,
                    number=version,
                    definition=changed,
                    fingerprint=fingerprint(changed),
                    note="Versão sintética",
                    published_by="operadora",
                )
            )
            session.add(
                Submission(
                    id=uuid4(),
                    lead_id=original.lead_id,
                    form_slug=original.form_slug,
                    form_version=original.form_version,
                    form_version_number=version,
                    answers={**original.answers, "genero": "Texto sintético"},
                    consent={},
                    idempotency_key=f"historical-{version}",
                )
            )
    pdf_job = new_lead_job(deps, "Outra participante", "outra@example.test")
    client = api_client(deps)
    rows = csv_rows(
        client.get("/admin/api/v1/submissions/export?include_lead_data=true&order=oldest")
    )
    names = [
        h
        for h in rows[0]
        if h.startswith("capture-test · nome · ") and not h.endswith("[JSON original]")
    ]
    choices = [
        h for h in rows[0] if " · preferencias · " in h and not h.endswith("[JSON original]")
    ]
    assert len(names) == 1 and "v1,2,3" in names[0]
    assert len(choices) == 2
    gender = next(i for i, h in enumerate(rows[0]) if " · genero · " in h)
    assert rows[1][gender] == "[Não pertence à versão]"
    assert "Segundo caminho; Primeiro caminho" in rows[1]
    assert "Segundo caminho; Opção mudou; integral" in rows[3]
    assert len(rows) == 5
    assert rows[4][0] == str(pdf_job.submission_id)
    assert any(column.startswith("demo · nome · ") for column in rows[0])
    xlsx = client.get(
        "/admin/api/v1/submissions/export?include_lead_data=true&order=oldest&format=xlsx"
    )
    book = load_workbook(io.BytesIO(xlsx.content))
    assert next(iter(book["Respostas"].values)) == tuple(rows[0])


def test_mcp_stdio_downloads_over_real_local_http(deps, tmp_path):
    import asyncio
    import json
    import socket
    import sys
    import threading
    import time
    from pathlib import Path

    import uvicorn
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    submission_id = stored_capture(deps)
    client = api_client(deps)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    server = uvicorn.Server(
        uvicorn.Config(client.app, log_level="error", lifespan="off", access_log=False)
    )
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.01)
    assert server.started
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "app.admin_mcp"],
        cwd=str(Path(__file__).resolve().parents[1]),
        env={
            "GERADOR_API_URL": f"http://127.0.0.1:{listener.getsockname()[1]}/admin/api/v1",
            "GERADOR_API_KEY": client.key.key,
            "GERADOR_MCP_LEAD_DATA": "1",
            "GERADOR_MCP_DOWNLOAD_DIR": str(tmp_path / "private"),
        },
    )

    async def scenario():
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            assert {"export_submissions", "export_submission"} <= {
                tool.name for tool in tools.tools
            }
            for format in ("csv", "xlsx"):
                result = await session.call_tool(
                    "export_submission",
                    {"submission_id": submission_id, "format": format, "include_lead_data": True},
                )
                assert not result.isError, result.content
                text = result.content[0].text
                assert "marina@example.test" not in text
                assert "sha256:" in text and f".{format}" in text
            result = await session.call_tool("get_submission", {"submission_id": submission_id})
            assert json.loads(result.content[0].text)["lead_data"] is None

    try:
        asyncio.run(scenario())
        assert {path.suffix for path in (tmp_path / "private").iterdir()} == {".csv", ".xlsx"}
    finally:
        server.should_exit = True
        thread.join(10)
        listener.close()


def test_export_limits_refuse_before_any_partial_file(deps):
    from uuid import UUID, uuid4

    import sqlalchemy as sa

    from app.models import Submission

    submission_id = stored_capture(deps)
    with deps.sessions.begin() as session:
        original = session.get_one(Submission, UUID(submission_id))
        session.execute(
            sa.insert(Submission),
            [
                {
                    "id": uuid4(),
                    "lead_id": original.lead_id,
                    "form_slug": original.form_slug,
                    "form_version": original.form_version,
                    "form_version_number": 1,
                    "answers": {},
                    "consent": {},
                    "idempotency_key": f"limit-{index}",
                }
                for index in range(10000)
            ],
        )
    client = api_client(deps)
    for format in ("csv", "xlsx"):
        result = client.get(
            "/admin/api/v1/submissions/export", params={"include_lead_data": True, "format": format}
        )
        assert result.status_code == 422
        assert "10000" in result.json()["detail"]
        assert "content-disposition" not in result.headers


@pytest.mark.parametrize(
    "value",
    ["=1+1", "+1", "-1", "@SUM(A1)", " \t\r=1", "\x01+2", "\ufeff\u200b=3", "000123", "001e5"],
)
def test_csv_neutralizes_formulas_and_preserves_original_json(deps, value):
    from uuid import UUID

    from app.models import Submission

    submission_id = stored_capture(deps)
    with deps.sessions.begin() as session:
        original = session.get_one(Submission, UUID(submission_id))
        original.answers = {**original.answers, "observacao": value}
    result = api_client(deps).get(
        f"/admin/api/v1/submissions/{submission_id}/export?include_lead_data=true"
    )
    rows = csv_rows(result)
    assert "'" + value in rows[1]
    import json

    assert json.dumps(value, ensure_ascii=False, separators=(",", ":")) in rows[1]


def test_invalid_filter_keeps_other_precise_local_dates(deps):
    from test_admin import login

    client = api_client(deps)
    assert login(client).status_code == 303
    page = client.get(
        "/admin/responses",
        params={
            "form_version": 0,
            "received_from": "2026-11-01T12:34:56.123456+00:00",
            "received_until": "2026-11-02T12:34:56.123456+00:00",
        },
    )
    assert page.status_code == 422
    assert 'value="2026-11-01T09:34:56.123456"' in page.text
    assert 'value="2026-11-02T09:34:56.123456"' in page.text
