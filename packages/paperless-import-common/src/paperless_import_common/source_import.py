"""Import a completed local source archive using the shared Paperless workflow."""
from __future__ import annotations

from collections import Counter
import json

from .config import AppConfig
from .manifest import checked_download_manifest
from .paperless import PaperlessClient, import_missing, write_sync_report


def read_only_request(request) -> None:
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        raise RuntimeError(f"Dry-run blocked a {request.method} request")


def import_archive(config: AppConfig, *, dry_run=False, download_report=None) -> int:
    documents = checked_download_manifest(config.manifest_path)
    if download_report is not None and download_report.is_file():
        latest = json.loads(download_report.read_text(encoding="utf-8"))
        if latest.get("state") != "complete":
            print("Using the last completed archive; the latest download did not finish and newer documents may be missing.")
    if not documents:
        print("Done: no PDF documents in the completed archive")
        return 0
    with PaperlessClient(config.paperless) as client:
        if dry_run:
            client.client.event_hooks["request"].append(read_only_request)
        client.check()
        results = import_missing(client, documents, config.paperless, config.import_, dry_run=dry_run)
    report = config.report_path or config.base_dir / "sync-report.json"
    report.parent.mkdir(parents=True, exist_ok=True)
    write_sync_report(report, results)
    report.chmod(0o600)
    counts = Counter(item.action for item in results)
    print("Done: " + ", ".join(f"{key}={value}" for key, value in counts.items()))
    print(f"Report: {report}")
    return 2 if any(key in counts for key in ("error", "failure", "timeout")) else 0
