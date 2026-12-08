"""Liberação histórica, idempotência e retenção pelas costuras públicas do domínio."""

import json
from uuid import uuid4

import psycopg
import pytest
import sqlalchemy as sa
from conftest import legacy_definition, record_webhook
from test_deployment_contract import evidence
from test_intake import submit

from app import deployment_contract, jobs, pipeline, purchase_invitation
from app.forms.stored import import_definition
from app.models import Artifact, Delivery, DeploymentContract, Job, PlanRelease, Submission
from app.plan_release import ReleasePdfCommand, ReleaseRefused, participant_access, release_pdf


@pytest.fixture
def manual_pdf(deps, request):
    table = DeploymentContract.__table__
    with deps.sessions.begin() as session:
        previous = dict(session.execute(sa.select(table).where(table.c.id == 1)).one()._mapping)
        session.get_one(DeploymentContract, 1).minimum_contract = 2
        epoch = uuid4()
        deployment_contract.begin_rollout(session, epoch=epoch)
        manifest = evidence()
        for service in manifest["services"].values():
            service["contract"] = service["previous_contract"] = 2
        deployment_contract.attest_rollout(session, epoch=epoch, evidence=manifest)
        document = {**legacy_definition("demo"), "slug": "manual", "release": {"mode": "manual"}}
    import_definition(deps, json.dumps(document), actor="operadora", contact_confirmed=True)
    if getattr(request, "param", None):
        from app import destinations

        record_webhook(deps)
        with deps.sessions.begin() as session:
            destinations.save(
                session,
                deps.cipher,
                form_slug="manual",
                purpose="participant",
                url="https://example.test/release",
                actor="operadora",
                expected_version=0,
                production=False,
                http_confirmed=False,
                events=request.param,
            )
    form = deps.forms.current("manual")
    job = submit(deps, form=form).job
    with deps.sessions.begin() as session:
        jobs.claim(session, job.id, 1, "synthetic-run")
    plan_id, _ = pipeline.generate_plan(deps, job.id, 1)
    artifact_id, _ = pipeline.render_pdf(deps, job.id, 1, plan_id)
    pipeline.finalize(deps, job.id, 1, artifact_id)
    yield job.id, artifact_id
    with deps.sessions.begin() as session:
        session.execute(sa.update(table).where(table.c.id == 1).values(**previous))


def command_for(artifact_id):
    return ReleasePdfCommand(
        expected_attempt=1,
        expected_artifact_id=artifact_id,
        expected_form_version_number=1,
        expected_release_version=0,
        idempotency_key=uuid4(),
        mode="alternative",
        reason_code="alternative_channel",
        confirm=True,
    )


def test_release_without_channel_is_a_fact_without_touching_retention(deps, manual_pdf):
    job_id, artifact_id = manual_pdf
    with deps.sessions.begin() as session:
        job = session.get_one(Job, job_id)
        before = (job.updated_at, job.expires_at)
        assert (
            participant_access(session, job, session.get_one(Artifact, artifact_id)).state == "held"
        )
        result = release_pdf(
            session, deps, job.public_id, actor="operadora", command=command_for(artifact_id)
        )
        assert result.notification_decision == "no_participant_channel"
        assert result.delivery_ids == ()
        assert (
            participant_access(session, job, session.get_one(Artifact, artifact_id)).state
            == "released"
        )
        session.refresh(job)
        assert (job.updated_at, job.expires_at) == before
        assert session.scalar(sa.select(sa.func.count()).select_from(PlanRelease)) == 1


