from pathlib import Path

import pikepdf

from paperless_import_common.cleanup_cli import main


def test_cli_preserves_source_and_refuses_overwrite(tmp_path):
    source = tmp_path / "source.pdf"
    with pikepdf.new() as pdf:
        pdf.add_blank_page()
        pdf.docinfo["/Producer"] = "original"
        pdf.save(source)
    original = source.read_bytes()
    output = tmp_path / "cleaned.pdf"
    args = [str(source), "--cache-dir", str(tmp_path / "cache"), "--output", str(output)]
    assert main(args) == 0
    assert source.read_bytes() == original
    with pikepdf.open(output) as pdf:
        assert not pdf.docinfo
    assert main(args) == 1
    assert main([str(source), "--output", str(source)]) == 1
    assert source.read_bytes() == original
