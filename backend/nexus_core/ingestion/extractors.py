from __future__ import annotations

import csv
from io import StringIO

from .types import ExtractionResult, FileArtifact


def extract_content(artifact: FileArtifact) -> ExtractionResult:
    if artifact.modality == "text":
        text = artifact.path.read_text(encoding="utf-8", errors="replace")
        summary = _summarize_text(text)
        return ExtractionResult(
            text=text,
            summary=summary,
            needs_llm=False,
            extraction_method="local_text_reader",
            confidence=0.92,
        )

    if artifact.modality == "image":
        return _extract_image_metadata(artifact)

    if artifact.modality == "pdf":
        return _extract_pdf(artifact)

    if artifact.modality == "word":
        return _extract_word(artifact)

    if artifact.modality == "spreadsheet":
        return _extract_spreadsheet(artifact)

    return ExtractionResult(
        text="",
        summary=f"Arquivo {artifact.filename} identificado.",
        needs_llm=True,
        extraction_method="metadata_only",
        confidence=0.1,
        flags=["unknown_extraction"],
    )


def _summarize_text(text: str, limit: int = 220) -> str:
    compact = " ".join(text.split())
    if len(compact) <= limit:
        return compact
    return compact[: limit - 3].rstrip() + "..."


def _extract_pdf(artifact: FileArtifact) -> ExtractionResult:
    try:
        from pypdf import PdfReader
    except Exception:
        return _parser_missing(artifact, "pypdf")

    try:
        reader = PdfReader(str(artifact.path))
        page_text = "\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception as exc:
        return ExtractionResult(
            text="",
            summary=f"PDF {artifact.filename} identificado, mas a leitura falhou: {type(exc).__name__}.",
            needs_llm=True,
            extraction_method="pypdf_failed",
            confidence=0.25,
            flags=["document_structure_required", "parser_failed"],
        )

    if not page_text.strip():
        return ExtractionResult(
            text="",
            summary=f"PDF {artifact.filename} lido com pypdf, mas nenhum texto extraivel foi encontrado.",
            needs_llm=True,
            extraction_method="pypdf",
            confidence=0.45,
            flags=["document_structure_required", "empty_text_extraction"],
        )

    return ExtractionResult(
        text=page_text,
        summary=_summarize_text(page_text),
        needs_llm=False,
        extraction_method="pypdf",
        confidence=0.82,
    )


def _extract_word(artifact: FileArtifact) -> ExtractionResult:
    try:
        from docx import Document
    except Exception:
        return _parser_missing(artifact, "python-docx")

    try:
        document = Document(str(artifact.path))
        text = "\n".join(paragraph.text for paragraph in document.paragraphs if paragraph.text.strip())
    except Exception as exc:
        return ExtractionResult(
            text="",
            summary=f"Documento Word {artifact.filename} identificado, mas a leitura falhou: {type(exc).__name__}.",
            needs_llm=True,
            extraction_method="python_docx_failed",
            confidence=0.25,
            flags=["document_structure_required", "parser_failed"],
        )

    if not text.strip():
        return ExtractionResult(
            text="",
            summary=f"Documento Word {artifact.filename} lido, mas sem texto extraivel.",
            needs_llm=True,
            extraction_method="python_docx",
            confidence=0.45,
            flags=["document_structure_required", "empty_text_extraction"],
        )

    return ExtractionResult(
        text=text,
        summary=_summarize_text(text),
        needs_llm=False,
        extraction_method="python_docx",
        confidence=0.86,
    )


def _extract_spreadsheet(artifact: FileArtifact) -> ExtractionResult:
    if artifact.extension == ".csv":
        return _extract_csv(artifact)

    try:
        from openpyxl import load_workbook
    except Exception:
        return _parser_missing(artifact, "openpyxl")

    try:
        workbook = load_workbook(str(artifact.path), read_only=True, data_only=True)
        rows: list[str] = []
        for sheet in workbook.worksheets:
            rows.append(f"[sheet:{sheet.title}]")
            for row in sheet.iter_rows(values_only=True):
                values = [str(cell) for cell in row if cell is not None]
                if values:
                    rows.append(" | ".join(values))
                if len(rows) >= 80:
                    break
            if len(rows) >= 80:
                break
        text = "\n".join(rows)
    except Exception as exc:
        return ExtractionResult(
            text="",
            summary=f"Planilha {artifact.filename} identificada, mas a leitura falhou: {type(exc).__name__}.",
            needs_llm=True,
            extraction_method="openpyxl_failed",
            confidence=0.25,
            flags=["document_structure_required", "parser_failed"],
        )

    if not text.strip():
        return ExtractionResult(
            text="",
            summary=f"Planilha {artifact.filename} lida, mas sem celulas extraiveis.",
            needs_llm=True,
            extraction_method="openpyxl",
            confidence=0.45,
            flags=["document_structure_required", "empty_text_extraction"],
        )

    return ExtractionResult(
        text=text,
        summary=_summarize_text(text),
        needs_llm=False,
        extraction_method="openpyxl",
        confidence=0.82,
    )


def _extract_csv(artifact: FileArtifact) -> ExtractionResult:
    raw = artifact.path.read_text(encoding="utf-8", errors="replace")
    rows = []
    for index, row in enumerate(csv.reader(StringIO(raw))):
        rows.append(" | ".join(row))
        if index >= 80:
            break
    text = "\n".join(rows)
    return ExtractionResult(
        text=text,
        summary=_summarize_text(text),
        needs_llm=False,
        extraction_method="csv_reader",
        confidence=0.82,
    )


def _extract_image_metadata(artifact: FileArtifact) -> ExtractionResult:
    try:
        from PIL import Image
    except Exception:
        return ExtractionResult(
            text="",
            summary=f"Imagem recebida: {artifact.filename}. Pillow não instalado; precisa de modelo de visão.",
            needs_llm=True,
            extraction_method="image_metadata_only",
            confidence=0.3,
            flags=["vision_required", "parser_missing:pillow"],
        )

    try:
        with Image.open(artifact.path) as image:
            width, height = image.size
            mode = image.mode
            fmt = image.format or artifact.extension.lstrip(".").upper()
    except Exception as exc:
        return ExtractionResult(
            text="",
            summary=f"Imagem {artifact.filename} identificada, mas metadata falhou: {type(exc).__name__}.",
            needs_llm=True,
            extraction_method="pillow_failed",
            confidence=0.2,
            flags=["vision_required", "parser_failed"],
        )

    return ExtractionResult(
        text="",
        summary=f"Imagem {artifact.filename}: {width}x{height}, formato {fmt}, modo {mode}. Precisa de visão/OCR para conteúdo semântico.",
        needs_llm=True,
        extraction_method="pillow_image_metadata",
        confidence=0.55,
        flags=["vision_required"],
    )


def _parser_missing(artifact: FileArtifact, parser_name: str) -> ExtractionResult:
    return ExtractionResult(
        text="",
        summary=(
            f"Documento {artifact.filename} identificado como {artifact.modality}. "
            f"Parser ausente: {parser_name}."
        ),
        needs_llm=True,
        extraction_method="metadata_only",
        confidence=0.35,
        flags=["document_structure_required", f"parser_missing:{parser_name}"],
    )