def test_linked_pdf_release_notifies_collector_without_a_webhook(deps, manual_pdf, monkeypatch):
    job_id, artifact_id = manual_pdf
    monkeypatch.setattr(purchase_invitation, "PILOT_FORM_SLUG", "manual")
    dsn = (
        deps.sessions.kw["bind"]
        .url.set(drivername="postgresql")
        .render_as_string(hide_password=False)
    )
    with psycopg.connect(dsn, autocommit=True) as listener:
        listener.execute("LISTEN leadkit_ficha_rss")
        command = command_for(artifact_id)
        with deps.sessions.begin() as session:
            job = session.get_one(Job, job_id)
            public_id = job.public_id
            submission = session.get_one(Submission, job.submission_id)
            submission.purchase_account_id = 3
            submission.purchase_order_id = 814
            released = release_pdf(session, deps, public_id, actor="teste", command=command)
            assert released.notification_decision == "no_participant_channel"
            assert list(listener.notifies(timeout=0.1)) == []
        assert [x.payload for x in listener.notifies(timeout=1, stop_after=1)] == ["3:814"]
        with deps.sessions.begin() as session:
            replay = release_pdf(session, deps, public_id, actor="teste", command=command)
            assert replay.replay
        assert list(listener.notifies(timeout=0.1)) == []


def test_replay_of_released_attempt_precedes_current_state_and_storage(deps, manual_pdf):
    job_id, artifact_id = manual_pdf
    command = command_for(artifact_id)
    with deps.sessions.begin() as session:
        job = session.get_one(Job, job_id)
        public_id = job.public_id
        first = release_pdf(session, deps, public_id, actor="operadora", command=command)
    with deps.sessions.begin() as session:
        assert (
            jobs.reprocess(
                session,
                job_id,
                actor="operadora",
                reason="Nova tentativa sintética",
                expected_attempt=1,
            )
            == 2
        )
    with deps.sessions() as session:
        artifact = session.get_one(Artifact, artifact_id)
        deps.storage.delete(artifact.storage_key)
    with deps.sessions.begin() as session:
        deployment_contract.begin_rollout(session, epoch=uuid4())
        replay = release_pdf(session, deps, public_id, actor="operadora", command=command)
        assert replay.release_id == first.release_id
        assert replay.replay and not replay.current
        job = session.get_one(Job, job_id)
        assert participant_access(session, job, None).state == "held"
        with pytest.raises(ReleaseRefused):
            release_pdf(session, deps, public_id, actor="outra-operadora", command=command)


def test_missing_pdf_refuses_new_release_without_fact(deps, manual_pdf):
    from app.plan_release import ReleaseRefused

    job_id, artifact_id = manual_pdf
    with deps.sessions() as session:
        deps.storage.delete(session.get_one(Artifact, artifact_id).storage_key)
    with deps.sessions.begin() as session:
        job = session.get_one(Job, job_id)
        with pytest.raises(ReleaseRefused, match="pdf_unavailable"):
            release_pdf(
                session, deps, job.public_id, actor="operadora", command=command_for(artifact_id)
            )
        assert (
            participant_access(session, job, session.get_one(Artifact, artifact_id)).state == "held"
        )


def test_second_command_cannot_reauthorize_the_same_attempt(deps, manual_pdf):
    from app.plan_release import ReleaseRefused

    job_id, artifact_id = manual_pdf
    with deps.sessions.begin() as session:
        job = session.get_one(Job, job_id)
        release_pdf(
            session, deps, job.public_id, actor="operadora", command=command_for(artifact_id)
        )
        with pytest.raises(ReleaseRefused, match="state_conflict"):
            release_pdf(
                session, deps, job.public_id, actor="operadora", command=command_for(artifact_id)
            )


def test_held_plan_is_absent_from_json_html_and_direct_download(deps, manual_pdf):
    from fastapi.testclient import TestClient

    from app.api.main import create_app

    client = TestClient(create_app())
    job_id, _ = manual_pdf
    with deps.sessions() as session:
        job = session.get_one(Job, job_id)
        token = deps.signer.issue(job.public_id, job.token_version)
    status = client.get(f"/v1/jobs/{job.public_id}", params={"t": token})
    assert status.status_code == 200
    assert status.json()["release"]["state"] == "held"
    assert status.json().get("pdf_url") is None
    assert client.get(f"/v1/jobs/{job.public_id}/pdf", params={"t": token}).status_code == 403
    page = client.get(f"/d/{job.public_id}", params={"t": token}, follow_redirects=True)
    assert "Seu plano aguarda liberação" in page.text
    assert "Organizar atividades do projeto" not in page.text
    assert f"/d/{job.public_id}/pdf" not in page.text


