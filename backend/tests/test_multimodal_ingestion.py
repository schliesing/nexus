import tempfile
import unittest
from pathlib import Path
from unittest import skipIf

from nexus_core.ingestion import (
    IngestionService,
    StorageDecision,
    UnsupportedFileTypeError,
)

try:
    from docx import Document
except Exception:  # pragma: no cover - dependency availability
    Document = None

try:
    from openpyxl import Workbook
except Exception:  # pragma: no cover - dependency availability
    Workbook = None

try:
    from PIL import Image
except Exception:  # pragma: no cover - dependency availability
    Image = None


class MultimodalIngestionTests(unittest.TestCase):
    def test_txt_file_is_extracted_classified_and_summarized_without_full_storage(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nota.txt"
            path.write_text(
                "Ideia: conectar agenda, memoria e rotina no Nexus para detectar padroes semanais.",
                encoding="utf-8",
            )

            result = IngestionService().ingest_file(path, decision=StorageDecision.ABSORB_AND_CLASSIFY)

            self.assertEqual(result.artifact.modality, "text")
            self.assertEqual(result.classification.primary_type, "idea")
            self.assertFalse(result.storage.full_document_stored)
            self.assertTrue(result.storage.summary_stored)
            self.assertIn("Nexus", result.classification.tags)

    def test_image_requires_llm_or_vision_before_semantic_classification(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "quadro.png"
            path.write_bytes(b"\x89PNG\r\n\x1a\n")

            result = IngestionService().ingest_file(path, decision=StorageDecision.ABSORB_AND_CLASSIFY)

            self.assertEqual(result.artifact.modality, "image")
            self.assertTrue(result.extraction.needs_llm)
            self.assertIn("vision_required", result.classification.flags)
            self.assertFalse(result.storage.full_document_stored)

    def test_pdf_without_decision_requires_user_choice_before_storage(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "contrato.pdf"
            path.write_bytes(b"%PDF-1.7\n% fake pdf")

            result = IngestionService().ingest_file(path)

            self.assertEqual(result.artifact.modality, "pdf")
            self.assertTrue(result.requires_user_decision)
            self.assertIn("guardar o documento inteiro", result.user_prompt)
            self.assertFalse(result.storage.full_document_stored)

    def test_store_full_document_records_full_storage_decision(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "planilha.xlsx"
            path.write_bytes(b"PK\x03\x04 fake xlsx")

            result = IngestionService().ingest_file(path, decision=StorageDecision.STORE_FULL_DOCUMENT)

            self.assertEqual(result.artifact.modality, "spreadsheet")
            self.assertTrue(result.storage.full_document_stored)
            self.assertTrue(result.extraction.needs_llm)
            self.assertIn("document_structure_required", result.classification.flags)

    @skipIf(Document is None, "python-docx not installed")
    def test_docx_file_extracts_real_text_when_parser_is_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nota.docx"
            document = Document()
            document.add_paragraph("Ideia: conectar documentos Word ao Nexus para organizar padrões.")
            document.save(path)

            result = IngestionService().ingest_file(path, decision=StorageDecision.ABSORB_AND_CLASSIFY)

            self.assertEqual(result.artifact.modality, "word")
            self.assertEqual(result.extraction.extraction_method, "python_docx")
            self.assertFalse(result.extraction.needs_llm)
            self.assertEqual(result.classification.primary_type, "idea")

    @skipIf(Workbook is None, "openpyxl not installed")
    def test_xlsx_file_extracts_cells_when_parser_is_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tarefas.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet["A1"] = "Projeto"
            sheet["B1"] = "Nota"
            sheet["A2"] = "Nexus"
            sheet["B2"] = "Ideia: medir rotina semanal"
            workbook.save(path)

            result = IngestionService().ingest_file(path, decision=StorageDecision.ABSORB_AND_CLASSIFY)

            self.assertEqual(result.artifact.modality, "spreadsheet")
            self.assertEqual(result.extraction.extraction_method, "openpyxl")
            self.assertFalse(result.extraction.needs_llm)
            self.assertIn("Nexus", result.extraction.text)

    @skipIf(Image is None, "pillow not installed")
    def test_image_file_reads_dimensions_when_pillow_is_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "quadro.png"
            Image.new("RGB", (64, 32), color=(12, 20, 30)).save(path)

            result = IngestionService().ingest_file(path, decision=StorageDecision.ABSORB_AND_CLASSIFY)

            self.assertEqual(result.artifact.modality, "image")
            self.assertEqual(result.extraction.extraction_method, "pillow_image_metadata")
            self.assertIn("64x32", result.extraction.summary)
            self.assertTrue(result.extraction.needs_llm)

    def test_rejects_unsupported_file_type(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "arquivo.bin"
            path.write_bytes(b"unknown")

            with self.assertRaises(UnsupportedFileTypeError):
                IngestionService().ingest_file(path, decision=StorageDecision.ABSORB_AND_CLASSIFY)


if __name__ == "__main__":
    unittest.main()
