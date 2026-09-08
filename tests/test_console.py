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