@pytest.mark.parametrize("manual_pdf", [["plano.concluido", "plano.liberado"]], indirect=True)
def test_release_outbox_uses_distinct_fact_and_unblocks_completion(deps, manual_pdf):
    from app.models import Delivery
    from app.plan_release import delivery_eligible

    job_id, artifact_id = manual_pdf
    with deps.sessions() as session:
        completed = session.scalars(sa.select(Delivery).where(Delivery.job_id == job_id)).one()
        assert completed.event == "plano.concluido"
        assert not delivery_eligible(session, completed)
        completed_id = completed.id
    assert pipeline.deliver(deps, completed_id) == "blocked"
    assert deps.webhook.calls == []
    command = command_for(artifact_id)
    with deps.sessions.begin() as session:
        job = session.get_one(Job, job_id)
        first = release_pdf(session, deps, job.public_id, actor="operadora", command=command)
        assert first.notification_decision == "outbox"
        assert len(first.delivery_ids) == 2
    pipeline.deliver(deps, first.delivery_ids[0])
    pipeline.deliver(deps, completed_id)
    assert [call[0] for call in deps.webhook.calls] == ["plano.liberado", "plano.concluido"]
    payload = deps.webhook.calls[0][2]
    assert payload["release"]["id"] == str(first.release_id)
    assert payload["occurred_at"] == first.occurred_at.isoformat()
    assert "actor" not in payload["release"]


def test_admin_release_requires_total_confirmation_and_replays_without_dispatch(
    deps, manual_pdf, api_client
):
    job_id, artifact_id = manual_pdf
    with deps.sessions() as session:
        public_id = session.get_one(Job, job_id).public_id
    path = f"/admin/api/v1/jobs/{public_id}/release"
    body = command_for(artifact_id).model_dump(mode="json")
    assert api_client("leitura").post(path, content="invalid json").status_code == 403
    client = api_client("total")
    observed = client.get(f"/admin/api/v1/jobs/{public_id}").json()
    assert observed["release"]["form_version_number"] == 1
    body["expected_form_version_number"] = observed["release"]["form_version_number"]
    assert client.post(path, json={**body, "confirm": False}).status_code == 422
    first = client.post(path, json=body)
    assert first.status_code == 200, first.text
    assert first.json()["notification_decision"] == "no_participant_channel"
    assert not first.json()["launched"]
    replay = client.post(path, json=body)
    assert replay.status_code == 200, replay.text
    assert replay.json()["release_id"] == first.json()["release_id"]
    assert replay.json()["occurred_at"] == first.json()["occurred_at"]
    assert first.json()["occurred_at"].endswith("Z")
    assert replay.json()["replay"] and not replay.json()["launched"]
    safe = api_client("leitura").get(f"/admin/api/v1/jobs/{public_id}")
    assert safe.status_code == 200
    assert safe.json()["release"]["state"] == "released"
    assert safe.json()["release"]["released_at"] == first.json()["occurred_at"]
    assert safe.json()["lead_data"] is None


@pytest.mark.parametrize("manual_pdf", [["plano.liberado"]], indirect=True)
def test_admin_release_refuses_an_incompatible_attempt_without_writing(
    deps, manual_pdf, api_client
):
    job_id, artifact_id = manual_pdf
    with deps.sessions() as session:
        public_id = session.get_one(Job, job_id).public_id

    body = command_for(artifact_id).model_dump(mode="json")
    body["expected_attempt"] += 1
    response = api_client("total").post(f"/admin/api/v1/jobs/{public_id}/release", json=body)

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "state_conflict"
    assert response.json()["errors"] == [
        {"field": "reason_code", "message": "state_conflict", "line": None}
    ]
    with deps.sessions() as session:
        assert session.scalar(sa.select(PlanRelease.id).where(PlanRelease.job_id == job_id)) is None
        assert session.scalar(sa.select(Delivery.id).where(Delivery.job_id == job_id)) is None
    assert deps.webhook.calls == []


