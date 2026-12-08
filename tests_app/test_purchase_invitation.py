"""Convite do pedido e vínculo no aceite público da ficha."""

from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import psycopg
import pytest
import sqlalchemy as sa
from admin_api_support import bearer, make_api, new_key, url_of
from fastapi.testclient import TestClient
from test_admin import FakeClock
from test_public import VALID_FORM, tags

from app import purchase_invitation
from app.api.main import create_app
from app.models import Job, Submission
from app.tokens import TokenError

NOW = datetime(2026, 12, 5, 6, tzinfo=UTC)


def test_invitation_belongs_to_the_form_and_expires(deps):
    reference = purchase_invitation.OrderReference(3, 812)
    token = purchase_invitation.issue(deps.signer, "demo", reference, NOW)
    assert purchase_invitation.verify(deps.signer, "demo", token, NOW) == reference
    with pytest.raises(TokenError):
        purchase_invitation.verify(deps.signer, "outro", token, NOW)
    with pytest.raises(TokenError):
        purchase_invitation.verify(deps.signer, "demo", token, NOW + timedelta(seconds=1))
    with pytest.raises(TokenError):
        purchase_invitation.verify(deps.signer, "demo", token.replace("-812-", "-813-"), NOW)


def test_only_authenticated_invites_supply_purchase_context(deps, monkeypatch):
    monkeypatch.setattr(purchase_invitation, "PILOT_FORM_SLUG", "demo")
    monkeypatch.setattr(purchase_invitation, "utcnow", lambda: NOW)

    async def trigger(job_id, attempt):
        return "run-fake"

    app = create_app(trigger=trigger)
    client = TestClient(app)
    assert client.get("/p/demo?invite=invalid").status_code == 404

    order = purchase_invitation.OrderReference(3, 812)
    invite = purchase_invitation.issue(deps.signer, "demo", order, NOW + timedelta(days=1))
    page = client.get("/p/demo", params={"invite": invite})
    assert page.status_code == 200 and page.headers["referrer-policy"] == "no-referrer"
    assert tags(page.text, "input", name="_idem")[0]["value"] == invite

    payload = {**VALID_FORM, "_idem": invite}
    first = client.post("/p/demo", data=payload, follow_redirects=False)
    assert first.status_code == 303
    reissued = purchase_invitation.issue(deps.signer, "demo", order, NOW + timedelta(days=2))
    fresh_browser = TestClient(app)
    reopened = fresh_browser.get("/p/demo", params={"invite": reissued})
    assert reopened.status_code == 200 and "set-cookie" not in reopened.headers
    assert first.headers["location"].split("?")[0] not in reopened.text
    conflicting = fresh_browser.post(
        "/p/demo",
        data={**payload, "_idem": reissued, "principal_desafio": "vendas"},
        follow_redirects=False,
    )
    assert conflicting.status_code == 409
    assert "Já recebemos uma ficha para este pedido." in conflicting.text
    assert "location" not in conflicting.headers
    assert tags(conflicting.text, "input", name="_idem")[0]["value"] == reissued
    replay = fresh_browser.post(
        "/p/demo", data={**payload, "_idem": reissued}, follow_redirects=False
    )
    assert replay.status_code == 303 and replay.headers["location"] == first.headers["location"]
    forged = client.post("/p/demo", data={**payload, "_idem": invite.replace("-812-", "-813-")})
    assert forged.status_code == 404
    assert (
        client.post(
            "/v1/forms/demo/submissions", headers={"Idempotency-Key": order.key}
        ).status_code
        == 422
    )

    ordinary = client.post("/p/demo", data=VALID_FORM, follow_redirects=False)
    assert ordinary.status_code == 303
    another_invite = purchase_invitation.issue(
        deps.signer, "demo", purchase_invitation.OrderReference(3, 813), NOW + timedelta(days=1)
    )
    another = client.post(
        "/p/demo", data={**payload, "_idem": another_invite}, follow_redirects=False
    )
    assert another.status_code == 303 and another.headers["location"] != first.headers["location"]
    with deps.sessions() as session:
        bindings = session.execute(
            sa.select(Submission.purchase_account_id, Submission.purchase_order_id, Job.public_id)
            .join(Job, Job.submission_id == Submission.id)
            .order_by(Submission.purchase_order_id.nulls_last())
        ).all()
    assert bindings == [
        (3, 812, first.headers["location"].split("/")[2]),
        (3, 813, another.headers["location"].split("/")[2]),
        (None, None, ordinary.headers["location"].split("/")[2]),
    ]


