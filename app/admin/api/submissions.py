"""Consulta administrativa exata de submissões, também projetada para MCP."""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Query, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.admin.api.errors import ApiError
from app.admin.api.jobs import INCLUDE_LEAD_DATA, LEAD_DATA_403
from app.admin.api.operations import OperationRouter
from app.admin.api.schemas.jobs import CurrentPdf, JobStatus, ReleaseStatus
from app.admin.api.security import CurrentKey, ensure_role
from app.admin.queries import responses, submissions
from app.deps import get_deps

router = OperationRouter(
    tag="Submissões", description="Contexto exato de respostas salvas, com ou sem geração de PDF."
)


class SubmissionJobContext(BaseModel):
    id: UUID
    public_id: str
    attempt: int
    status: JobStatus
    current_pdf: CurrentPdf = Field(
        description="Sem consulta ao storage: artefato ausente é missing, purgado é removed e registrado é unknown; available não é presumido."
    )
    release: ReleaseStatus


class SubmissionTracking(BaseModel):
    tracking: dict[str, Any]


class SubmissionCommercialContext(BaseModel):
    submission_id: UUID
    form_slug: str
    form_version: str
    form_version_number: int
    created_at: AwareDatetime
    historical_version_available: bool
    generation: Literal["pdf", "none"] | None = Field(
        description="Finalidade da versão respondida; nulo se a versão histórica está indisponível."
    )
    job: SubmissionJobContext | None = Field(
        default=None, description="Pedido ligado exclusivamente a esta submissão; nulo se ausente."
    )
    lead_data: SubmissionTracking | None = None


class SubmissionResponse(BaseModel):
    submission_id: UUID
    form_slug: str
    form_version: str
    form_version_number: int
    created_at: AwareDatetime
    historical_version_available: bool
    generation: Literal["pdf", "none", "unknown"]
    status: Literal["captured", "queued", "running", "completed", "failed", "unknown"]
    job_public_id: str | None = None
    attempt: int | None = None
    lead_data: dict[str, Any] | None = None


class SubmissionResponsePage(BaseModel):
    items: list[SubmissionResponse]
    next_cursor: str | None = None
    total: int


class SubmissionQuery(responses.ResponseSelection):
    include_lead_data: bool = False
    limit: int = Field(default=50, ge=1, le=200)
    cursor: str | None = Field(default=None, max_length=2000)


class ExportQuery(responses.ResponseSelection):
    model_config = ConfigDict(extra="forbid")
    format: Literal["csv", "xlsx"] = "csv"
    include_lead_data: bool = False


