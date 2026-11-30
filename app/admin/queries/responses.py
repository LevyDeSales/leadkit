"""Seleção compartilhada de respostas por submissão, sem efeitos de processamento."""

import base64
import binascii
import hashlib
import json
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

import sqlalchemy as sa
from pydantic import AwareDatetime, BaseModel, Field, model_validator

from app.admin.api.errors import ApiError
from app.admin.capture_reading import answer_rows
from app.errors import TerminalError
from app.forms.definition import compile_definition
from app.models import CaptureReceipt, Form, FormVersion, Job, Submission
from app.submission_identity import identity_from_answers


class ResponseSelection(BaseModel):
    """Contrato único de filtros para painel, API, MCP e futuras exportações."""

    form: str | None = Field(default=None, max_length=64)
    form_version: int | None = Field(default=None, ge=1)
    received_from: AwareDatetime | None = None
    received_until: AwareDatetime | None = None
    generation: Literal["pdf", "none", "unknown"] | None = None
    status: Literal["captured", "queued", "running", "completed", "failed", "unknown"] | None = None
    q: str | None = Field(default=None, min_length=1, max_length=200)
    order: Literal["newest", "oldest", "name_asc", "name_desc"] = "newest"

    @model_validator(mode="after")
    def valid_interval(self):
        if self.received_from and self.received_until and self.received_from >= self.received_until:
            raise ValueError("O início deve anteceder o fim do período.")
        return self


def _invalid():
    return ApiError(
        "validation_failed",
        "Filtros ou página inválidos. Reabra a consulta com os filtros desejados.",
    )


def _statement(selection, with_lead):
    definition = FormVersion.definition
    generation = sa.case(
        (FormVersion.id.is_(None), "unknown"),
        else_=sa.func.coalesce(definition["generation"].astext, "pdf"),
    )
    status = sa.case(
        (Job.id.is_not(None), Job.status),
        (CaptureReceipt.id.is_not(None), "captured"),
        else_="unknown",
    )
    name = sa.func.coalesce(
        sa.func.lower(
            sa.func.jsonb_extract_path_text(
                Submission.answers, definition["identity"]["name"].astext
            )
        ),
        "",
    ).collate("C")
    columns = [
        Submission.id.label("submission_id"),
        Submission.form_slug,
        Submission.form_version,
        Submission.form_version_number,
        Submission.created_at,
        generation.label("generation"),
        status.label("status"),
        Job.public_id.label("job_public_id"),
        Job.attempt,
        FormVersion.id.is_not(None).label("historical_version_available"),
    ]
    if with_lead:
        columns.extend([Submission.answers, definition, name.label("sort_name")])
    statement = (
        sa.select(*columns)
        .select_from(Submission)
        .outerjoin(Job, Job.submission_id == Submission.id)
        .outerjoin(CaptureReceipt, CaptureReceipt.submission_id == Submission.id)
        .outerjoin(Form, Form.slug == Submission.form_slug)
        .outerjoin(
            FormVersion,
            sa.and_(
                FormVersion.form_id == Form.id, FormVersion.number == Submission.form_version_number
            ),
        )
    )
    if selection.form:
        statement = statement.where(Submission.form_slug == selection.form)
    if selection.form_version is not None:
        statement = statement.where(Submission.form_version_number == selection.form_version)
    if selection.received_from:
        statement = statement.where(Submission.created_at >= selection.received_from)
    if selection.received_until:
        statement = statement.where(Submission.created_at < selection.received_until)
    if selection.generation:
        statement = statement.where(generation == selection.generation)
    if selection.status:
        statement = statement.where(status == selection.status)
    if selection.q:
        email = sa.func.jsonb_extract_path_text(
            Submission.answers, definition["identity"]["email"].astext
        )
        statement = statement.where(
            sa.or_(
                name.contains(selection.q.lower(), autoescape=True),
                sa.func.lower(email).contains(selection.q.lower(), autoescape=True),
                sa.cast(Submission.id, sa.Text) == selection.q,
                Job.public_id == selection.q,
            )
        )
    return statement, name


