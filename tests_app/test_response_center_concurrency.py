"""Commits de envios públicos coordenados no PostgreSQL, sem substituir a consulta."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event

import pytest
import sqlalchemy as sa
from admin_api_support import api_client
from fastapi.testclient import TestClient
from test_admin_capture_reading import reading_document, stored_capture

from app.api.main import create_app

ORDERS = ["newest", "oldest", "name_asc", "name_desc"]


def post_capture(name):
    document = reading_document()
    answers = {**document["examples"]["answers"], "nome": name, "email": name + "@example.test"}
    with TestClient(create_app()) as public:
        return public.post(
            "/v1/forms/capture-test/submissions",
            json={
                "answers": answers,
                "consent": {"privacy": True, "text_version": "capture-test-v1"},
            },
        )


@contextmanager
def pending_public_capture(deps):
    stored_capture(deps)
    assert post_capture("Ana").status_code == 202
    client = api_client(deps)
    inserted, release = Event(), Event()
    engine = deps.sessions.kw["bind"]
    coordination = {"during_read": False, "committed": False}

    def pause_insert(conn, cursor, statement, parameters, context, executemany):
        if "INSERT INTO submissions" in statement:
            inserted.set()
            assert release.wait(15), "A transação pública deve ser liberada pelo ensaio."
        elif (
            coordination["during_read"]
            and not coordination["committed"]
            and "count(" in statement.lower()
            and "submissions" in statement
        ):
            coordination["committed"] = True
            confirm()

    with ThreadPoolExecutor(max_workers=1) as executor:
        sa.event.listen(engine, "after_cursor_execute", pause_insert)
        future = executor.submit(post_capture, "Zelia")

        def confirm():
            release.set()
            result = future.result(timeout=15)
            assert result.status_code == 202
            return result.json()["submission_id"]

        try:
            assert inserted.wait(15), "O endpoint público deve inserir antes da consulta."
            yield client, confirm, coordination
        finally:
            release.set()
            future.result(timeout=15)
            sa.event.remove(engine, "after_cursor_execute", pause_insert)


@pytest.mark.parametrize("order", ORDERS)
def test_late_public_commit_invalidates_cursor_instead_of_losing_a_submission(deps, order):
    with pending_public_capture(deps) as (client, confirm, _):
        params = {"include_lead_data": True, "order": order, "limit": 1}
        first = client.get("/admin/api/v1/submissions", params=params)
        assert first.status_code == 200
        assert first.json()["total"] == 2
        confirm()
        following = client.get(
            "/admin/api/v1/submissions",
            params={
                **params,
                "limit": 200,
                "cursor": first.json()["next_cursor"],
            },
        )
        assert following.status_code == 422
        assert following.json()["code"] == "validation_failed"
        assert "Reabra" in following.json()["detail"]
        restarted = client.get("/admin/api/v1/submissions", params={**params, "limit": 200})
        assert restarted.status_code == 200
        assert restarted.json()["total"] == len(restarted.json()["items"]) == 3


@pytest.mark.parametrize("order", ORDERS)
def test_one_page_count_and_items_share_visibility_during_public_commit(deps, order):
    with pending_public_capture(deps) as (client, _, coordination):
        coordination["during_read"] = True
        response = client.get(
            "/admin/api/v1/submissions",
            params={
                "include_lead_data": True,
                "order": order,
                "limit": 200,
            },
        )
        assert coordination["committed"]
        assert response.status_code == 200
        page = response.json()
        assert page["total"] == len(page["items"]) == 2


def test_cursor_detects_changed_members_even_when_total_is_unchanged(deps):
    from uuid import UUID

    from app.models import Submission

    with pending_public_capture(deps) as (client, confirm, _):
        first = client.get(
            "/admin/api/v1/submissions", params={"order": "oldest", "limit": 1}
        ).json()
        original = client.get("/admin/api/v1/submissions").json()["items"]
        removed = next(
            row["submission_id"]
            for row in original
            if row["submission_id"] != first["items"][0]["submission_id"]
        )
        confirm()
        with deps.sessions.begin() as session:
            session.execute(sa.delete(Submission).where(Submission.id == UUID(removed)))
        assert client.get("/admin/api/v1/submissions").json()["total"] == 2
        following = client.get(
            "/admin/api/v1/submissions", params={"order": "oldest", "cursor": first["next_cursor"]}
        )
        assert following.status_code == 422
