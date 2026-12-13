"""Retrieve a published NYC Citi Bike archive without substituting other data."""

from dataclasses import dataclass
from datetime import date
from hashlib import file_digest, sha256
from os import fstat
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import BadZipFile, ZipFile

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
    date.fromisoformat(f"{month}-01")
    filename = f"{month.replace('-', '')}-citibike-tripdata.zip"
    url = f"{_ARCHIVE_BASE_URL}/{filename}"
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / filename

    if path.exists():
        _validate_zip(path, filename)
        with path.open("rb") as source:
            size_bytes = fstat(source.fileno()).st_size
            digest = file_digest(source, "sha256").hexdigest()
        return DownloadedArchive(month, path, url, digest, size_bytes)

    with TemporaryDirectory(dir=cache_dir, prefix=f".{filename}.") as temporary_dir:
        temporary_path = Path(temporary_dir) / filename
        digest, size_bytes = _download_zip(url, temporary_path)
        _validate_zip(temporary_path, filename)
        temporary_path.replace(path)

    return DownloadedArchive(month, path, url, digest, size_bytes)
