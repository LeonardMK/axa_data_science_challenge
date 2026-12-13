import csv
import hashlib
import json
from datetime import date
from pathlib import Path

import polars as pl
import pytest

from axa_data_science_challenge.crashes.ingest import run_import
from axa_data_science_challenge.crashes.schema import CRASH_SCHEMA, FIELDS, REQUIRED
from axa_data_science_challenge.periods import DEFAULT_END_MONTH, months_ending


def make_snapshot(data_dir: Path, change=None):
    cache = data_dir / "crashes"
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / "snapshot.csv"
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(FIELDS)
        for index, month in enumerate(months_ending(DEFAULT_END_MONTH)):
            year, number = month.split("-")
            row = [""] * len(FIELDS)
            row[0] = f"{year}-{number}-01T00:00:00.000"
            row[1] = "10:15"
            row[10:18] = ["0"] * 8
            row[23] = str(index)
            if change and index == 0:
                change(row)
            writer.writerow(row)
    manifest = {"sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "bytes": path.stat().st_size, "end_month": DEFAULT_END_MONTH, "rows": 12}
    path.with_suffix(".json").write_text(json.dumps(manifest), encoding="utf-8")
    return path


def test_schema_nullable_fields_and_twelve_month_import(tmp_path):
    make_snapshot(tmp_path)
    result = run_import(tmp_path, DEFAULT_END_MONTH)
    crashes = pl.read_parquet(result, glob=False)
    assert result.name == "crashes.parquet"
    assert crashes.schema == CRASH_SCHEMA
    assert crashes.height == 12
    assert crashes["crash_date"][0] == date(2025, 5, 1)
    assert {field for field in FIELDS if crashes[field].null_count() == 0} == REQUIRED


@pytest.mark.parametrize("field", sorted(REQUIRED))
def test_required_field_rejects_missing_value_and_preserves_database(tmp_path, field):
    make_snapshot(tmp_path)
    database = run_import(tmp_path, DEFAULT_END_MONTH)
    previous = database.read_bytes()
    make_snapshot(tmp_path, lambda row: row.__setitem__(FIELDS.index(field), ""))
    with pytest.raises(ValueError, match=f"Missing required field {field}"):
        run_import(tmp_path, DEFAULT_END_MONTH)
    assert database.read_bytes() == previous


def test_snapshot_corruption_is_detected(tmp_path):
    path = make_snapshot(tmp_path)
    with path.open("a", encoding="utf-8") as output:
        output.write("corrupt")
    with pytest.raises(ValueError, match="manifest"):
        run_import(tmp_path, DEFAULT_END_MONTH)
    assert not (tmp_path / "crashes.parquet").exists()


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ("invalid_header\n", "Unexpected crash CSV header"),
        (",".join(FIELDS) + "\nshort,row\n", "CSV line 2"),
    ],
)
def test_offline_import_rejects_malformed_snapshot(tmp_path, payload, message):
    path = make_snapshot(tmp_path)
    path.write_text(payload, encoding="utf-8")
    manifest_path = path.with_suffix(".json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest.update(sha256=hashlib.sha256(path.read_bytes()).hexdigest(), bytes=path.stat().st_size)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        run_import(tmp_path, DEFAULT_END_MONTH)


def test_duplicate_collision_id_fails(tmp_path):
    make_snapshot(tmp_path, lambda row: row.__setitem__(23, "1"))
    with pytest.raises(ValueError, match="Duplicate collision_id"):
        run_import(tmp_path, DEFAULT_END_MONTH)


def test_download_records_snapshot_metadata(tmp_path, monkeypatch):
    import io

    from axa_data_science_challenge.crashes import download

    stream = io.StringIO(newline="")
    csv.writer(stream).writerow(FIELDS)
    payload = stream.getvalue().encode("utf-8")

    class Response(io.BytesIO):
        status = 200
        headers = {"Content-Length": str(len(payload))}

    monkeypatch.setattr(download, "urlopen", lambda url, timeout: Response(payload))
    path = download.download_snapshot(tmp_path)
    manifest = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    assert path.read_bytes() == payload
    assert manifest["sha256"] == hashlib.sha256(payload).hexdigest()
    assert manifest["bytes"] == len(payload)


def test_download_rejects_truncated_file_without_replacing_snapshot(tmp_path, monkeypatch):
    import io

    from axa_data_science_challenge.crashes import download

    previous = make_snapshot(tmp_path)
    contents = previous.read_bytes()

    class Response(io.BytesIO):
        status = 200
        headers = {"Content-Length": "20"}

    monkeypatch.setattr(download, "urlopen", lambda url, timeout: Response(b"incomplete"))
    with pytest.raises(ValueError, match="Incomplete download"):
        download.download_snapshot(tmp_path)
    assert previous.read_bytes() == contents


def test_download_rejects_embedded_server_error(tmp_path, monkeypatch):
    import io

    from axa_data_science_challenge.crashes import download

    previous = make_snapshot(tmp_path)
    contents = previous.read_bytes()
    stream = io.StringIO(newline="")
    csv.writer(stream).writerow(FIELDS)
    payload = (stream.getvalue() + '{\n  "error": true\n}\n').encode("utf-8")

    class Response(io.BytesIO):
        status = 200
        headers = {}

    monkeypatch.setattr(download, "urlopen", lambda url, timeout: Response(payload))
    with pytest.raises(ValueError, match="Invalid crash CSV"):
        download.download_snapshot(tmp_path)
    assert previous.read_bytes() == contents


def test_download_requests_only_the_selected_period():
    from urllib.parse import parse_qs, urlparse

    from axa_data_science_challenge.crashes.download import snapshot_url

    query = parse_qs(urlparse(snapshot_url(DEFAULT_END_MONTH)).query)
    assert query["$where"] == ["crash_date >= '2025-05-01T00:00:00' AND crash_date < '2026-05-01T00:00:00'"]
    assert "$limit" in query


def test_rejects_snapshot_for_a_different_period(tmp_path):
    make_snapshot(tmp_path)
    with pytest.raises(ValueError, match="period"):
        run_import(tmp_path, "2026-03")


@pytest.mark.parametrize("outside", ["2025-04-30T00:00:00.000", "2026-05-01T00:00:00.000"])
def test_rejects_rows_outside_requested_period(tmp_path, outside):
    make_snapshot(tmp_path, lambda row: row.__setitem__(0, outside))
    with pytest.raises(ValueError, match="outside the requested period"):
        run_import(tmp_path, DEFAULT_END_MONTH)


def test_names_missing_nypd_month(tmp_path):
    make_snapshot(tmp_path, lambda row: row.__setitem__(0, "2025-06-01T00:00:00.000"))
    with pytest.raises(ValueError, match="NYPD snapshot is missing requested months: 2025-05"):
        run_import(tmp_path, DEFAULT_END_MONTH)


def test_download_rejects_api_limit(tmp_path, monkeypatch):
    import io

    from axa_data_science_challenge.crashes import download

    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(FIELDS)
    writer.writerow(["value"] * len(FIELDS))
    payload = stream.getvalue().encode("utf-8")

    class Response(io.BytesIO):
        status = 200
        headers = {}

    monkeypatch.setattr(download, "MAX_ROWS", 1)
    monkeypatch.setattr(download, "urlopen", lambda url, timeout: Response(payload))
    with pytest.raises(ValueError, match="row limit"):
        download.download_snapshot(tmp_path)


def test_preserves_text_fields_and_multiline_location(tmp_path):
    def add_source_values(row):
        row[3:7] = ["00123", "40.718", "-73.983", "\n,  \n(40.718, -73.983)"]
        row[23] = "0001"

    make_snapshot(tmp_path, add_source_values)
    output = run_import(tmp_path, DEFAULT_END_MONTH)
    crashes = pl.read_parquet(output, glob=False)
    assert crashes.select("zip_code", "latitude", "longitude", "location", "collision_id").row(0) == (
        "00123", 40.718, -73.983, "\n,  \n(40.718, -73.983)", "0001"
    )


def test_rejects_snapshot_row_count_mismatch(tmp_path):
    manifest_path = make_snapshot(tmp_path).with_suffix(".json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["rows"] += 1
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="row count"):
        run_import(tmp_path, DEFAULT_END_MONTH)


def test_failed_parquet_readback_preserves_previous_output(tmp_path, monkeypatch):
    from axa_data_science_challenge.crashes import ingest

    make_snapshot(tmp_path)
    result = run_import(tmp_path, DEFAULT_END_MONTH)
    read_parquet = pl.read_parquet

    def read_incomplete(path, **options):
        return read_parquet(path, **options).head(11)

    previous = result.read_bytes()
    monkeypatch.setattr(ingest.pl, "read_parquet", read_incomplete)
    with pytest.raises(ValueError, match="Staged Parquet"):
        run_import(tmp_path, DEFAULT_END_MONTH)
    assert result.read_bytes() == previous
