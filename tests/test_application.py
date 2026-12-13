import subprocess
import sys
from pathlib import Path

import pytest

from src import application_name
from src.main import main


def test_application_name():
    assert application_name() == "Citi Bike"


def test_running_main_without_arguments_starts_dashboard(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    from unittest.mock import patch

    monkeypatch.setattr(sys, "argv", ["src.main"])
    with (
        patch("src.main.load_dashboard_data") as load_trips,
        patch("src.app.crash_overlay.load_crashes") as load_crashes,
        patch("src.app.dashboard.create_app") as create_app,
    ):
        main()
    load_trips.assert_called_once_with(Path("data/dashboard.parquet"))
    load_crashes.assert_called_once_with(Path("data/crashes.parquet"))
    create_app.assert_called_once_with(load_trips.return_value, load_crashes.return_value)
    create_app.return_value.run.assert_called_once_with(host="127.0.0.1", port=8050, debug=False)


@pytest.mark.parametrize(
    ("command", "expected_help"),
    [
        (["-m", "src.main"], "prepare"),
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
