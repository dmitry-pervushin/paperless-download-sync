"""Publish complete archives only after every requested download succeeds."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone

from .console import safe_error
from .state import atomic_json


@contextmanager
def download_run(archive, report_path, *, scan=False, scope=None):
    report = {"source": archive.source, "scope": scope or {}, "state": "incomplete",
              "phase": "browser", "started_at": datetime.now(timezone.utc).isoformat(),
              "seen": 0, "downloaded": 0, "unchanged": 0, "unsupported": 0}
    atomic_json(report_path, report)
    try:
        yield report
        if not scan:
            report["phase"] = "publish_manifest"
            archive.checkpoint(complete=True, scope=report["scope"])
        report.update(state="complete", phase="finished")
    except BaseException as exc:
        report.update(state="incomplete", error=type(exc).__name__, error_message=safe_error(exc))
        if not scan:
            archive.checkpoint()
        raise
    finally:
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        atomic_json(report_path, report)
