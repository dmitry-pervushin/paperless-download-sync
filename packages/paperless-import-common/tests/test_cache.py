from pathlib import Path

import pytest

from paperless_import_common.cache import cached_copy


def test_cache_recovers_corruption_and_separates_transform_versions(tmp_path):
    source = tmp_path / "source"
    source.write_bytes(b"original")
    calls = []

    def build(path):
        calls.append(path)
        path.write_bytes(b"copy")

    def validate(path):
        if path.read_bytes() != b"copy":
            raise ValueError("corrupt copy")

    def get(version="v1"):
        return cached_copy(source, tmp_path / "cache", version, ".bin", build, validate)

    first = get()
    assert not first.cache_hit
    assert get().cache_hit
    first.path.write_bytes(b"broken")
    assert not get().cache_hit
    assert get("v2").path != first.path
    assert len(calls) == 3
    assert source.read_bytes() == b"original"


def test_failed_build_does_not_publish_partial_file(tmp_path):
    source = tmp_path / "source"
    source.write_bytes(b"original")

    def fail(path):
        path.write_bytes(b"partial")
        raise RuntimeError("interrupted")

    with pytest.raises(RuntimeError, match="interrupted"):
        cached_copy(source, tmp_path / "cache", "v1", ".bin", fail, lambda path: None)
    assert list((tmp_path / "cache/v1").iterdir()) == []
    assert source.read_bytes() == b"original"


def test_changed_source_is_not_published_under_old_hash(tmp_path):
    source = tmp_path / "source"
    source.write_bytes(b"original")

    def build(path):
        path.write_bytes(b"copy")
        source.write_bytes(b"changed")

    with pytest.raises(RuntimeError, match="Source changed"):
        cached_copy(source, tmp_path / "cache", "v1", ".bin", build, lambda path: None)
    assert list((tmp_path / "cache/v1").iterdir()) == []