class ResponseExport(Response):
    media_type = "text/csv"
    media_types = ("text/csv", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@router.operation(
    "GET",
    "/submissions/export",
    operation_id="export_submissions",
    role="total",
    lead_data=True,
    lead_data_required=True,
    heavy=True,
    summary="Baixar respostas filtradas em CSV ou Excel",
    description="Exporta a seleção inteira, até 10000 envios, 2000 colunas, 500000 células e 32 MiB. Exige include_lead_data=true. Uma instrução SQL conserva a ordem e o histórico sob o mesmo snapshot. Sem plano, links ou segredos. CSV UTF-8 com BOM e ponto e vírgula; Excel seguro com dicionário. Recusa antes do download se exceder limites.",
    returns="Arquivo privado completo de respostas históricas.",
    response_model=None,
    response_class=ResponseExport,
)
def export_submissions(key: CurrentKey, query: Annotated[ExportQuery, Query()]) -> Response:
    from app.admin.response_exports import download

    if not query.include_lead_data:
        raise ApiError(
            "forbidden_role", "Exportar exige dados da participante autorizados e opt-in."
        )
    with get_deps().sessions() as session:
        return download(
            session, responses.ResponseSelection(**query.model_dump()), format=query.format
        )


@router.operation(
    "GET",
    "/submissions/{submission_id}/export",
    operation_id="export_submission",
    role="total",
    lead_data=True,
    lead_data_required=True,
    heavy=True,
    summary="Baixar respostas de um envio em CSV ou Excel",
    description="Exporta somente a submissão indicada, com identidade e versão históricas. Exige include_lead_data=true. Mesmas colunas e limites da exportação filtrada; nunca exporta plano, links ou segredos.",
    returns="Arquivo privado completo das respostas de um envio.",
    response_model=None,
    response_class=ResponseExport,
)
def export_submission(
    submission_id: UUID,
    key: CurrentKey,
    format: Literal["csv", "xlsx"] = "csv",
    include_lead_data: bool = False,
) -> Response:
    from app.admin.response_exports import download

    if not include_lead_data:
        raise ApiError(
            "forbidden_role", "Exportar exige dados da participante autorizados e opt-in."
        )
    with get_deps().sessions() as session:
        return download(
            session, responses.ResponseSelection(), format=format, submission_id=submission_id
        )


@router.operation(
    "GET",
    "/submissions",
    operation_id="list_submissions",
    role="leitura",
    lead_data=True,
    summary="Consultar central de respostas",
    description="Uma linha por submissão, com ou sem PDF. Período inclusivo no início e exclusivo no fim, com fuso obrigatório. Busca por identidade histórica ou referência e ordem por nome exigem total e include_lead_data=true. Cursor ligado a filtros, ordem e composição da seleção; novas submissões posteriores ao início da paginação ficam para uma nova consulta. Commit tardio ou outra mudança na seleção invalida o cursor com 422 e exige reinício completo. Contagem e itens da página usam a mesma visibilidade transacional. Não gera nem entrega dados a serviços externos.",
    returns="Página de respostas, total filtrado e cursor; sem plano, tokens ou URLs de participante.",
    response_model=SubmissionResponsePage,
    errors={403: LEAD_DATA_403},
)
def list_submissions(
    key: CurrentKey,
    query: Annotated[SubmissionQuery, Query()],
) -> SubmissionResponsePage:
    if query.include_lead_data or query.q or query.order.startswith("name_"):
        ensure_role(key, "total", what="Ler dados da participante")
    with get_deps().sessions() as session:
        result = responses.listing(
            session,
            responses.ResponseSelection(**query.model_dump()),
            with_lead=query.include_lead_data,
            limit=query.limit,
            cursor=query.cursor,
        )
    return SubmissionResponsePage(**result)


@router.operation(
    "GET",
    "/submissions/{submission_id}",
    operation_id="get_submission",
    role="leitura",
    lead_data=True,
    summary="Ler respostas de uma submissão",
    description="Referência exata do envio. Identidade e respostas originais com rótulos da versão histórica somente com papel total e include_lead_data=true. Histórico ausente é explícito, sem recorrer ao cadastro atual. Não lê plano nem altera processamento.",
    returns="Metadados do envio e, quando autorizado, respostas históricas.",
    response_model=SubmissionResponse,
    errors={403: LEAD_DATA_403, 404: "Submissão não encontrada."},
)
def get_submission(
    submission_id: UUID, key: CurrentKey, include_lead_data: bool = False
) -> SubmissionResponse:
    if include_lead_data:
        ensure_role(key, "total", what="Ler dados da participante")
    with get_deps().sessions() as session:
        result = responses.detail(session, submission_id, with_lead=include_lead_data)
    if result is None:
        raise ApiError("not_found", "Submissão não encontrada.")
    return SubmissionResponse(**result)


@router.operation(
    "GET",
    "/submissions/{submission_id}/commercial-context",
    operation_id="get_submission_commercial_context",
    role="leitura",
    lead_data=True,
    summary="Consultar contexto exato de submissão",
    description=(
        "Consulta por UUID da submissão e formulário esperado, nunca por contato. "
        "O parâmetro form valida o contexto; não restringe a autoridade da chave administrativa. "
        "Tracking só é lido em lead_data com papel total e include_lead_data=true. "
        "Não gera, libera ou entrega PDF, nem chama provedores externos."
    ),
    returns="Metadados históricos, pedido atual ou ausência explícita, sem capacidade de download.",
    response_model=SubmissionCommercialContext,
    errors={
        403: LEAD_DATA_403,
        404: "Submissão inexistente ou formulário divergente.",
        409: "state_conflict: vínculos ou tentativa incompatíveis; nenhum pedido é escolhido.",
    },
)
def get_submission_commercial_context(
    submission_id: UUID,
    form: Annotated[str, Query(min_length=1, max_length=64)],
    key: CurrentKey,
    include_lead_data: INCLUDE_LEAD_DATA = False,
) -> SubmissionCommercialContext:
    if include_lead_data:
        ensure_role(key, "total", what="Ler dados da participante")
    deps = get_deps()
    with deps.sessions() as session:
        try:
            found = submissions.commercial_context(
                session, deps.forms, submission_id, form=form, with_lead=include_lead_data
            )
        except submissions.ContextConflict:
            raise ApiError(
                "state_conflict", "O contexto da submissão está inconsistente."
            ) from None
    if found is None:
        raise ApiError("not_found", "Submissão não encontrada neste formulário.")
    return SubmissionCommercialContext(**found)
