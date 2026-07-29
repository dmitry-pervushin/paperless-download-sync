from pathlib import Path

import pytest

from impots_paperless.config import load_config


def test_load_config_resolves_paths_relative_to_config(tmp_path: Path):
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        """
[impots]
download_dir = "taxes"

[paperless]
url = "https://paperless.example/"
token_env = "TEST_PAPERLESS_TOKEN"

[import]
tag_ids = [3, 9]
tag_names = ["Incoming"]
""",
        encoding="utf-8",
    )
    config = load_config(config_path)
    assert config.impots.download_dir == (tmp_path / "taxes").resolve()
    assert config.paperless.url == "https://paperless.example"
    assert config.import_.tag_ids == (3, 9)
    assert config.import_.tag_names == ("Incoming",)


def test_token_must_be_in_environment(tmp_path: Path, monkeypatch):
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        '[paperless]\ntoken_env = "MISSING_TEST_TOKEN"\n',
        encoding="utf-8",
    )
    monkeypatch.delenv("MISSING_TEST_TOKEN", raising=False)
    with pytest.raises(ValueError, match="MISSING_TEST_TOKEN"):
        load_config(config_path).paperless.token()
