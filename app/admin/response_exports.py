"""Modelo tabular histórico compartilhado; somente respostas, sem dados de processamento."""

import csv
import hashlib
import io
import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC

from fastapi import Response

from app.admin.api.errors import ApiError
from app.admin.queries import responses
from app.forms.definition import compile_definition

MAX_ROWS = 10000
MAX_COLUMNS = 2000
MAX_CELLS = 500000
MAX_BYTES = 32 * 1024 * 1024
CSV_MIME = "text/csv"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
BASE_COLUMNS = [
    "Referência do envio",
    "Formulário",
    "Versão",
    "Recebido (UTC)",
    "Finalidade",
    "Situação",
    "Nome histórico",
    "E-mail histórico",
    "Telefone histórico",
]


@dataclass
class ResponseTable:
    headers: list[str]
    rows: list[list[str]]
    dictionary: list[list[str]]


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def build_table(session, selection, *, submission_id=None):
    """Compatibilidade exige igualdade integral da definição da pergunta, no mesmo formulário."""
    records = responses.export_rows(
        session, selection, submission_id=submission_id, maximum=MAX_ROWS
    )
    if not records:
        raise ApiError(
            "validation_failed",
            "Nenhuma resposta nesta seleção. Ajuste os filtros e tente novamente.",
        )
    columns = {}
    prepared = []
    specs = {}
    budget = 0
    for record in records:
        form, version = record["form_slug"], record["form_version_number"]
        definition = record["definition"]
        key = (form, version)
        if key not in specs:
            specs[key] = (
                compile_definition(definition, version_number=version) if definition else None
            )
        item = responses._project(record, specs, detail=True)
        identity = item["lead_data"]["identity"] or {}
        values = [
            str(record["submission_id"]),
            form,
            str(version),
            record["created_at"].astimezone(UTC).isoformat(),
            record["generation"],
            record["status"],
            *[identity.get(k) or "[Não informado]" for k in ("name", "email", "phone")],
        ]
        questions = {
            q["name"]: q
            for step in (definition or {}).get("steps", [])
            for q in step.get("questions", [])
        }
        cells = {}
        for answer in item["lead_data"]["answer_rows"]:
            name = answer["name"]
            question = questions.get(name)
            signature = _json(question) if question else f"histórico indisponível v{version}"
            column_key = (form, name, signature)
            if column_key not in columns:
                columns[column_key] = {
                    "label": answer["label"],
                    "versions": set(),
                    "question": question,
                }
            columns[column_key]["versions"].add(version)
            present = name in record["answers"]
            cells[column_key] = [
                answer["value_text"] if present else "[Não respondida]",
                _json(record["answers"][name]) if present else "[Ausente]",
            ]
        budget += sum(len(s.encode("utf-8")) for s in values) + sum(
            len(s.encode("utf-8")) for pair in cells.values() for s in pair
        )
        if budget > MAX_BYTES:
            raise ApiError(
                "validation_failed",
                "As respostas excedem 32 MiB. Divida a exportação por período ou formulário.",
            )
        prepared.append((values, cells))
    headers = list(BASE_COLUMNS)
    dictionary = [["Coluna", "Formulário", "Chave", "Versões", "Definição histórica"]]
    for (form, name, signature), column in columns.items():
        versions = ",".join(map(str, sorted(column["versions"])))
        title = f"{form} · {name} · {column['label']} · v{versions} · {hashlib.sha256(signature.encode()).hexdigest()[:10]}"
        headers.extend([title, title + " [JSON original]"])
        dictionary.append([title, form, name, versions, _json(column["question"])])
    if len(headers) > MAX_COLUMNS:
        raise ApiError(
            "validation_failed", "A seleção excede 2000 colunas. Divida por formulário ou versão."
        )
    if len(headers) * (len(prepared) + 1) > MAX_CELLS:
        raise ApiError(
            "validation_failed",
            "A seleção excede 500000 células. Divida por período, formulário ou versão.",
        )
    rows = [
        values
        + [
            value
            for key in columns
            for value in cells.get(key, ["[Não pertence à versão]", "[Não pertence à versão]"])
        ]
        for values, cells in prepared
    ]
    total_bytes = sum(
        len(value.encode("utf-8")) for row in [headers, *rows, *dictionary] for value in row
    )
    if total_bytes > MAX_BYTES:
        raise ApiError(
            "validation_failed",
            "O conteúdo tabular excede 32 MiB. Divida por período, formulário ou versão.",
        )
    return ResponseTable(headers, rows, dictionary)


