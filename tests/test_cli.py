from impots_paperless.cli import _confirm_filename_deletion, _matches_by_filename


def test_matches_are_grouped_in_local_filename_order_case_insensitively():
    matches = [
        {"id": 8, "original_file_name": "SECOND.pdf"},
        {"id": 3, "original_file_name": "first.PDF"},
        {"id": 4, "original_file_name": "FIRST.pdf"},
    ]

    groups = _matches_by_filename(
        ["First.pdf", "second.pdf", "FIRST.PDF"], matches
    )

    assert [(name, [item["id"] for item in documents]) for name, documents in groups] == [
        ("First.pdf", [3, 4]),
        ("second.pdf", [8]),
    ]


def test_confirmation_reprompts_and_accepts_all(monkeypatch, capsys):
    answers = iter(["perhaps", "a"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))

    assert _confirm_filename_deletion("tax.pdf", [3, 4]) == "all"
    assert "Please answer" in capsys.readouterr().out


def test_confirmation_declines_without_interactive_input(monkeypatch, capsys):
    def no_input(prompt):
        raise EOFError

    monkeypatch.setattr("builtins.input", no_input)

    assert _confirm_filename_deletion("tax.pdf", [3]) == "no"
    assert "deletion declined" in capsys.readouterr().out