def test_damaged_invitation_does_not_fall_back_to_the_ordinary_form(deps, monkeypatch):
    monkeypatch.setattr(purchase_invitation, "PILOT_FORM_SLUG", "demo")
    monkeypatch.setattr(purchase_invitation, "utcnow", lambda: NOW)
    launched = []

    async def trigger(job_id, attempt):
        launched.append((job_id, attempt))
        return "synthetic-run"

    client = TestClient(create_app(trigger=trigger))
    reference = purchase_invitation.OrderReference(3, 812)
    token = purchase_invitation.issue(deps.signer, "demo", reference, NOW + timedelta(days=1))
    expired = purchase_invitation.issue(deps.signer, "demo", reference, NOW - timedelta(seconds=1))
    displayed = client.get("/p/demo", params={"invite": token})
    assert tags(displayed.text, "input", name="_convite_compra")[0]["value"] == "1"
    assert not tags(client.get("/p/demo").text, "input", name="_convite_compra")

    for fields in (
        {"_idem": f" {token}"},
        {"_idem": token.replace("lkp1-", "lkp2-", 1)},
        {"_convite_compra": "1", "_idem": token.replace("lkp1-", "invalido-", 1)},
        {"_convite_compra": "1", "_idem": expired},
    ):
        response = client.post("/p/demo", data={**VALID_FORM, **fields}, follow_redirects=False)
        assert response.status_code == 404

    duplicate = client.post(
        "/p/demo",
        content=urlencode(
            [
                *({**VALID_FORM, "_convite_compra": "1", "_idem": token}).items(),
                ("_idem", token),
            ],
            doseq=True,
        ),
        headers={"content-type": "application/x-www-form-urlencoded"},
        follow_redirects=False,
    )
    assert duplicate.status_code == 404
    with deps.sessions() as session:
        assert session.scalar(sa.select(sa.func.count()).select_from(Submission)) == 0
        assert session.scalar(sa.select(sa.func.count()).select_from(Job)) == 0
    assert launched == []


def test_confirmation_discards_only_its_fresh_draft(deps, monkeypatch):
    monkeypatch.setattr(purchase_invitation, "PILOT_FORM_SLUG", "demo")
    monkeypatch.setattr(purchase_invitation, "utcnow", lambda: NOW)

    async def trigger(job_id, attempt):
        return "synthetic-run"

    client = TestClient(create_app(trigger=trigger))
    common = client.get("/p/demo")
    common_draft = tags(common.text, "form")[0]["data-draft-key"]
    old = client.post("/p/demo", data=VALID_FORM, follow_redirects=False)
    old_path = old.headers["location"]
    assert tags(client.get(old_path).text, "body")[0]["data-clear-draft"] == common_draft

    invites = [
        purchase_invitation.issue(
            deps.signer,
            "demo",
            purchase_invitation.OrderReference(3, order),
            NOW + timedelta(days=1),
        )
        for order in (812, 813)
    ]
    drafts = [
        tags(client.get("/p/demo", params={"invite": invite}).text, "form")[0]["data-draft-key"]
        for invite in invites
    ]
    assert len({common_draft, *drafts}) == 3
    accepted = client.post(
        "/p/demo",
        data={**VALID_FORM, "_convite_compra": "1", "_idem": invites[0]},
        follow_redirects=False,
    )
    location = accepted.headers["location"]
    assert "data-clear-draft" not in tags(client.get(old_path).text, "body")[0]
    assert tags(client.get(location).text, "body")[0]["data-clear-draft"] == drafts[0]
    assert "data-clear-draft" not in tags(client.get(location).text, "body")[0]
    assert (
        tags(client.get("/p/demo", params={"invite": invites[1]}).text, "form")[0]["data-draft-key"]
        == drafts[1]
    )


