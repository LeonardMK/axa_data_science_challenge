import subprocess
import sys

import pytest

from axa_data_science_challenge import application_name


def test_application_name():
    assert application_name() == "Citi Bike"


@pytest.mark.parametrize(
    ("module", "command", "expected_help"),
    [
        ("", [], "prepare"),
        ("", ["serve"], "--data"),
        (".trips.download", [], "--data-dir"),
        (".trips.ingest", [], "--data-dir"),
        (".crashes.download", [], "--data-dir"),
        (".crashes.ingest", [], "--data-dir"),
        (".operating_reports", [], "--data-dir"),
    ],
)
def test_installed_module_entry_points(tmp_path, module, command, expected_help):
    result = subprocess.run(
        [sys.executable, "-m", f"axa_data_science_challenge{module}", *command, "--help"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    assert expected_help in result.stdout
