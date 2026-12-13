"""Exclusive filesystem lock for Parquet imports."""

import fcntl
from pathlib import Path
from typing import IO


def acquire_import_lock(lock: IO[str], data_dir: Path) -> None:
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        raise RuntimeError(f"An import is already running in {data_dir}.") from exc
