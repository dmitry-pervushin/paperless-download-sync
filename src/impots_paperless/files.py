from __future__ import annotations

import hashlib
import re
import unicodedata
from pathlib import Path


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def safe_filename(value: str, fallback: str = "document.pdf") -> str:
    value = unicodedata.normalize("NFKC", value)
    value = value.replace("\x00", "")
    value = re.sub(r"[/\\:*?\"<>|]+", "-", value)
    value = re.sub(r"\s+", " ", value).strip(" .")
    if not value:
        value = fallback
    if len(value) > 180:
        stem, dot, suffix = value.rpartition(".")
        value = f"{stem[:160]}{dot}{suffix}" if dot else value[:180]
    return value


def unique_path(directory: Path, filename: str, content_hash: str) -> Path:
    target = directory / safe_filename(filename)
    if not target.exists():
        return target
    if sha256_file(target) == content_hash:
        return target
    return target.with_name(f"{target.stem}-{content_hash[:10]}{target.suffix}")


def is_pdf(data: bytes, content_type: str = "") -> bool:
    return data.startswith(b"%PDF-") or "application/pdf" in content_type.lower()
