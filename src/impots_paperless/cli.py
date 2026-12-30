from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from paperless_import_common.cli import (
    main as toolbox_main,
    _matches_by_filename,
    _confirm_filename_deletion,
)

from .config import load_config
from .downloader import download_all
from .manifest import load_download_manifest
from .paperless import PaperlessClient, import_missing, write_sync_report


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


def _manifest(config_path: Path) -> list:
    documents = load_download_manifest(config_path)
    if not documents:
        raise RuntimeError(
            f"No downloaded documents in {config_path}. Run download first."
        )
    return documents


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command in {"paperless-index", "duplicates", "duplicates-by-name", "duplicates-normalized", "delete-imported-by-name", "nra-max"}:
        forwarded = list(argv) if argv is not None else sys.argv[1:]
        return toolbox_main(["--source", "impots_particuliers", *forwarded])
    try:
        config = load_config(args.config)
        manifest_path = config.impots.download_dir / "manifest.json"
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
        if args.command == "import":
            documents = _manifest(manifest_path)
        elif args.dry_run:
            print("Dry-run sync uses the existing manifest and does not open the browser.")
            documents = _manifest(manifest_path)
        else:
            documents = download_all(config.impots)
        with PaperlessClient(config.paperless) as client:
            if args.dry_run:
                client.client.event_hooks["request"].append(_read_only)
            client.check()
            results = import_missing(
                client,
                documents,
                config.paperless,
                config.import_,
                dry_run=args.dry_run,
            )
        report_path = config.report_path or config.base_dir / "sync-report.json"
        report_path.parent.mkdir(parents=True, exist_ok=True)
        write_sync_report(report_path, results)
        os.chmod(report_path, 0o600)
        counts: dict[str, int] = {}
        for result in results:
            counts[result.action] = counts.get(result.action, 0) + 1
        print("Done: " + ", ".join(f"{key}={value}" for key, value in counts.items()))
        print(f"Report: {report_path}")
        return 0 if not any(key in counts for key in ("error", "failure", "timeout")) else 2
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


def _read_only(request):
    if request.method not in {"GET", "HEAD"}:
        raise RuntimeError("Dry-run blocked a write request to Paperless")


if __name__ == "__main__":
    raise SystemExit(main())
