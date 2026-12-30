from __future__ import annotations

import argparse
import importlib

SOURCES = {
    "impots_particuliers": ("impots_paperless.cli", {"download", "sync", "import"}),
    "schwab": ("schwab_documents.cli", {"login", "scan", "download", "sync", "import", "verify", "status"}),
}


def _parser():
    parser = argparse.ArgumentParser(description="Import documents from impots particuliers and Schwab")
    parser.add_argument("--config", default="config.yaml", help="Shared YAML configuration")
    parser.add_argument("--source", choices=[*SOURCES, "all"], help="Select a document source explicitly")
    parser.add_argument("--dry-run", action="store_true", help="Use local manifests; no browser or writes to Paperless")
    parser.add_argument("command", choices=["login", "scan", "download", "sync", "import", "verify", "status", "paperless-index"])
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args, extra = parser.parse_known_args(argv)
    forwarded = ["--config", args.config]
    if args.dry_run:
        forwarded.append("--dry-run")
    forwarded.extend([args.command, *extra])
    if args.command == "paperless-index":
        from paperless_import_common.cli import main as toolbox_main
        return toolbox_main(forwarded)
    if args.source is None:
        parser.error("--source is required for source operations")
    names = list(SOURCES) if args.source == "all" else [args.source]
    adapters = []
    # Validate routing, options and both configurations before starting the first
    # source. A typo must not cause one source to import before another rejects it.
    try:
        if len(names) > 1:
            from paperless_import_common.config import load_config
            if not load_config(args.config).source_sections:
                raise ValueError("Multiple sources require separate import.<source> sections")
        for name in names:
            module_name, commands = SOURCES[name]
            if args.command not in commands:
                parser.error(f"{args.command} is not supported by {name}")
            adapter = importlib.import_module(module_name)
            adapter._parser().parse_args(forwarded)
            adapter.load_config(args.config)
            adapters.append((name, adapter))
    except (ValueError, OSError) as exc:
        print(f"Configuration error: {exc}")
        return 1
    for name, adapter in adapters:
        print(f"Source: {name}", flush=True)
        result = adapter.main(forwarded)
        if result:
            return result
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
