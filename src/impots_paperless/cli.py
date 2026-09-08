from __future__ import annotations

import argparse
import sys
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .config import load_config
from .console import progress
from .downloader import download_all
from .manifest import load_download_manifest
from .paperless import (
    PaperlessClient,
    build_exact_index,
    documents_matching_original_filenames,
    find_exact_duplicates,
    find_normalized_duplicates,
    find_original_filename_duplicates,
    import_missing,
    max_archive_serial_numbers,
    write_deletion_report,
    write_sync_report,
)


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


def _matches_by_filename(
    local_names: Iterable[str], matches: Iterable[dict[str, Any]]
) -> list[tuple[str, list[dict[str, Any]]]]:
    matches_by_name: dict[str, list[dict[str, Any]]] = {}
    for document in matches:
        key = str(document.get("original_file_name") or "").strip().casefold()
        matches_by_name.setdefault(key, []).append(document)
    result: list[tuple[str, list[dict[str, Any]]]] = []
    seen: set[str] = set()
    for filename in local_names:
        key = filename.strip().casefold()
        if not key or key in seen:
            continue
        seen.add(key)
        if key in matches_by_name:
            result.append((filename, matches_by_name[key]))
    return result


def _confirm_filename_deletion(filename: str, document_ids: list[int]) -> str:
    ids = ", ".join(str(value) for value in document_ids)
    while True:
        try:
            answer = input(
                f"Delete {len(document_ids)} Paperless document(s) matching "
                f"{filename!r} (IDs: {ids})? [y/N/a/q] "
            ).strip().casefold()
        except EOFError:
            print("No interactive input available; deletion declined.")
            return "no"
        if answer in ("", "n", "no"):
            return "no"
        if answer in ("y", "yes"):
            return "yes"
        if answer in ("a", "all"):
            return "all"
        if answer in ("q", "quit"):
            return "quit"
        print("Please answer y (yes), n (no), a (all remaining), or q (quit).")


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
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
        if args.command == "paperless-index":
            with PaperlessClient(config.paperless) as client:
                client.check()
                index = build_exact_index(client, config.paperless.index_cache)
            print(f"Done: {len(index)} unique hashes indexed")
            return 0
        if args.command == "duplicates":
            with PaperlessClient(config.paperless) as client:
                client.check()
                groups = find_exact_duplicates(
                    client, config.paperless.index_cache
                )
            if not groups:
                print("No exact duplicate originals found.")
            else:
                print(
                    f"Found {len(groups)} exact duplicate group(s):"
                )
                for group in groups:
                    ids = ", ".join(str(value) for value in group.document_ids)
                    print(f"{group.sha256}  document IDs: {ids}")
            return 0
        if args.command == "duplicates-by-name":
            with PaperlessClient(config.paperless) as client:
                client.check()
                progress("Fetching Paperless documents and original filenames")
                groups = find_original_filename_duplicates(
                    client.iter_documents()
                )
            if not groups:
                print("No duplicate original filenames found.")
            else:
                print(
                    f"Found {len(groups)} duplicate original filename group(s):"
                )
                for group in groups:
                    ids = ", ".join(str(value) for value in group.document_ids)
                    print(f"{group.original_file_name!r}  document IDs: {ids}")
            return 0
        if args.command == "duplicates-normalized":
            with tempfile.TemporaryDirectory(
                prefix="paperless-toolbox-sources-"
            ) as source_temp, tempfile.TemporaryDirectory(
                prefix="paperless-toolbox-normalized-"
            ) as normalized_temp:
                normalized_dir = (
                    Path(args.keep_normalized).expanduser().resolve()
                    if args.keep_normalized
                    else Path(normalized_temp)
                )
                with PaperlessClient(config.paperless) as client:
                    client.check()
                    report = find_normalized_duplicates(
                        client,
                        normalized_dir=normalized_dir,
                        source_dir=Path(source_temp),
                    )
            print(
                f"Compared {report.candidate_documents} document(s) in "
                f"{report.candidate_groups} candidate group(s)."
            )
            if not report.duplicate_groups:
                print("No matching normalized PDF copies found.")
            else:
                print(
                    f"Found {len(report.duplicate_groups)} normalized "
                    "duplicate group(s):"
                )
                for group in report.duplicate_groups:
                    ids = ", ".join(str(value) for value in group.document_ids)
                    names = " | ".join(group.original_file_names)
                    print(f"{group.sha256}  document IDs: {ids}  names: {names!r}")
            for failure in report.failures:
                print(f"Normalization failed: {failure}", file=sys.stderr)
            if args.keep_normalized:
                print(f"Normalized copies: {normalized_dir}")
            return 2 if report.failures else 0
        if args.command == "delete-imported-by-name":
            local_documents = _manifest(manifest_path)
            existing_local_documents = [
                document for document in local_documents if Path(document.path).is_file()
            ]
            missing_count = len(local_documents) - len(existing_local_documents)
            local_names = [
                Path(document.path).name for document in existing_local_documents
            ]
            if missing_count:
                print(
                    f"Ignoring {missing_count} manifest entries whose local file "
                    "is missing."
                )
            with PaperlessClient(config.paperless) as client:
                client.check()
                progress("Fetching Paperless documents and original filenames")
                matches = documents_matching_original_filenames(
                    client.iter_documents(), local_names
                )
                groups = _matches_by_filename(local_names, matches)
                print(
                    f"Matched {len(matches)} Paperless document(s) against "
                    f"{len(set(name.casefold() for name in local_names))} "
                    "local filename(s)."
                )
                deleted_ids: list[int] = []
                declined_ids: list[int] = []
                failures: list[str] = []
                apply_deletions = args.apply and not args.dry_run
                approve_remaining = False
                for group_number, (filename, documents_for_name) in enumerate(groups):
                    print(f"\nLocal file: {filename!r}")
                    for document in documents_for_name:
                        print(
                            f"  Paperless {document['id']}: "
                            f"{document.get('original_file_name')!r}  "
                            f"title={document.get('title')!r}"
                        )
                    document_ids = [
                        int(document["id"]) for document in documents_for_name
                    ]
                    if not apply_deletions:
                        declined_ids.extend(document_ids)
                        continue
                    decision = (
                        "yes"
                        if approve_remaining
                        else _confirm_filename_deletion(filename, document_ids)
                    )
                    if decision == "quit":
                        declined_ids.extend(document_ids)
                        declined_ids.extend(
                            int(document["id"])
                            for _, remaining_documents in groups[group_number + 1 :]
                            for document in remaining_documents
                        )
                        break
                    if decision == "no":
                        declined_ids.extend(document_ids)
                        continue
                    if decision == "all":
                        approve_remaining = True
                    for document_id in document_ids:
                        try:
                            client.delete_document(document_id)
                            deleted_ids.append(document_id)
                            print(f"Deleted Paperless document {document_id}")
                        except Exception as exc:
                            failures.append(f"document {document_id}: {exc}")
                            print(
                                f"Deletion failed for document {document_id}: {exc}",
                                file=sys.stderr,
                            )
            report_path = Path(args.report).expanduser()
            if not report_path.is_absolute():
                report_path = config.base_dir / report_path
            write_deletion_report(
                report_path,
                matches,
                deleted_ids,
                failures,
                applied=apply_deletions,
                declined_ids=declined_ids,
            )
            if not apply_deletions:
                print(
                    "Preview only. Re-run with --apply to confirm each filename "
                    "group before deletion."
                )
            print(f"Report: {report_path.resolve()}")
            return 2 if failures else 0
        if args.command == "nra-max":
            with PaperlessClient(config.paperless) as client:
                client.check()
                progress("Fetching Paperless documents and archive serial numbers")
                maxima = max_archive_serial_numbers(client.iter_documents())
            if not maxima:
                print("No archive serial numbers found.")
            else:
                for item in maxima:
                    print(
                        f"{item.range_start:04d}-{item.range_end:04d}: "
                        f"{item.archive_serial_number} "
                        f"(document {item.document_id}: {item.title})"
                    )
            return 0
        if args.command == "import":
            documents = _manifest(manifest_path)
        elif args.dry_run:
            print("Dry-run sync uses the existing manifest and does not open the browser.")
            documents = _manifest(manifest_path)
        else:
            documents = download_all(config.impots)
        with PaperlessClient(config.paperless) as client:
            client.check()
            results = import_missing(
                client,
                documents,
                config.paperless,
                config.import_,
                dry_run=args.dry_run,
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
