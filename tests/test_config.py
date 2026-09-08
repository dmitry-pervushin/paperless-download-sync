from pathlib import Path

import pytest

from impots_paperless.config import load_config


def test_load_config_resolves_paths_relative_to_config(tmp_path: Path):
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        """
impots:
  download_dir: taxes
paperless:
  url: https://paperless.example/
  token_env: TEST_PAPERLESS_TOKEN
import:
  tag_ids: [3, 9]
  update_existing_metadata: true
  rules:
    - filename_pattern: Avis_de_taxes_foncieres
      title_pattern: RUE DESIREE CLARY
      document_type: Avis d'impot
      tags: [impots, taxes-foncieres]
      date: 01/05/$Y
    - filename_pattern: Decla_en_ligne
      document_type: Declaration
      tags: [impots, declaration]
    - filename_pattern: ""
      correspondent_name: Impots.gouv.fr
      tags: [incoming]
""",
        encoding="utf-8",
    )
    config = load_config(config_path)
    assert config.impots.download_dir == (tmp_path / "taxes").resolve()
    assert config.paperless.url == "https://paperless.example"
    assert config.import_.tag_ids == (3, 9)
    assert config.import_.normalized_dir == (tmp_path / ".state/normalized").resolve()
    assert config.import_.update_existing_metadata is True
    assert config.import_.rules[0].filename_pattern == "Avis_de_taxes_foncieres"
    assert config.import_.rules[0].title_pattern == "RUE DESIREE CLARY"
    assert config.import_.rules[0].document_type == "Avis d'impot"
    assert config.import_.rules[0].tags == ("impots", "taxes-foncieres")
    assert config.import_.rules[0].date == "01/05/$Y"
    assert config.import_.rules[1].tags == ("impots", "declaration")
    assert config.import_.rules[2].filename_pattern == ""
    assert config.import_.rules[2].correspondent_name == "Impots.gouv.fr"


def test_removed_global_name_options_are_rejected(tmp_path: Path):
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        "import:\n  tag_names: [incoming]\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="rules"):
        load_config(config_path)


def test_token_must_be_in_environment(tmp_path: Path, monkeypatch):
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        "paperless:\n  token_env: MISSING_TEST_TOKEN\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("MISSING_TEST_TOKEN", raising=False)
    with pytest.raises(ValueError, match="MISSING_TEST_TOKEN"):
        load_config(config_path).paperless.token()


def test_invalid_document_type_regex_is_rejected(tmp_path: Path):
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        "import:\n  rules:\n    - filename_pattern: '[broken'\n"
        "      document_type: Declaration\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Invalid filename_pattern"):
        load_config(config_path)


def test_old_rule_names_are_rejected_with_migration_hint(tmp_path: Path):
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        "import:\n  filename_rules:\n    - pattern: old\n      tags: [incoming]\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="renamed to import.rules"):
        load_config(config_path)


def test_invalid_rule_date_format_is_rejected(tmp_path: Path):
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        "import:\n  rules:\n    - filename_pattern: Avis\n"
        "      date: 2026-05-01\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match=r"DD/MM/\$Y"):
        load_config(config_path)
