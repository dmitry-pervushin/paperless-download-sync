from __future__ import annotations

import argparse
import sys
from pathlib import Path

from paperless_import_common.cli import (
    main as toolbox_main,
    _matches_by_filename,
    _confirm_filename_deletion,
)

from paperless_import_common.source_import import import_archive

from .config import load_config
from .downloader import download_all
from .manifest import DownloadedDocument
from .paperless import import_missing


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=Path(sys.argv[0]).name,
        description=(
            "Synchronize impots.gouv.fr documents and inspect a Paperless-ngx "
            "instance."
        ),
    )
    parser.add_argument(
        "--config", default="config.yaml", help="Path to YAML configuration"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show reasons without upload, metadata update, or deletion",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    download = sub.add_parser(
        "download", help="Open a browser and download all tax PDFs"
    )
    download.add_argument(
        "--diagnostics-only",
        action="store_true",
        help="Discover links and save page diagnostics without fetching PDFs",
    )
    sub.add_parser("paperless-index", help="Build/update the exact Paperless hash index")
    sub.add_parser(
        "duplicates", help="Find exact duplicate originals in Paperless by SHA-256"
    )
    sub.add_parser(
        "duplicates-by-name",
        help="Find documents with the same original filename",
    )
    normalized = sub.add_parser(
        "duplicates-normalized",
        help="Compare metadata-stripped canonical PDF copies of candidates",
    )
    normalized.add_argument(
        "--keep-normalized",
        metavar="DIR",
        help="Keep normalized comparison PDFs in this directory",
    )
    delete_by_name = sub.add_parser(
        "delete-imported-by-name",
        help="Delete Paperless documents whose original names occur in the manifest",
    )
    delete_by_name.add_argument(
        "--apply",
        action="store_true",
        help=(
            "Ask for confirmation and delete approved groups; without this flag "
            "only show matching documents"
        ),
    )
    delete_by_name.add_argument(
        "--report",
        default="delete-by-name-report.json",
        help="Path for the deletion report",
    )
    sub.add_parser(
        "nra-max",
        help="Show the maximum archive serial number in each block of 1000",
    )
    sub.add_parser("import", help="Import downloaded PDFs missing from Paperless")
    sub.add_parser("sync", help="Download, compare, and import missing PDFs")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command in {"paperless-index", "duplicates", "duplicates-by-name", "duplicates-normalized", "delete-imported-by-name", "nra-max"}:
        forwarded = list(argv) if argv is not None else sys.argv[1:]
        return toolbox_main(["--source", "impots_particuliers", *forwarded])
    try:
        config = load_config(args.config)
        if args.command == "download":
            if args.dry_run:
                print(
                    "Would open impots.gouv.fr and download available PDFs; "
                    "dry-run does not start the browser or write files."
                )
                return 0
            documents = download_all(
                config.impots, diagnostics_only=args.diagnostics_only
            )
            if args.diagnostics_only:
                print("Done: diagnostics collected; no PDFs were fetched.")
                return 0
            print(f"Done: {len(documents)} unique PDFs in {config.impots.download_dir}")
            return 0
        if args.command == "sync" and not args.dry_run:
            download_all(config.impots)
        return import_archive(config, dry_run=args.dry_run,
                              download_report=config.impots.download_dir / "download-report.json",
                              document_type=DownloadedDocument, allow_legacy=True,
                              import_documents=import_missing)
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1



if __name__ == "__main__":
    raise SystemExit(main())