def _project(row, specs, *, detail=False):
    item = dict(row._mapping)
    item.pop("sort_name", None)
    answers = item.pop("answers", None)
    definition = item.pop("definition", None)
    item["lead_data"] = None
    if answers is not None:
        key = (item["form_slug"], item["form_version_number"])
        if key not in specs:
            specs[key] = (
                compile_definition(definition, version_number=key[1]) if definition else None
            )
        spec = specs[key]
        identity = None
        if spec:
            try:
                identity = identity_from_answers(
                    Submission(
                        form_slug=item["form_slug"],
                        form_version_number=item["form_version_number"],
                        answers=answers,
                    ),
                    spec,
                )
            except TerminalError:
                pass
        item["lead_data"] = {
            "identity": asdict(identity) if identity else None,
            "identity_unavailable": identity is None,
        }
        if detail:
            item["lead_data"].update(answers=answers, answer_rows=answer_rows(spec, answers))
    return item


def listing(session, selection: ResponseSelection, *, with_lead=False, limit=50, cursor=None):
    """Keyset ligado à seleção; metadados não carregam respostas nem definição completa."""
    if not 1 <= limit <= 200:
        raise _invalid()
    if not with_lead and (selection.q or selection.order.startswith("name_")):
        raise ApiError(
            "forbidden_role",
            "Busca e ordem por identidade exigem dados da participante autorizados e opt-in.",
        )
    statement, name = _statement(selection, with_lead)
    fingerprint = hashlib.sha256(
        json.dumps([selection.model_dump(mode="json"), with_lead], sort_keys=True).encode()
    ).hexdigest()
    anchor = datetime.now(UTC)
    after = None
    if cursor:
        try:
            saved = json.loads(base64.b64decode(cursor.encode(), altchars=b"-_", validate=True))
            if not isinstance(saved, dict):
                raise TypeError
            if saved["selection"] != fingerprint:
                raise ValueError
            anchor = datetime.fromisoformat(saved["anchor"])
            after = saved["after"]
            if not isinstance(after, list) or not all(isinstance(value, str) for value in after):
                raise ValueError
            UUID(after[-1])
            if anchor.tzinfo is None:
                raise ValueError
        except (ValueError, TypeError, KeyError, IndexError, binascii.Error, UnicodeError):
            raise _invalid() from None
    statement = statement.where(Submission.created_at <= anchor)
    total = session.scalar(sa.select(sa.func.count()).select_from(statement.subquery()))
    by_name = selection.order.startswith("name_")
    ascending = selection.order in ("oldest", "name_asc")
    key = (
        sa.tuple_(name, Submission.created_at, Submission.id)
        if by_name
        else sa.tuple_(Submission.created_at, Submission.id)
    )
    if after:
        try:
            values = (
                datetime.fromisoformat(after[-2]),
                UUID(after[-1]),
            )
            if values[-2].tzinfo is None or len(after) != 2:
                raise ValueError
        except (ValueError, TypeError, IndexError):
            raise _invalid() from None
        if by_name:
            # O cursor conserva só a referência, nunca o nome nem um tamanho ligado à PII.
            reference, reference_name = _statement(ResponseSelection(), True)
            previous = session.execute(
                reference.with_only_columns(reference_name).where(
                    Submission.id == values[-1], Submission.created_at == values[-2]
                )
            ).one_or_none()
            if previous is None:
                raise _invalid()
            values = (previous[0], *values)
        statement = statement.where(key > values if ascending else key < values)
    columns = ([name] if by_name else []) + [Submission.created_at, Submission.id]
    rows = session.execute(
        statement.order_by(*[c.asc() if ascending else c.desc() for c in columns]).limit(limit + 1)
    ).all()
    next_cursor = None
    if len(rows) > limit:
        last = rows[limit - 1]
        values = [
            last.created_at.isoformat(),
            str(last.submission_id),
        ]
        next_cursor = base64.urlsafe_b64encode(
            json.dumps(
                {"selection": fingerprint, "anchor": anchor.isoformat(), "after": values}
            ).encode()
        ).decode()
    specs = {}
    return {
        "items": [_project(row, specs) for row in rows[:limit]],
        "next_cursor": next_cursor,
        "total": total,
    }


def detail(session, submission_id: UUID, *, with_lead=False):
    """Respostas originais separadas de estado; nunca lê plano, segredo ou cadastro atual."""
    statement, _ = _statement(ResponseSelection(), with_lead)
    row = session.execute(statement.where(Submission.id == submission_id)).one_or_none()
    return _project(row, {}, detail=True) if row else None