def _csv_text(value):
    # Inclui controles e espaços Unicode antes do prefixo; zeros iniciais ficam textuais.
    probe = "".join(
        c for c in value if not c.isspace() and not unicodedata.category(c).startswith("C")
    )
    if probe.startswith(("=", "+", "-", "@")) or re.fullmatch(
        r"0\d+(?:[.,]\d+)?(?:[eE][+-]?\d+)?", probe
    ):
        return "'" + value
    return value


def render_csv(table):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, delimiter=";", quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    for row in [table.headers, *table.rows]:
        writer.writerow([_csv_text(value) for value in row])
    return stream.getvalue().encode("utf-8-sig")


def render_xlsx(table, selection):
    """Células sempre textuais; recusa antes que a biblioteca possa truncar conteúdo."""
    import xlsxwriter

    metadata = [
        ["Propriedade", "Valor"],
        ["Envios", str(len(table.rows))],
        ["Seleção", _json(selection.model_dump(mode="json"))],
        ["Datas", "Texto ISO 8601 com fuso UTC; intervalo inicial inclusivo e final exclusivo."],
        [
            "Valores",
            "Todas as células são texto. Cada pergunta inclui apresentação e JSON original para preservar tipos, listas e vazio.",
        ],
        [
            "Ausência",
            "[Ausente] no JSON: chave não respondida; [Não pertence à versão]: coluna de outra definição histórica. null e texto vazio permanecem JSON distintos.",
        ],
        [
            "Colunas",
            "Mesmo formulário, chave e definição integral idêntica: reutilizadas. Qualquer mudança cria outra coluna. Dicionário registra versões e definição.",
        ],
        [
            "CSV",
            "UTF-8+BOM, ponto e vírgula; apóstrofo antes de possíveis fórmulas e números com zeros iniciais. Banco e JSON original permanecem intactos.",
        ],
    ]
    sheets = [
        ("Respostas", [table.headers, *table.rows]),
        ("Dicionário", table.dictionary),
        ("Metadados", metadata),
    ]
    for _, rows in sheets:
        if len(rows) > 1048576 or any(len(row) > 16384 for row in rows):
            raise ApiError(
                "validation_failed",
                "O conjunto excede o limite de linhas ou colunas do Excel. Divida a seleção.",
            )
        if any(len(value.encode("utf-16-le")) // 2 > 32767 for row in rows for value in row):
            raise ApiError(
                "validation_failed",
                "Uma célula excede 32767 caracteres do Excel. Use CSV para conservar o conteúdo ou divida a seleção.",
            )
    output = io.BytesIO()
    with xlsxwriter.Workbook(
        output, {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False}
    ) as book:
        header = book.add_format(
            {
                "bold": True,
                "font_color": "#FFFFFF",
                "bg_color": "#234D45",
                "text_wrap": True,
                "valign": "top",
            }
        )
        text = book.add_format({"text_wrap": True, "valign": "top", "num_format": "@"})
        for name, rows in sheets:
            sheet = book.add_worksheet(name)
            sheet.freeze_panes(1, 0)
            sheet.set_row(0, 48)
            sheet.set_column(0, len(rows[0]) - 1, 32)
            if len(rows) > 1:
                sheet.autofilter(0, 0, len(rows) - 1, len(rows[0]) - 1)
            for r, row in enumerate(rows):
                for c, value in enumerate(row):
                    if sheet.write_string(r, c, value, header if r == 0 else text) != 0:
                        raise ApiError(
                            "validation_failed",
                            "O Excel não comporta uma célula. Use CSV ou divida a seleção.",
                        )
    return output.getvalue()


def download(session, selection, *, format="csv", submission_id=None):
    """Prepara o arquivo completo em memória antes de emitir sucesso; nenhum temporário sensível."""
    table = build_table(session, selection, submission_id=submission_id)
    if format not in ("csv", "xlsx"):
        raise ApiError("validation_failed", "Formato indisponível.")
    content = render_csv(table) if format == "csv" else render_xlsx(table, selection)
    if len(content) > MAX_BYTES:
        raise ApiError(
            "validation_failed",
            "O arquivo excede 32 MiB. Divida a seleção por período ou formulário.",
        )
    return Response(
        content,
        media_type=CSV_MIME if format == "csv" else XLSX_MIME,
        headers={
            "Content-Disposition": f'attachment; filename="respostas.{format}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
