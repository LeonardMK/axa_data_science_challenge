"""Download a fresh official NYPD collision snapshot."""

import argparse
import csv
import hashlib
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from .schema import SOURCE_COLUMNS

URL = "https://data.cityofnewyork.us/api/v3/views/h9gi-nx95/export.csv?accessType=DOWNLOAD"
CHUNK_BYTES = 1024 * 1024
TIMEOUT_SECONDS = 120


def download_snapshot(data_dir: Path) -> Path:
    cache = data_dir / "crashes"
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / "snapshot.csv"
    with TemporaryDirectory(prefix=".download-", dir=cache) as temporary:
        path = Path(temporary) / target.name
        digest = hashlib.sha256()
        size = 0
        with urlopen(URL, timeout=TIMEOUT_SECONDS) as response, path.open("wb") as output:
            if response.status != 200:
                raise OSError(f"Unexpected HTTP status: {response.status}")
            expected = response.headers.get("Content-Length")
            while chunk := response.read(CHUNK_BYTES):
                output.write(chunk)
                digest.update(chunk)
                size += len(chunk)
        if expected is not None and size != int(expected):
            raise ValueError(f"Incomplete download: {size} of {expected} bytes")
        with path.open(encoding="utf-8-sig", newline="") as source:
            reader = csv.reader(source, strict=True)
            if tuple(next(reader)) != SOURCE_COLUMNS:
                raise ValueError("Unexpected crash CSV header")
            for row in reader:
                if len(row) != len(SOURCE_COLUMNS):
                    raise ValueError(f"Invalid crash CSV at line {reader.line_num}")
        manifest = {"url": URL, "retrieved_at": datetime.now(timezone.utc).isoformat(),
                    "bytes": size, "sha256": digest.hexdigest()}
        path.replace(target)
        (cache / "snapshot.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    logging.info("Downloaded %s bytes, SHA-256 %s", size, digest.hexdigest())
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    download_snapshot(args.data_dir)


if __name__ == "__main__":
    main()
