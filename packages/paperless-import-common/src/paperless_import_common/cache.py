from __future__ import annotations

import re
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from .files import sha256_file


@dataclass(frozen=True)
class CachedCopy:
    path: Path
    sha256: str
    cache_hit: bool


def cached_copy(
    source: Path, cache_dir: Path, version: str, suffix: str,
    build: Callable[[Path], None], validate: Callable[[Path], None],
) -> CachedCopy:
    """Cache a transformed copy; never change the source or publish partial bytes."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", version):
        raise ValueError("Invalid cache version")
    if not re.fullmatch(r"\.[A-Za-z0-9]+", suffix):
        raise ValueError("Invalid cache suffix")
    digest = sha256_file(source)
    directory = cache_dir / version
    target = directory / (digest + suffix)
    if target.exists():
        try:
            validate(target)
        except Exception:
            pass  # Rebuild a corrupt entry without publishing partial output.
        else:
            return CachedCopy(target, sha256_file(target), True)
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(prefix="." + digest + "-", suffix=suffix,
                                     dir=directory, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        build(temporary)
        validate(temporary)
        if sha256_file(source) != digest:
            raise RuntimeError("Source changed while building cached copy")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return CachedCopy(target, sha256_file(target), False)
