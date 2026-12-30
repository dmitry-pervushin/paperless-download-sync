from impots_paperless.console import (
    BRIGHT_BLUE,
    CYAN,
    GRAY,
    RESET,
    YELLOW,
    bright_blue,
    gray,
    progress,
    yellow,
)


def test_ansi_colors_can_be_forced(monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("FORCE_COLOR", "1")

    assert yellow("document.pdf") == f"{YELLOW}document.pdf{RESET}"
    assert gray("already exists") == f"{GRAY}already exists{RESET}"
    assert bright_blue("Declaration") == f"{BRIGHT_BLUE}Declaration{RESET}"


def test_no_color_disables_ansi_even_when_forced(monkeypatch):
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.setenv("NO_COLOR", "1")

    assert yellow("document.pdf") == "document.pdf"


def test_progress_is_cyan_and_ends_with_ellipsis(monkeypatch, capsys):
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("FORCE_COLOR", "1")

    progress("Fetching Paperless IDs")

    assert capsys.readouterr().out == f"{CYAN}Fetching Paperless IDs...{RESET}\n"


def test_download_progress_colors_number_title_and_status(monkeypatch, capsys):
    from paperless_import_common.console import download_progress
    monkeypatch.delenv('NO_COLOR', raising=False)
    monkeypatch.setenv('FORCE_COLOR', '1')
    download_progress(194, 237, '2018-09-30 Account Statement — Equity Awards - NVDA', 'already downloaded')
    assert capsys.readouterr().out == (
        f'{BRIGHT_BLUE}[194/237]{RESET} '
        f'{YELLOW}2018-09-30 Account Statement — Equity Awards - NVDA{RESET} — '
        f'{GRAY}already downloaded{RESET}\n'
    )


def test_download_progress_redirected_output_has_no_color_codes(monkeypatch, capsys):
    from paperless_import_common.console import download_progress
    monkeypatch.delenv('FORCE_COLOR', raising=False)
    monkeypatch.delenv('NO_COLOR', raising=False)
    download_progress(1, 2, 'Statement', 'saved')
    assert capsys.readouterr().out == '[1/2] Statement — saved\n'
