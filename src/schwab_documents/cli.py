from __future__ import annotations

import argparse
import json
import os
from datetime import date, timedelta
from pathlib import Path

from paperless_import_common.files import sha256_file
from paperless_import_common.manifest import load_download_manifest
from paperless_import_common.paperless import PaperlessClient, build_exact_index, import_missing, write_sync_report

from .browser import browser_page, open_documents
from .catalog import Catalog
from .config import load_config


def _parser():
    parser = argparse.ArgumentParser(description="Import Equity Award Center documents through paperless-import-common")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--dry-run", action="store_true", help="No browser, downloads or writes to Paperless")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("login")
    for name in ("scan", "download", "sync"):
        command = commands.add_parser(name)
        command.add_argument("--from", dest="start", type=date.fromisoformat)
        command.add_argument("--to", dest="end", type=date.fromisoformat)
        command.add_argument("--recent-days", type=int)
    for name in ("import", "paperless-index", "verify", "status"):
        commands.add_parser(name)
    return parser


def _read_only(request):
    if request.method not in {"GET", "HEAD"}:
        raise RuntimeError("Dry-run blocked a write request to Paperless")


def checked_manifest(path: Path):
    if not path.is_file():
        raise RuntimeError("No downloaded manifest; run download first")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("complete") is not True:
        raise RuntimeError("The latest download was incomplete; finish download before importing")
    documents = load_download_manifest(path)
    # Validate the archive before indexing/uploading so one missing PDF cannot
    # turn a partial archive into an apparently successful synchronization.
    for document in documents:
        original = Path(document.path)
        if not original.is_file() or sha256_file(original) != document.sha256:
            raise RuntimeError("A downloaded original is missing or changed; run verify")
    return documents


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        config = load_config(args.config)
        common, source = config.common, config.schwab
        if args.command in {"status", "verify"}:
            with Catalog(source.catalog, source.download_dir) as catalog:
                result = catalog.status() if args.command == "status" else catalog.verify()
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 2 if result.get("invalid") else 0
        if args.command == "login":
            if args.dry_run:
                print("Would open Schwab login; dry-run does not start Chrome")
                return 0
            with browser_page(source) as page:
                open_documents(page, source)
            print("Schwab sign-in is ready")
            return 0
        if args.command in {"scan", "download", "sync"}:
            start, end = args.start, args.end
            if args.recent_days is not None:
                if args.recent_days <= 0 or start or end:
                    raise ValueError("--recent-days must be positive and cannot be combined with --from/--to")
                end = date.today()
                start = end - timedelta(days=args.recent_days - 1)
            if bool(start) != bool(end) or (start and start > end):
                raise ValueError("Specify both --from and --to in chronological order")
            if args.command != "sync" and args.dry_run:
                print("Dry-run does not open Chrome or download files")
                return 0
            if not args.dry_run:
                from .downloader import run
                report = run(source, "scan" if args.command == "scan" else "download", start=start, end=end)
                if args.command == "scan":
                    print(f"Done: found {report['seen']} documents")
                else:
                    print(f"Done: saved {report['downloaded']}, "
                          f"already downloaded {report['unchanged']}, "
                          f"skipped {report['unsupported']}")
                if args.command != "sync":
                    return 0
            elif start or end:
                raise ValueError("Dry-run sync uses the existing manifest; date filters require download first")
        documents = None
        if args.command != "paperless-index":
            documents = checked_manifest(source.download_dir / "manifest.json")
            latest_report = source.catalog.parent / "download-report.json"
            if latest_report.is_file():
                latest = json.loads(latest_report.read_text(encoding="utf-8"))
                if latest.get("state") == "incomplete":
                    print("Using the last completed archive; the latest download attempt did not finish. "
                          "It may not include newer documents from Schwab.")
            if not documents:
                print("The completed search contains no downloaded PDF documents")
                return 0
        with PaperlessClient(common.paperless) as client:
            if args.dry_run:
                client.client.event_hooks["request"].append(_read_only)
            client.check()
            if args.command == "paperless-index":
                index = build_exact_index(client, common.paperless.index_cache)
                print(f"Indexed {len(index)} hashes")
                return 0
            results = import_missing(client, documents, common.paperless, common.import_, dry_run=args.dry_run)
        report_path = common.report_path or common.base_dir / "sync-report.json"
        report_path.parent.mkdir(parents=True, exist_ok=True)
        write_sync_report(report_path, results)
        os.chmod(report_path, 0o600)
        counts = {}
        for result in results:
            counts[result.action] = counts.get(result.action, 0) + 1
        print("Done: " + ", ".join(f"{key}={value}" for key, value in counts.items()))
        print(f"Report: {report_path}")
        return 2 if any(key in counts for key in ("error", "failure", "timeout")) else 0
    except KeyboardInterrupt:
        print("Interrupted; completed files remain in the local archive")
        return 130
    except Exception as exc:
        # Website/browser exceptions may include signed URLs. Keep their detail
        # out of ordinary logs; the exception type and source phase suffice.
        if type(exc).__module__.startswith("playwright"):
            from .downloader import safe_error
            print(f"Browser error ({type(exc).__name__}): {safe_error(exc)}")
        else:
            print(f"Error: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
