import csv
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from citibike.period import months_ending
from crashes.ingest import run_import
from crashes.schema import FIELDS, REQUIRED


def make_snapshot(data_dir: Path, change=None):
    cache = data_dir / "crashes"
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / "snapshot.csv"
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(FIELDS)
        for index, month in enumerate(months_ending("2026-11")):
            year, number = month.split("-")
            row = [""] * len(FIELDS)
            row[0] = f"{year}-{number}-01T00:00:00.000"
            row[1] = "10:15"
            row[10:18] = ["0"] * 8
            row[23] = str(index)
            if change and index == 0:
                change(row)
            writer.writerow(row)
    manifest = {"sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "bytes": path.stat().st_size, "end_month": "2026-11"}
    path.with_suffix(".json").write_text(json.dumps(manifest), encoding="utf-8")
    return path


def test_schema_nullable_fields_and_twelve_month_import(tmp_path):
    make_snapshot(tmp_path)
    result = run_import(tmp_path, "2026-11")
    with closing(sqlite3.connect(result)) as connection:
        columns = connection.execute("PRAGMA table_info(crashes)").fetchall()
        assert len(columns) == 29
        assert {column[1] for column in columns if column[3]} == REQUIRED
        assert connection.execute("SELECT count(*) FROM crashes").fetchone() == (12,)
        assert connection.execute("SELECT borough, crash_date FROM crashes ORDER BY crash_date LIMIT 1").fetchone() == (None, "2025-12-01")
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)


@pytest.mark.parametrize("field", sorted(REQUIRED))
def test_required_field_rejects_missing_value_and_preserves_database(tmp_path, field):
    make_snapshot(tmp_path)
    database = run_import(tmp_path, "2026-11")
    previous = database.read_bytes()
    make_snapshot(tmp_path, lambda row: row.__setitem__(FIELDS.index(field), ""))
    with pytest.raises(ValueError):
        run_import(tmp_path, "2026-11")
    assert database.read_bytes() == previous


def test_snapshot_corruption_is_detected(tmp_path):
    path = make_snapshot(tmp_path)
    with path.open("a", encoding="utf-8") as output:
        output.write("corrupt")
    with pytest.raises(ValueError, match="manifest"):
        run_import(tmp_path, "2026-11")
    assert not (tmp_path / "crashes.sqlite").exists()


def test_duplicate_collision_id_fails(tmp_path):
    make_snapshot(tmp_path, lambda row: row.__setitem__(23, "1"))
    with pytest.raises(ValueError, match="UNIQUE"):
        run_import(tmp_path, "2026-11")


def test_download_records_snapshot_metadata(tmp_path, monkeypatch):
    import io

    from crashes import download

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

    from crashes import download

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

    from crashes import download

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

    from crashes.download import snapshot_url

    query = parse_qs(urlparse(snapshot_url("2026-11")).query)
    assert query["$where"] == ["crash_date >= '2025-12-01T00:00:00' AND crash_date < '2026-12-01T00:00:00'"]
    assert "$limit" in query


def test_rejects_snapshot_for_a_different_period(tmp_path):
    make_snapshot(tmp_path)
    with pytest.raises(ValueError, match="period"):
        run_import(tmp_path, "2026-10")


def test_rejects_rows_outside_requested_period(tmp_path):
    make_snapshot(tmp_path, lambda row: row.__setitem__(0, "2025-11-30T00:00:00.000"))
    with pytest.raises(ValueError, match="outside the requested period"):
        run_import(tmp_path, "2026-11")


def test_download_rejects_api_limit(tmp_path, monkeypatch):
    import io

    from crashes import download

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
