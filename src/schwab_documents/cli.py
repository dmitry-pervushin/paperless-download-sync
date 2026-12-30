from __future__ import annotations

import argparse
import json
from datetime import date, timedelta

from paperless_import_common.manifest import checked_download_manifest as checked_manifest
from paperless_import_common.source_import import import_archive
from paperless_import_common.cli import main as toolbox_main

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


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        config = load_config(args.config)
        common, source = config.common, config.schwab
        if args.command in {"status", "verify"}:
            with Catalog(source.legacy_catalog, source.download_dir,
                         report_path=source.state_dir / "download-report.json") as catalog:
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
        if args.command == "paperless-index":
            forwarded = ["--config", args.config, "--source", "schwab"]
            if args.dry_run:
                forwarded.append("--dry-run")
            return toolbox_main([*forwarded, "paperless-index"])
        return import_archive(common, dry_run=args.dry_run,
                              download_report=source.state_dir / "download-report.json")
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