def test_pilot_invitation_has_a_key_with_only_its_permission(deps, monkeypatch):
    monkeypatch.setattr(purchase_invitation, "PILOT_FORM_SLUG", "demo")
    path = url_of("issue_purchase_invitation", slug="demo")
    args = {"account_id": 3, "order_id": 812}
    clock = FakeClock()
    api = make_api(deps, clock)
    read = new_key(deps, clock)
    manage = new_key(deps, clock, role="total")
    assert api.post(path, headers=bearer(read.key), json=args).status_code == 403
    created = api.post(
        "/admin/api/v1/api-keys",
        headers=bearer(manage.key),
        json={"name": "alltius-rss-convite", "role": "convite_compra", "confirm": True},
    )
    assert created.status_code == 201
    invitation_headers = bearer(created.json()["key"])
    response = api.post(path, headers=invitation_headers, json=args)
    assert response.status_code == 200
    assert "/p/demo?invite=" in response.json()["url"]
    assert response.headers["cache-control"] == "no-store"
    contrato = api.get("/admin/api/v1/openapi.json", headers=bearer(manage.key)).json()
    for recurso in ("/jobs", "/forms", "/me", "/audit-log"):
        recusada = api.get(f"/admin/api/v1{recurso}", headers=invitation_headers)
        assert recusada.status_code == 403 and recusada.json()["code"] == "forbidden_role"
        assert "403" in contrato["paths"][recurso]["get"]["responses"]
    assert (
        api.post("/admin/api/v1/api-keys", headers=invitation_headers, json={}).status_code == 403
    )
    other_account = {**args, "account_id": 2}
    assert api.post(path, headers=invitation_headers, json=other_account).status_code == 403
    assert api.post(path, headers=bearer(manage.key), json=other_account).status_code == 200
    with deps.sessions() as session:
        assert session.scalar(sa.select(sa.func.count()).select_from(Submission)) == 0


def test_state_changes_publish_after_commit_without_replay(deps, monkeypatch):
    from app import jobs, pipeline

    monkeypatch.setattr(purchase_invitation, "PILOT_FORM_SLUG", "demo")
    monkeypatch.setattr(purchase_invitation, "utcnow", lambda: NOW)

    async def trigger(job_id, attempt):
        return "run-fake"

    order = purchase_invitation.OrderReference(3, 812)
    invite = purchase_invitation.issue(deps.signer, "demo", order, NOW + timedelta(days=1))
    client = TestClient(create_app(trigger=trigger))
    dsn = (
        deps.sessions.kw["bind"]
        .url.set(drivername="postgresql")
        .render_as_string(hide_password=False)
    )
    with psycopg.connect(dsn, autocommit=True) as listener:
        listener.execute("LISTEN leadkit_ficha_rss")
        response = client.post(
            "/p/demo", data={**VALID_FORM, "_idem": invite}, follow_redirects=False
        )
        assert response.status_code == 303
        assert [x.payload for x in listener.notifies(timeout=1, stop_after=1)] == ["3:812"]
        replay = client.post(
            "/p/demo", data={**VALID_FORM, "_idem": invite}, follow_redirects=False
        )
        assert replay.headers["location"] == response.headers["location"]
        assert list(listener.notifies(timeout=0.1)) == []
        with deps.sessions.begin() as session:
            job_id = session.scalar(sa.select(Job.id))
            assert jobs.claim(session, job_id, 1, "test") == jobs.ClaimResult.PROCEED
        plan_id, _ = pipeline.generate_plan(deps, job_id, 1)
        artifact_id, _ = pipeline.render_pdf(deps, job_id, 1, plan_id)
        assert pipeline.finalize(deps, job_id, 1, artifact_id) == []
        assert [x.payload for x in listener.notifies(timeout=1, stop_after=1)] == ["3:812"]
        pipeline.finalize(deps, job_id, 1, artifact_id)
        assert list(listener.notifies(timeout=0.1)) == []
        with deps.sessions.begin() as session:
            assert jobs.reprocess(session, job_id, actor="teste", reason="Nova tentativa") == 2
            assert list(listener.notifies(timeout=0.1)) == []
        assert [x.payload for x in listener.notifies(timeout=1, stop_after=1)] == ["3:812"]
        with deps.sessions() as session:
            assert jobs.fail(session, job_id, 2, "synthetic", "Falha sintética")
            session.rollback()
        assert list(listener.notifies(timeout=0.1)) == []
