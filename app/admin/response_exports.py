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
    readable_columns: int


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
    dictionary = [
        [
            "Coluna",
            "Pergunta",
            "Formulário",
            "Chave",
            "Versões",
            "Hash da definição",
            "Definição histórica",
        ]
    ]
    original_headers = []
    for index, ((form, name, signature), column) in enumerate(columns.items(), start=1):
        versions = ",".join(map(str, sorted(column["versions"])))
        reference = f"P{index:03}"
        title = f"{column['label']}\n[{reference} · {form} · v{versions}]"
        headers.append(title)
        original_headers.append(
            f"{reference} · {form} · {name} · v{versions} · {hashlib.sha256(signature.encode()).hexdigest()} [JSON original]"
        )
        dictionary.append(
            [
                reference,
                column["label"],
                form,
                name,
                versions,
                hashlib.sha256(signature.encode()).hexdigest(),
                _json(column["question"]),
            ]
        )
    readable_columns = len(headers)
    headers.extend(["Finalidade [código original]", "Situação [código original]"])
    headers.extend(original_headers)
    if len(headers) > MAX_COLUMNS:
        raise ApiError(
            "validation_failed", "A seleção excede 2000 colunas. Divida por formulário ou versão."
        )
    if len(headers) * (len(prepared) + 1) > MAX_CELLS:
        raise ApiError(
            "validation_failed",
            "A seleção excede 500000 células. Divida por período, formulário ou versão.",
        )
    purposes = {"none": "Somente respostas", "pdf": "Com PDF", "unknown": "Histórico indisponível"}
    states = {
        "captured": "Respostas salvas",
        "queued": "Aguardando geração",
        "running": "Em geração",
        "completed": "Geração concluída",
        "failed": "Falha na geração",
        "unknown": "Situação indisponível",
    }
    rows = []
    for values, cells in prepared:
        readable = list(values)
        readable[4] = purposes[values[4]]
        readable[5] = states[values[5]]
        pairs = [
            cells.get(key, ["[Não pertence à versão]", "[Não pertence à versão]"])
            for key in columns
        ]
        rows.append(
            readable + [pair[0] for pair in pairs] + values[4:6] + [pair[1] for pair in pairs]
        )
    total_bytes = sum(
        len(value.encode("utf-8")) for row in [headers, *rows, *dictionary] for value in row
    )
    if total_bytes > MAX_BYTES:
        raise ApiError(
            "validation_failed",
            "O conteúdo tabular excede 32 MiB. Divida por período, formulário ou versão.",
        )
    return ResponseTable(headers, rows, dictionary, readable_columns)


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
    for row_number, row in enumerate([table.headers, *table.rows]):
        writer.writerow(
            [
                value
                if (
                    row_number > 0
                    and column >= table.readable_columns + 2
                    and re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", value)
                )
                else _csv_text(value)
                for column, value in enumerate(row)
            ]
        )
    return stream.getvalue().encode("utf-8-sig")


def _wrapped_height(value, width):
    """Reserva margem para a fonte Calibri 11 e quebra também palavras sem espaços."""
    from xlsxwriter.utility import xl_pixel_width

    available = width * 7 - 16
    lines = 0
    for paragraph in value.split("\n"):
        used = 0
        lines += 1
        for word in re.findall(r"\S+\s*", paragraph):
            pixels = xl_pixel_width(word)
            if used and used + pixels > available:
                lines += 1
                used = 0
            while pixels > available:
                lines += 1
                pixels -= available
            used += pixels
    return max(32, lines * 16 + 8)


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
            "Todas as células são texto. Respostas prioriza leitura humana. Dados originais conserva códigos e JSON por pergunta; a referência do envio liga as linhas e P001, P002 etc. ligam as colunas ao Dicionário (referências deste arquivo).",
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
        (
            "Respostas",
            [
                table.headers[: table.readable_columns],
                *[row[: table.readable_columns] for row in table.rows],
            ],
        ),
        (
            "Dados originais",
            [
                [table.headers[0], *table.headers[table.readable_columns :]],
                *[[row[0], *row[table.readable_columns :]] for row in table.rows],
            ],
        ),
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
            sheet.freeze_panes(1, 1 if name in ("Respostas", "Dados originais") else 0)
            width = 42 if name in ("Respostas", "Dados originais") else 36
            sheet.set_column(0, len(rows[0]) - 1, width)
            if len(rows) > 1:
                sheet.autofilter(0, 0, len(rows) - 1, len(rows[0]) - 1)
            for r, row in enumerate(rows):
                # Dimensiona pela quebra efetiva estimada em pixels da fonte padrão, inclusive
                # palavras extensas e quebras explícitas; não presume um tamanho de pergunta.
                height = max(_wrapped_height(value, width) for value in row)
                if r == 0 and height > 409:
                    raise ApiError(
                        "validation_failed",
                        "Um cabeçalho excede a altura legível do Excel. Use CSV para conservar a pergunta integral.",
                    )
                sheet.set_row(r, min(height, 409))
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
