"""Prepare and serve the local Citi Bike trip explorer."""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

import polars as pl
from polars.exceptions import PolarsError

from ..periods import DEFAULT_END_MONTH
from .data import DASHBOARD_SCHEMA, prepare_dashboard_data

ENDPOINT_DASHBOARD_SCHEMA = {
    **DASHBOARD_SCHEMA,
    "endpoint": pl.String,
    "end_month": pl.String,
    "end_hour": pl.UInt8,
}


def load_dashboard_data(path: Path) -> pl.DataFrame:
    rebuild = "Run the dashboard 'prepare' command to rebuild the aggregates."
    try:
        data = pl.read_parquet(
            path, use_pyarrow=False, glob=False, hive_partitioning=False
        )
    except (OSError, PolarsError) as error:
        raise ValueError(f"Cannot read dashboard data {path}. {rebuild}") from error
    if dict(data.schema) == ENDPOINT_DASHBOARD_SCHEMA:
        data = data.filter(pl.col("endpoint") == "start").select(*DASHBOARD_SCHEMA)
    if dict(data.schema) != DASHBOARD_SCHEMA or data.is_empty():
        raise ValueError(f"Dashboard data {path} is empty or incompatible. {rebuild}")
    return data


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m src.main", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser(
        "prepare",
        help="Build dashboard aggregates from the Citi Bike trip Parquet file.",
    )
    prepare.add_argument(
        "--trips", type=Path, required=True, help="Citi Bike trip Parquet file"
    )
    prepare.add_argument(
        "--output", type=Path, required=True, help="dashboard Parquet output"
    )
    prepare.add_argument(
        "--start-month", metavar="YYYY-MM", help="first month (inclusive)"
    )
    prepare.add_argument(
        "--end-month",
        default=DEFAULT_END_MONTH,
        metavar="YYYY-MM",
        help="last month (inclusive)",
    )
    serve = commands.add_parser("serve", help="Start the interactive dashboard (default command).")
    serve.add_argument(
        "--data", type=Path, default=Path("data/dashboard.parquet"),
        help="prepared dashboard Parquet file (default: %(default)s)",
    )
    serve.add_argument(
        "--crashes",
        type=Path,
        default=Path("data/crashes.parquet"),
        help="NYPD collision Parquet file covering the dashboard months (default: %(default)s)",
    )
    serve.add_argument(
        "--host", default="127.0.0.1", help="listen address (default: %(default)s)"
    )
    serve.add_argument(
        "--port", type=int, default=8050, help="listen port (default: %(default)s)"
    )
    return parser


def _run_command(args: argparse.Namespace) -> None:
    if args.command == "prepare":
        output = prepare_dashboard_data(
            args.trips, args.output, args.end_month, args.start_month
        )
        print(f"Prepared dashboard data at {output}")
        return
    _serve(args.data, args.host, args.port, args.crashes)


def _serve(path: Path, host: str, port: int, crashes: Path) -> None:
    from .crash_overlay import load_crashes
    from .dashboard import create_app

    trips = load_dashboard_data(path)
    app = create_app(trips, load_crashes(crashes))
    app.run(host=host, port=port, debug=False)


def main(argv: Sequence[str] | None = None) -> None:
    parser = _build_parser()
    arguments = sys.argv[1:] if argv is None else argv
    args = parser.parse_args(arguments or ["serve"])
    try:
        _run_command(args)
    except (OSError, RuntimeError, ValueError, PolarsError) as error:
        parser.exit(1, f"Dashboard {args.command} failed: {error}\n")
