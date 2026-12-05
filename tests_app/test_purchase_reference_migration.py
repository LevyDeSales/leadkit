"""A fronteira0021 recusa runtime3 antes de tráfego, inclusive com chave revogada."""

import importlib.util
import subprocess
import uuid

import pytest
import sqlalchemy as sa
from alembic import command
from conftest import TEST_DATABASE_URL, reset_test_schema
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from test_deployment_contract import evidence
from test_migrations import alembic

from app import deployment_contract, destinations
from app.api.main import create_app
from app.models import ApiKey
from app.worker import ready_deps


def test_purchase_upgrade_invalidates_old_fleet_evidence_atomically(database_url):
    reset_test_schema(TEST_DATABASE_URL)
    command.upgrade(alembic(), "0020_draft_test_commands")
    engine = sa.create_engine(TEST_DATABASE_URL)
    try:
        with Session(engine) as session, session.begin():
            epoch = uuid.uuid4()
            deployment_contract.begin_rollout(session, epoch=epoch)
            deployment_contract.attest_rollout(session, epoch=epoch, evidence=evidence(contract=3))
        command.upgrade(alembic(), "head")
        with engine.connect() as connection:
            assert connection.execute(
                sa.text(
                    "SELECT minimum_contract, phase, epoch, evidence, attested_at "
                    "FROM deployment_contract"
                )
            ).one() == (4, "blocked", None, {}, None)
        command.upgrade(alembic(), "head")
        with Session(engine) as session, session.begin():
            deployment_contract.assert_runtime_contract(session)
            epoch = uuid.uuid4()
            deployment_contract.begin_rollout(session, epoch=epoch)
            with pytest.raises(deployment_contract.DeploymentContractError):
                deployment_contract.attest_rollout(
                    session, epoch=epoch, evidence=evidence(contract=3)
                )
            deployment_contract.attest_rollout(session, epoch=epoch, evidence=evidence(contract=4))
            for requirement in (1, 2, 3, 4):
                deployment_contract.assert_contract(session, required=requirement)
    finally:
        engine.dispose()


def test_failed_purchase_upgrade_preserves_previous_schema_and_return_policy(database_url):
    from app.migrations.compatibility import schema_signature
    from app.migrations.contracts import SIGNATURES

    reset_test_schema(TEST_DATABASE_URL)
    command.upgrade(alembic(), "0020_draft_test_commands")
    engine = sa.create_engine(TEST_DATABASE_URL)
    try:
        with Session(engine) as session, session.begin():
            epoch = uuid.uuid4()
            deployment_contract.begin_rollout(session, epoch=epoch)
            deployment_contract.attest_rollout(session, epoch=epoch, evidence=evidence(contract=3))
        with engine.connect() as connection:
            previous = connection.execute(sa.text("SELECT * FROM deployment_contract")).one()

        def fail_commit(conn, cursor, statement, parameters, context, many):
            if statement.startswith("UPDATE alembic_version"):
                raise RuntimeError("falha sintética antes do commit0021")

        sa.event.listen(sa.engine.Engine, "before_cursor_execute", fail_commit)
        try:
            with pytest.raises(RuntimeError, match="falha sintética"):
                command.upgrade(alembic(), "head")
        finally:
            sa.event.remove(sa.engine.Engine, "before_cursor_execute", fail_commit)
        with engine.connect() as connection:
            assert schema_signature(connection) == SIGNATURES["0020_draft_test_commands"]
            assert (
                connection.execute(sa.text("SELECT * FROM deployment_contract")).one() == previous
            )
        command.upgrade(alembic(), "head")
    finally:
        engine.dispose()


@pytest.mark.parametrize("revoked", [False, True])
@pytest.mark.parametrize("runtime", ["api", "worker"])
def test_original_runtime_three_refuses_purchase_key_before_startup(
    deps, monkeypatch, tmp_path, revoked, runtime
):
    # Usa o guard exato da base; não simula seu limite alterando uma constante do head.
    source = subprocess.check_output(
        ["git", "show", "9c733c61c53db136599f5c0792bced83e7b002e9:app/deployment_contract.py"]
    )
    path = tmp_path / "previous_deployment_contract.py"
    path.write_bytes(source)
    spec = importlib.util.spec_from_file_location("purchase_previous_contract", path)
    previous = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(previous)
    assert previous.BINARY_CONTRACT == 3
    with deps.sessions.begin() as session:
        assert (
            session.scalar(sa.text("SELECT version_num FROM alembic_version"))
            == "0021_purchase_reference"
        )
        session.add(
            ApiKey(
                name="Convite sintético",
                role="convite_compra",
                key_id="synkey01",
                secret_hash="0" * 64,
                created_by="synthetic",
                revoked_at=sa.func.now() if revoked else None,
            )
        )
    prepared = []
    monkeypatch.setattr(destinations, "prepare", lambda deps: prepared.append(True))
    monkeypatch.setattr(
        deployment_contract, "assert_runtime_contract", previous.assert_runtime_contract
    )
    with pytest.raises(previous.DeploymentContractError):
        if runtime == "api":
            with TestClient(create_app()):
                pytest.fail("a API antiga iniciou tráfego")
        else:
            ready_deps()
    assert prepared == []