def test_release_operation_is_available_to_mcp_without_lead_data_opt_in():
    from app.admin.api.openapi import build
    from app.admin_mcp import catalog

    loaded = catalog.load(build())
    selected = {
        tool.name: tool
        for tool in catalog.select(loaded.tools.values(), role="total", lead_data=False)
    }
    assert "release_job_pdf" in selected
    assert selected["release_job_pdf"].annotations["openWorldHint"]
    assert "release_job_pdf" not in {
        tool.name for tool in catalog.select(loaded.tools.values(), role="leitura", lead_data=False)
    }


@pytest.mark.parametrize("manual_pdf", [["plano.liberado"]], indirect=True)
def test_release_only_subscription_never_creates_completion_intent(deps, manual_pdf):
    from app.models import Delivery

    job_id, artifact_id = manual_pdf
    with deps.sessions.begin() as session:
        assert list(session.scalars(sa.select(Delivery).where(Delivery.job_id == job_id))) == []
        job = session.get_one(Job, job_id)
        released = release_pdf(
            session, deps, job.public_id, actor="operadora", command=command_for(artifact_id)
        )
        assert released.notification_decision == "outbox"
        assert len(released.delivery_ids) == 1


def test_two_concurrent_release_commands_persist_one_fact(deps, manual_pdf):
    import threading

    job_id, artifact_id = manual_pdf
    with deps.sessions() as session:
        public_id = session.get_one(Job, job_id).public_id
    results = []
    gate = threading.Barrier(2)
    command = command_for(artifact_id)

    def authorize():
        gate.wait(timeout=5)
        with deps.sessions.begin() as session:
            results.append(
                release_pdf(session, deps, public_id, actor="operadora", command=command)
            )

    threads = [threading.Thread(target=authorize) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
        assert not thread.is_alive()
    assert len(results) == 2
    assert results[0].release_id == results[1].release_id
    assert sorted(result.replay for result in results) == [False, True]


def test_retention_removes_release_relations_without_prolonging_request(deps, manual_pdf):
    from datetime import timedelta

    from app.models import utcnow
    from app.retention import purge_expired

    job_id, artifact_id = manual_pdf
    with deps.sessions.begin() as session:
        job = session.get_one(Job, job_id)
        release_pdf(
            session, deps, job.public_id, actor="operadora", command=command_for(artifact_id)
        )
    report = purge_expired(deps, now=utcnow() + timedelta(days=100))
    assert report.requests_deleted == 1
    with deps.sessions() as session:
        assert session.get(Job, job_id) is None
        assert session.scalar(sa.select(sa.func.count()).select_from(PlanRelease)) == 0


def test_html_release_uses_observed_fields_and_the_shared_service(deps, manual_pdf, api_client):
    import re

    from test_admin import csrf_token, login

    job_id, _ = manual_pdf
    with deps.sessions() as session:
        public_id = session.get_one(Job, job_id).public_id
    client = api_client("total")
    assert login(client).status_code == 303
    page = client.get(f"/admin/jobs/{public_id}")
    assert page.status_code == 200
    assert "Confirmo a liberação desta tentativa" in page.text
    fields = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', page.text))
    body = {
        key: fields[key]
        for key in [
            "expected_attempt",
            "expected_artifact_id",
            "expected_form_version_number",
            "expected_release_version",
            "idempotency_key",
        ]
    }
    body.update(
        csrf_token=csrf_token(client),
        mode="alternative",
        reason_code="alternative_channel",
        confirm="on",
    )
    response = client.post(
        f"/admin/jobs/{public_id}/release", data=body, headers={"Origin": "http://testserver"}
    )
    assert response.status_code == 303, response.text
    with deps.sessions() as session:
        release = session.scalars(sa.select(PlanRelease).where(PlanRelease.job_id == job_id)).one()
        assert release.mode == "alternative" and release.actor == "operadora"


def test_mcp_release_calls_the_real_api_after_confirmation(deps, manual_pdf, api_client, tmp_path):
    from admin_mcp_live import Live
    from admin_mcp_world import Asker

    job_id, artifact_id = manual_pdf
    with deps.sessions() as session:
        public_id = session.get_one(Job, job_id).public_id
    live = Live(api_client("total"), tmp_path)
    try:
        command = command_for(artifact_id).model_dump(mode="json")
        command.pop("confirm")
        asker = Asker(True)
        released = live.ok("release_job_pdf", {"public_id": public_id, **command}, asker)
        assert released["notification_decision"] == "no_participant_channel"
        assert asker.messages
        assert "release_job_pdf" in asker.messages[0]
        replay = live.ok("release_job_pdf", {"public_id": public_id, **command}, Asker(True))
        assert replay["release_id"] == released["release_id"] and replay["replay"]
    finally:
        live.close()


@pytest.mark.parametrize("manual_pdf", [["plano.liberado"]], indirect=True)
def test_integrations_hub_accepts_release_event_without_exposing_capabilities(
    deps, manual_pdf, api_client
):
    from test_admin_destinations import admin_client

    response = api_client("leitura").get(
        "/admin/api/v1/integrations", params={"form_slug": "manual"}
    )
    assert response.status_code == 200, response.text
    receiver = next(
        item["receiver"] for item in response.json()["items"] if item["connector"] == "webhook"
    )
    assert receiver["events"] == ["plano.liberado"]
    page = admin_client(deps).get("/admin/integrations?form_slug=manual")
    assert page.status_code == 200
    assert "Liberação do plano" in page.text
    assert "?k=i1." not in page.text


@pytest.mark.parametrize("manual_pdf", [["plano.concluido", "plano.liberado"]], indirect=True)
def test_held_delivery_is_skipped_by_worker_and_failure_callback(deps, manual_pdf):
    from app import workflows
    from app.models import Delivery

    job_id, _ = manual_pdf
    with deps.sessions() as session:
        delivery_id = session.scalars(sa.select(Delivery.id).where(Delivery.job_id == job_id)).one()
    output = workflows.send.mock_run(input=workflows.DeliverInput.for_delivery(delivery_id))
    assert output.skipped_count == 1 and output.delivered_count == 0
    assert pipeline.mark_delivery_failed(deps, delivery_id, "synthetic_failure") == 0
    with deps.sessions() as session:
        assert session.get_one(Delivery, delivery_id).status == "pending"


@pytest.mark.parametrize("manual_pdf", [["plano.concluido", "plano.liberado"]], indirect=True)
def test_database_preserves_legacy_uniqueness_and_bidirectional_release_channel(deps, manual_pdf):
    from app.models import Delivery

    job_id, artifact_id = manual_pdf
    with deps.sessions.begin() as session:
        job = session.get_one(Job, job_id)
        release = release_pdf(
            session, deps, job.public_id, actor="operadora", command=command_for(artifact_id)
        )
        release_delivery = release.delivery_ids[0]
        completed = session.scalar(
            sa.select(Delivery.id).where(
                Delivery.job_id == job_id, Delivery.event == "plano.concluido"
            )
        )
        for delivery_id, invalid in [
            (release_delivery, {"release_id": None}),
            (release_delivery, {"event": "plano.concluido"}),
            (release_delivery, {"config_version": None}),
            (release_delivery, {"webhook_destination_id": None}),
            (completed, {"release_id": release.release_id}),
            (completed, {"event": "plano.liberado"}),
        ]:
            with pytest.raises(sa.exc.IntegrityError), session.begin_nested():
                session.execute(
                    sa.update(Delivery).where(Delivery.id == delivery_id).values(**invalid)
                )
        original = session.get_one(Delivery, completed)
        with pytest.raises(sa.exc.IntegrityError), session.begin_nested():
            session.add(
                Delivery(
                    job_id=job.id,
                    artifact_id=artifact_id,
                    destination="webhook",
                    event="plano.concluido",
                    audience="participant",
                    authorization_origin="explicit",
                    webhook_destination_id=original.webhook_destination_id,
                    config_version=original.config_version,
                    authorized_attempt=1,
                )
            )
            session.flush()


def test_direct_url_metadata_reports_the_actual_remaining_signature_ttl(
    deps, manual_pdf, monkeypatch
):
    from datetime import timedelta

    from app import destinations
    from app.models import Delivery, utcnow

    job_id, artifact_id = manual_pdf
    observed = []

    def sign(key, *, ttl_seconds, filename):
        observed.append(ttl_seconds)
        return "https://storage.example.test/synthetic"

    monkeypatch.setattr(deps.storage, "presigned_url", sign)
    with deps.sessions.begin() as session:
        target = destinations.save(
            session,
            deps.cipher,
            form_slug="manual",
            purpose="internal",
            url="https://example.test/internal",
            actor="operadora",
            expected_version=0,
            production=False,
            http_confirmed=False,
        )
        job = session.get_one(Job, job_id)
        job.expires_at = utcnow() + timedelta(seconds=40)
        delivery = Delivery(
            job_id=job_id,
            artifact_id=artifact_id,
            webhook_destination_id=target.destination.id,
            config_version=1,
            audience="internal",
            authorization_origin="explicit",
            authorized_attempt=1,
            destination="webhook",
            event="plano.concluido",
        )
        session.add(delivery)
        session.flush()
        payload = pipeline.build_payload(session, deps, delivery)
    assert len(observed) == 1
    assert payload["pdf"]["direct_url_expires_in"] == observed[0]
    assert 0 < observed[0] <= 40


@pytest.mark.parametrize("manual_pdf", [["plano.concluido"]], indirect=True)
def test_release_dispatches_original_completion_once_without_late_adoption(
    deps, manual_pdf, monkeypatch
):
    import asyncio

    from app.admin import launching
    from app.admin.actions import jobs as actions
    from app.models import Delivery

    job_id, artifact_id = manual_pdf
    with deps.sessions() as session:
        public_id = session.get_one(Job, job_id).public_id
        completed_id = session.scalars(
            sa.select(Delivery.id).where(Delivery.job_id == job_id)
        ).one()
    called = []

    async def launch(deps, delivery_id):
        called.append(delivery_id)
        return True

    monkeypatch.setattr(launching, "launch_delivery", launch)
    command = command_for(artifact_id)
    released = asyncio.run(
        actions.release_pdf(deps, None, public_id, actor="operadora", command=command)
    )
    assert released.commit.notification_decision == "event_not_selected"
    assert called == [completed_id] and released.launched
    assert [row["event"] for row in released.notifications] == ["plano.concluido"]
    replay = asyncio.run(
        actions.release_pdf(deps, None, public_id, actor="operadora", command=command)
    )
    assert replay.commit.replay and not replay.launched
    assert called == [completed_id]


@pytest.mark.parametrize("manual_pdf", [["plano.concluido"]], indirect=True)
@pytest.mark.parametrize("blocked", ["held", "obsolete", "expired"])
def test_reconciler_page_advances_past_ineligible_intents_without_changing_them(
    deps, manual_pdf, blocked
):
    from datetime import timedelta

    from test_integrations import completed_job

    from app.models import Delivery, utcnow

    held_job_id, artifact_id = manual_pdf
    eligible_job = completed_job(deps, key="eligible-after-blocked")
    with deps.sessions.begin() as session:
        held_job = session.get_one(Job, held_job_id)
        if blocked == "obsolete":
            release_pdf(
                session,
                deps,
                held_job.public_id,
                actor="operadora",
                command=command_for(artifact_id),
            )
            jobs.reprocess(
                session,
                held_job_id,
                actor="operadora",
                reason="Nova tentativa sintética",
                expected_attempt=1,
            )
        elif blocked == "expired":
            held_job.expires_at = utcnow() - timedelta(seconds=1)
        held = session.scalars(sa.select(Delivery).where(Delivery.job_id == held_job_id)).one()
        eligible = session.scalars(
            sa.select(Delivery).where(Delivery.job_id == eligible_job.id)
        ).one()
        held.created_at = utcnow() - timedelta(minutes=10)
        eligible.created_at = utcnow() - timedelta(minutes=5)
        held_id, expected_id = held.id, eligible.id
    with deps.sessions.begin() as session:
        rows = jobs.unlaunched_deliveries(session, older_than=timedelta(seconds=0), limit=1)
        assert [row.id for row in rows] == [expected_id]
        assert session.get_one(Delivery, held_id).status == "pending"
