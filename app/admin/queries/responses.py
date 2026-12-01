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
from sqlalchemy.dialects.postgresql import aggregate_order_by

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


def _identity_key(value):
    """Caixa latina pt-BR explícita; coluna e busca usam a mesma expressão no banco."""
    return sa.func.lower(
        sa.func.translate(
            value,
            "ABCDEFGHIJKLMNOPQRSTUVWXYZÁÀÂÃÄÉÈÊËÍÌÎÏÓÒÔÕÖÚÙÛÜÇ",
            "abcdefghijklmnopqrstuvwxyzáàâãäéèêëíìîïóòôõöúùûüç",
        )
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
        _identity_key(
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
        escaped = selection.q.replace("/", "//").replace("%", "/%").replace("_", "/_")
        pattern = _identity_key("%" + escaped + "%")
        statement = statement.where(
            sa.or_(
                name.like(pattern, escape="/"),
                _identity_key(email).like(pattern, escape="/"),
                sa.cast(Submission.id, sa.Text) == selection.q,
                Job.public_id == selection.q,
            )
        )
    return statement, name


def _project(row, specs, *, detail=False):
    item = dict(row)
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
            rows_by_name = {row["name"]: row for row in item["lead_data"]["answer_rows"]}
            groups = []
            for step in spec.screen.steps if spec and spec.screen else ():
                group_rows = []
                for question in step.questions:
                    if question.name not in rows_by_name:
                        continue
                    presented = dict(rows_by_name.pop(question.name))
                    raw = answers.get(question.name)
                    if isinstance(raw, list):
                        labels = {option.value: option.label for option in question.options}
                        presented["parts"] = [
                            str(labels.get(value, value))
                            if isinstance(value, str)
                            else json.dumps(value, ensure_ascii=False)
                            for value in raw
                        ]
                    group_rows.append(presented)
                groups.append({"title": step.title, "rows": group_rows})
            if rows_by_name:
                groups.append(
                    {"title": "Outras respostas preservadas", "rows": list(rows_by_name.values())}
                )
            item["lead_data"]["answer_groups"] = groups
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
    expected_membership = None
    if cursor:
        try:
            saved = json.loads(base64.b64decode(cursor.encode(), altchars=b"-_", validate=True))
            if not isinstance(saved, dict):
                raise TypeError
            if saved["selection"] != fingerprint:
                raise ValueError
            anchor = datetime.fromisoformat(saved["anchor"])
            after = saved["after"]
            expected_membership = saved["membership"]
            if not isinstance(expected_membership, str) or len(expected_membership) != 64:
                raise ValueError
            if not isinstance(after, list) or not all(isinstance(value, str) for value in after):
                raise ValueError
            UUID(after[-1])
            if anchor.tzinfo is None:
                raise ValueError
        except (ValueError, TypeError, KeyError, IndexError, binascii.Error, UnicodeError):
            raise _invalid() from None
    selection_columns = [
        column
        for column in statement.selected_columns
        if column.key not in ("answers", "definition")
    ]
    selected = (
        statement.with_only_columns(*selection_columns)
        .where(Submission.created_at <= anchor)
        .cte("response_selection")
    )
    # A assinatura descreve pertença, não conteúdo pessoal. O mesmo comando SQL observa
    # contagem, assinatura, âncora e itens sob um único snapshot, inclusive em READ COMMITTED.
    ids = sa.func.string_agg(
        sa.cast(selected.c.submission_id, sa.Text),
        aggregate_order_by(sa.literal(","), selected.c.submission_id),
    )
    membership = sa.func.encode(
        sa.func.sha256(sa.func.convert_to(sa.func.coalesce(ids, ""), "UTF8")), "hex"
    )
    summary = (
        sa.select(sa.func.count().label("_total"), membership.label("_membership"))
        .select_from(selected)
        .cte("response_summary")
    )
    by_name = selection.order.startswith("name_")
    ascending = selection.order in ("oldest", "name_asc")
    statement = sa.select(selected)
    name = selected.c.sort_name if by_name else None
    key = (
        sa.tuple_(name, selected.c.created_at, selected.c.submission_id)
        if by_name
        else sa.tuple_(selected.c.created_at, selected.c.submission_id)
    )
    reference_found = sa.true()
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
        reference = sa.and_(
            selected.c.submission_id == values[-1], selected.c.created_at == values[-2]
        )
        reference_found = sa.select(selected.c.submission_id).where(reference).exists()
        if by_name:
            previous_name = sa.select(selected.c.sort_name).where(reference).scalar_subquery()
            values = (previous_name, *values)
        after_key = sa.tuple_(*values)
        statement = statement.where(key > after_key if ascending else key < after_key)
    order_names = (["sort_name"] if by_name else []) + ["created_at", "submission_id"]
    page = (
        statement.order_by(
            *[
                selected.c[field].asc() if ascending else selected.c[field].desc()
                for field in order_names
            ]
        )
        .limit(limit + 1)
        .subquery("response_page")
    )
    output_columns = [*page.c]
    source = summary.outerjoin(page, sa.true())
    if with_lead:
        # Somente os envios da página carregam respostas e definição completa.
        source = (
            source.outerjoin(Submission, Submission.id == page.c.submission_id)
            .outerjoin(Form, Form.slug == page.c.form_slug)
            .outerjoin(
                FormVersion,
                sa.and_(
                    FormVersion.form_id == Form.id, FormVersion.number == page.c.form_version_number
                ),
            )
        )
        output_columns.extend([Submission.answers, FormVersion.definition])
    result = session.execute(
        sa.select(
            summary.c._total,
            summary.c._membership,
            reference_found.label("_reference_found"),
            *output_columns,
        )
        .select_from(source)
        .order_by(
            *[page.c[field].asc() if ascending else page.c[field].desc() for field in order_names]
        )
    ).all()
    total, current_membership = result[0]._total, result[0]._membership
    if expected_membership is not None and expected_membership != current_membership:
        raise ApiError(
            "validation_failed",
            "A seleção mudou durante a paginação. Reabra a consulta para ler todos os envios.",
        )
    if not result[0]._reference_found:
        raise _invalid()
    rows = [
        {column.key: row._mapping[column.key] for column in output_columns}
        for row in result
        if row.submission_id is not None
    ]
    next_cursor = None
    if len(rows) > limit:
        last = rows[limit - 1]
        values = [
            last["created_at"].isoformat(),
            str(last["submission_id"]),
        ]
        next_cursor = base64.urlsafe_b64encode(
            json.dumps(
                {
                    "selection": fingerprint,
                    "anchor": anchor.isoformat(),
                    "after": values,
                    "membership": current_membership,
                }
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
    return _project(row._mapping, {}, detail=True) if row else None


def export_rows(session, selection: ResponseSelection, *, submission_id=None, maximum=10000):
    """Uma instrução e snapshot para o conjunto inteiro, limitado antes da projeção."""
    statement, name = _statement(selection, True)
    if submission_id is not None:
        statement = statement.where(Submission.id == submission_id)
    ascending = selection.order in ("oldest", "name_asc")
    columns = ([name] if selection.order.startswith("name_") else []) + [
        Submission.created_at,
        Submission.id,
    ]
    statement = statement.order_by(*[c.asc() if ascending else c.desc() for c in columns])
    bounded = statement.limit(maximum + 1).cte("bounded_export")
    size = sa.func.octet_length(sa.cast(bounded.c.answers, sa.Text)) + sa.func.coalesce(
        sa.func.octet_length(sa.cast(bounded.c.definition, sa.Text)), 0
    )
    summary = (
        sa.select(
            sa.func.count().label("total"), sa.func.coalesce(sa.func.sum(size), 0).label("bytes")
        )
        .select_from(bounded)
        .cte("export_budget")
    )
    ascending = selection.order in ("oldest", "name_asc")
    ordered = ([bounded.c.sort_name] if selection.order.startswith("name_") else []) + [
        bounded.c.created_at,
        bounded.c.submission_id,
    ]
    result = (
        session.execute(
            sa.select(summary.c.total, summary.c.bytes, *bounded.c)
            .select_from(
                summary.outerjoin(
                    bounded,
                    sa.and_(summary.c.total <= maximum, summary.c.bytes <= 32 * 1024 * 1024),
                )
            )
            .order_by(*[column.asc() if ascending else column.desc() for column in ordered])
        )
        .mappings()
        .all()
    )
    if result[0]["total"] > maximum:
        raise ApiError(
            "validation_failed",
            f"A seleção excede {maximum} envios. Reduza o período ou divida os filtros.",
        )
    if result[0]["bytes"] > 32 * 1024 * 1024:
        raise ApiError(
            "validation_failed",
            "O volume de respostas e definições excede 32 MiB. Divida por período ou formulário.",
        )
    rows = [
        {column.key: row[column.key] for column in bounded.c}
        for row in result
        if row["submission_id"] is not None
    ]
    if submission_id is not None and not rows:
        raise ApiError("not_found", "Submissão não encontrada.")
    return rows
