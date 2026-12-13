"""Download a fresh official NYPD collision snapshot."""

import argparse
import csv
import hashlib
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode
from urllib.request import urlopen

from citibike.period import DEFAULT_END_MONTH, months_ending

from .schema import FIELDS

URL = "https://data.cityofnewyork.us/resource/h9gi-nx95.csv"
MAX_ROWS = 1000000
CHUNK_BYTES = 1024 * 1024
TIMEOUT_SECONDS = 120


def snapshot_url(end_month: str) -> str:
    months = months_ending(end_month)
    year, month = map(int, end_month.split("-"))
    next_month = f"{year + (month == 12):04d}-{month % 12 + 1:02d}-01"
    query = {
        "$where": f"crash_date >= '{months[0]}-01T00:00:00' AND crash_date < '{next_month}T00:00:00'",
        "$limit": str(MAX_ROWS),
        "$order": "crash_date,collision_id",
    }
    return f"{URL}?{urlencode(query)}"


def _fetch_snapshot(url: str, path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with urlopen(url, timeout=TIMEOUT_SECONDS) as response, path.open("wb") as output:
        if response.status != 200:
            raise OSError(f"Unexpected HTTP status: {response.status}")
        expected = response.headers.get("Content-Length")
        while chunk := response.read(CHUNK_BYTES):
            output.write(chunk)
            digest.update(chunk)
            size += len(chunk)
    if expected is not None and size != int(expected):
        raise ValueError(f"Incomplete download: {size} of {expected} bytes")
    return digest.hexdigest(), size


def _count_snapshot_rows(path: Path) -> int:
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source, strict=True)
        if tuple(next(reader)) != FIELDS:
            raise ValueError("Unexpected crash CSV header")
        rows = 0
        for row in reader:
            if len(row) != len(FIELDS):
                raise ValueError(f"Invalid crash CSV at line {reader.line_num}")
            rows += 1
        if rows >= MAX_ROWS:
            raise ValueError("Snapshot may be truncated by the API row limit")
    return rows


def download_snapshot(data_dir: Path, end_month: str = DEFAULT_END_MONTH) -> Path:
    url = snapshot_url(end_month)
    cache = data_dir / "crashes"
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / "snapshot.csv"
    with TemporaryDirectory(prefix=".download-", dir=cache) as temporary:
        path = Path(temporary) / target.name
        digest, size = _fetch_snapshot(url, path)
        rows = _count_snapshot_rows(path)
        manifest = {
            "url": url,
            "retrieved_at": datetime.now(timezone.utc).isoformat(),
            "bytes": size,
            "sha256": digest,
            "end_month": end_month,
            "rows": rows,
        }
        path.replace(target)
        (cache / "snapshot.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    logging.info("Downloaded %s bytes, SHA-256 %s", size, digest)
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--end-month", default=DEFAULT_END_MONTH)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    download_snapshot(args.data_dir, args.end_month)


if __name__ == "__main__":
    main()
