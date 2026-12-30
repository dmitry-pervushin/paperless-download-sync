from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
from pathlib import Path

from .pdf_normalize import normalized_pdf_copy


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Normalize a PDF copy; preserve the source.")
    parser.add_argument("source", type=Path)
    parser.add_argument("--cache-dir", type=Path, default=Path(".state/normalized"))
    parser.add_argument("--output", type=Path, help="Also publish a copy at a new path")
    args = parser.parse_args(argv)
    try:
        if args.output and args.output.resolve() == args.source.resolve():
            raise ValueError("Output must differ from the source")
        if args.output and args.output.exists():
            raise FileExistsError(f"Output already exists: {args.output}")
        result = normalized_pdf_copy(args.source, args.cache_dir)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=args.output.parent, delete=False) as handle:
                temporary = Path(handle.name)
            try:
                shutil.copyfile(result.path, temporary)
                # Atomic publication without replacing an existing destination.
                os.link(temporary, args.output)
            finally:
                temporary.unlink(missing_ok=True)
        print(f"{args.output or result.path}\nSHA-256: {result.sha256}\nPages: {result.page_count}")
        return 0
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
