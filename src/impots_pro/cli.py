from __future__ import annotations

import argparse

from paperless_import_common.console import safe_error
from paperless_import_common.source_import import import_archive

from .browser import browser_page, open_account
from .config import load_config


def _parser():
    parser = argparse.ArgumentParser(description="Download documents from the impots professional fiscal account")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--dry-run", action="store_true", help="No browser, downloads or writes to Paperless")
    parser.add_argument("command", choices=("login", "scan", "download", "import", "sync"))
    return parser


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    try:
        config = load_config(args.config)
        if args.command == "login":
            if args.dry_run:
                print("Would open impots pro login; dry-run does not start Chrome")
            else:
                with browser_page(config.pro) as page:
                    open_account(page, config.pro)
                print("Impots pro sign-in is ready")
            return 0
        if args.command in ("scan", "download", "sync"):
            if args.dry_run and args.command != "sync":
                print("Dry-run does not open Chrome or download files")
                return 0
            if not args.dry_run:
                from .downloader import run
                report = run(config.pro, scan=args.command == "scan")
                if args.command == "scan":
                    print(f"Done: found {report['seen']} documents")
                else:
                    print(f"Done: saved {report['downloaded']}, already downloaded {report['unchanged']}")
                if args.command != "sync":
                    return 0
        return import_archive(config.common, dry_run=args.dry_run,
                              download_report=config.pro.state_dir / "download-report.json")
    except KeyboardInterrupt:
        print("Interrupted; completed PDFs remain in the local archive")
        return 130
    except Exception as exc:
        print(f"Error: {safe_error(exc)}")
        return 1
