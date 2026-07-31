from __future__ import annotations

from pathlib import Path

from .types import FileArtifact, UnsupportedFileTypeError


MODALITY_BY_EXTENSION = {
    ".txt": "text",
    ".md": "text",
    ".csv": "spreadsheet",
    ".pdf": "pdf",
    ".docx": "word",
    ".doc": "word",
    ".xlsx": "spreadsheet",
    ".xls": "spreadsheet",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".webp": "image",
    ".heic": "image",
}


def detect_artifact(path: Path) -> FileArtifact:
    resolved = Path(path)
    extension = resolved.suffix.lower()
    modality = MODALITY_BY_EXTENSION.get(extension)
    if modality is None:
        raise UnsupportedFileTypeError(f"Unsupported file type: {extension}")
    return FileArtifact(
        path=resolved,
        filename=resolved.name,
        extension=extension,
        modality=modality,
        size_bytes=resolved.stat().st_size,
    )

