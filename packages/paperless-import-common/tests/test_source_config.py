from pathlib import Path

import pytest
import yaml

from paperless_import_common.config import load_config


def shared(tmp_path):
    data = {
        "paperless": {"url": "https://paperless.example", "index_cache": ".state/shared-index.json"},
        "impots_particuliers": {"download_dir": "tax-docs"},
        "schwab": {"download_dir": "bank-docs"},
        "import": {
            "impots_particuliers": {"rules": [{"filename_pattern": "", "correspondent_name": "Tax office", "tags": ["tax"]}]},
            "schwab": {"rules": [{"filename_pattern": "", "correspondent_name": "Charles Schwab", "tags": ["bank"]}]},
        },
    }
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(data))
    return path, data


def test_source_rules_and_reports_are_isolated_but_caches_are_shared(tmp_path):
    path, _ = shared(tmp_path)
    tax = load_config(path, source="impots_particuliers")
    bank = load_config(path, source="schwab")
    assert tax.import_.rules[0].tags == ("tax",)
    assert bank.import_.rules[0].tags == ("bank",)
    assert tax.import_.rules[0].correspondent_name == "Tax office"
    assert bank.import_.rules[0].correspondent_name == "Charles Schwab"
    assert tax.paperless.index_cache == bank.paperless.index_cache
    assert tax.import_.normalized_dir == bank.import_.normalized_dir
    assert tax.manifest_path == tmp_path / "tax-docs/manifest.json"
    assert bank.manifest_path == tmp_path / "bank-docs/manifest.json"
    assert tax.report_path != bank.report_path
    assert tax.report_path == tmp_path / ".state/reports/impots_particuliers.json"


def test_toolbox_without_source_does_not_inherit_source_metadata(tmp_path):
    path, _ = shared(tmp_path)
    config = load_config(path)
    assert config.source_sections
    assert config.import_.rules == ()
    assert config.paperless.url == "https://paperless.example"


def test_missing_source_and_mixed_schemas_are_rejected(tmp_path):
    path, data = shared(tmp_path)
    with pytest.raises(ValueError, match="Missing import.unknown"):
        load_config(path, source="unknown")
    data["import"]["rules"] = []
    path.write_text(yaml.safe_dump(data))
    with pytest.raises(ValueError, match="mix flat"):
        load_config(path, source="schwab")


def test_legacy_flat_config_still_selects_legacy_tax_manifest(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("impots:\n  download_dir: old-tax\nimport:\n  rules: []\n")
    config = load_config(path, source="impots_particuliers")
    assert config.manifest_path == tmp_path / "old-tax/manifest.json"
    assert config.report_path == tmp_path / "sync-report.json"
