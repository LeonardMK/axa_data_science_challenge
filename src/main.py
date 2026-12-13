"""Prepare and serve the local Citi Bike trip explorer."""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from polars.exceptions import PolarsError

from .app.data import load_dashboard_data, prepare_dashboard_data
from .periods import DEFAULT_END_MONTH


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


def main(argv: Sequence[str] | None = None) -> None:
    parser = _build_parser()
    arguments = sys.argv[1:] if argv is None else argv
    args = parser.parse_args(arguments or ["serve"])
    try:
        if args.command == "prepare":
            output = prepare_dashboard_data(
                args.trips, args.output, args.end_month, args.start_month
            )
            print(f"Prepared dashboard data at {output}")
            return

        from .app.crash_overlay import load_crashes
        from .app.dashboard import create_app

        trips = load_dashboard_data(args.data)
        crashes = load_crashes(args.crashes)
        app = create_app(trips, crashes)
        app.run(host=args.host, port=args.port, debug=False)
    except (OSError, RuntimeError, ValueError, PolarsError) as error:
        parser.exit(1, f"Dashboard {args.command} failed: {error}\n")


if __name__ == "__main__":
    main()
