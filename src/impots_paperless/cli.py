from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import load_config
from .downloader import download_all
from .manifest import load_download_manifest
from .paperless import (
    PaperlessClient,
    build_exact_index,
    import_missing,
    write_sync_report,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="impots-paperless",
        description=(
            "Download all available tax PDFs from a personal impots.gouv.fr "
            "account and import only exact missing files into Paperless-ngx."
        ),
    )
    parser.add_argument(
        "--config", default="config.toml", help="Path to TOML configuration"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("download", help="Open a browser and download all tax PDFs")
    sub.add_parser("paperless-index", help="Build/update the exact Paperless hash index")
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
    try:
        config = load_config(args.config)
        manifest_path = config.impots.download_dir / "manifest.json"
        if args.command == "download":
            documents = download_all(config.impots)
            print(f"Done: {len(documents)} unique PDFs in {config.impots.download_dir}")
            return 0
        if args.command == "paperless-index":
            with PaperlessClient(config.paperless) as client:
                client.check()
                index = build_exact_index(client, config.paperless.index_cache)
            print(f"Done: {len(index)} unique hashes indexed")
            return 0
        if args.command == "import":
            documents = _manifest(manifest_path)
        else:
            documents = download_all(config.impots)
        with PaperlessClient(config.paperless) as client:
            client.check()
            results = import_missing(
                client, documents, config.paperless, config.import_
            )
        report_path = config.base_dir / "sync-report.json"
        write_sync_report(report_path, results)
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


if __name__ == "__main__":
    raise SystemExit(main())
