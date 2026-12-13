"""Retrieve a published NYC Citi Bike archive without substituting other data."""

import argparse
import logging
from dataclasses import dataclass
from datetime import date
from hashlib import file_digest, sha256
from os import fstat
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import BadZipFile, ZipFile

from ..periods import DEFAULT_END_MONTH, months_ending

_ARCHIVE_BASE_URL = "https://s3.amazonaws.com/tripdata"
_CHUNK_BYTES = 1024 * 1024
_TIMEOUT_SECONDS = 60


@dataclass(frozen=True)
class DownloadedArchive:
    month: str
    path: Path
    url: str
    sha256: str
    size_bytes: int


def _validate_zip(path: Path, filename: str) -> None:
    try:
        with ZipFile(path) as archive:
            if not any(
                not member.is_dir() and member.filename.lower().endswith(".csv")
                for member in archive.infolist()
            ):
                raise BadZipFile("archive contains no CSV files")
    except BadZipFile as error:
        raise ValueError(f"{filename} is not a valid trip archive: {error}") from error


def _download_zip(url: str, output_path: Path) -> tuple[str, int]:
    digest = sha256()
    size_bytes = 0
    with output_path.open("wb") as output, urlopen(url, timeout=_TIMEOUT_SECONDS) as response:
        if response.status != 200:
            raise OSError(f"{url} returned HTTP {response.status}, expected 200")
        content_length = response.headers.get("Content-Length")
        while chunk := response.read(_CHUNK_BYTES):
            output.write(chunk)
            digest.update(chunk)
            size_bytes += len(chunk)
    if content_length is not None and size_bytes != int(content_length):
        raise OSError(f"{url} returned {size_bytes} bytes, expected {content_length}")
    return digest.hexdigest(), size_bytes


def download_archive(month: str, cache_dir: Path) -> DownloadedArchive:
    """Return one complete official archive, reusing a structurally valid cache."""
    path = archive_path(month, cache_dir)
    url = f"{_ARCHIVE_BASE_URL}/{path.name}"
    cache_dir.mkdir(parents=True, exist_ok=True)
    if path.exists():
        return local_archive(month, cache_dir)

    with TemporaryDirectory(dir=cache_dir, prefix=f".{path.name}.") as temporary_dir:
        temporary_path = Path(temporary_dir) / path.name
        digest, size_bytes = _download_zip(url, temporary_path)
        _validate_zip(temporary_path, path.name)
        temporary_path.replace(path)

    return DownloadedArchive(month, path, url, digest, size_bytes)


def archive_path(month: str, cache_dir: Path) -> Path:
    date.fromisoformat(f"{month}-01")
    return cache_dir / f"{month.replace('-', '')}-citibike-tripdata.zip"


def local_archive(month: str, cache_dir: Path) -> DownloadedArchive:
    path = archive_path(month, cache_dir)
    if not path.is_file():
        raise FileNotFoundError(f"Missing archive: {path}. Run the download script first.")
    _validate_zip(path, path.name)
    with path.open("rb") as source:
        size_bytes = fstat(source.fileno()).st_size
        digest = file_digest(source, "sha256").hexdigest()
    return DownloadedArchive(month, path, f"{_ARCHIVE_BASE_URL}/{path.name}", digest, size_bytes)


def download_window(end_month: str, cache_dir: Path) -> None:
    for month in months_ending(end_month):
        archive = download_archive(month, cache_dir)
        logging.info("%s: %s bytes, SHA-256 %s", archive.url, archive.size_bytes, archive.sha256)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--end-month", default=DEFAULT_END_MONTH)
    parser.add_argument("--data-dir", type=Path, required=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    try:
        download_window(args.end_month, args.data_dir / "trips")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Download failed: {exc}\n")


if __name__ == "__main__":
    main()
