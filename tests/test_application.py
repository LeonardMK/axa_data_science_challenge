import subprocess
import sys
from pathlib import Path
from runpy import run_module

import pytest

from src import application_name


def test_application_name():
    assert application_name() == "Citi Bike"


def test_main_shows_dashboard_commands(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["src.main", "--help"])
    with pytest.raises(SystemExit) as result:
        run_module("src.main", run_name="__main__")
    assert result.value.code == 0
    assert "prepare" in capsys.readouterr().out


def test_running_main_without_arguments_starts_dashboard(monkeypatch):
    from unittest.mock import patch

    monkeypatch.setattr(sys, "argv", ["src.main"])
    with patch("src.app.cli._serve") as serve:
        run_module("src.main", run_name="__main__")
    serve.assert_called_once_with(
        Path("data/dashboard.parquet"), "127.0.0.1", 8050, Path("data/crashes.parquet")
    )


@pytest.mark.parametrize(
    ("command", "expected_help"),
    [
        (["-m", "src.main", "serve"], "data/dashboard.parquet"),
        (["-m", "src.trips.download"], "--data-dir"),
        (["-m", "src.trips.ingest"], "--data-dir"),
        (["-m", "src.crashes.download"], "--data-dir"),
        (["-m", "src.crashes.ingest"], "--data-dir"),
        (["-m", "src.operating_reports"], "--data-dir"),
    ],
)
def test_checkout_entry_points(command, expected_help):
    result = subprocess.run(
        [sys.executable, *command, "--help"],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    assert expected_help in result.stdout
