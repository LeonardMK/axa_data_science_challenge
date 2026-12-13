import csv
import io
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

import polars as pl

from axa_data_science_challenge.periods import DEFAULT_END_MONTH, months_ending
from axa_data_science_challenge.trips.download import download_archive
from axa_data_science_challenge.trips.ingest import (
    run_import,
    validate_ride_ids,
    verify_parquet,
)
from axa_data_science_challenge.trips.schema import SOURCE_COLUMNS, TRIP_SCHEMA


class ImportTest(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.data = Path(temporary.name)
        self.cache = self.data / "trips"
        self.cache.mkdir()
        self.months = months_ending(DEFAULT_END_MONTH)

    def write_archive(self, month, ride_ids, *, trip_month=None, started_at=None, ended_at=None):
        trip_month = month if trip_month is None else trip_month
        started_at = f"{trip_month}-01 08:15:00" if started_at is None else started_at
        ended_at = f"{trip_month}-01 08:22:00" if ended_at is None else ended_at
        archive_name = f"{month.replace('-', '')}-citibike-tripdata.zip"
        with ZipFile(self.cache / archive_name, "w") as archive:
            for index, ride_id in enumerate(ride_ids, start=1):
                csv_data = io.StringIO(newline="")
                csv.writer(csv_data).writerows([
                    SOURCE_COLUMNS,
                    [
                        ride_id, "electric_bike", started_at,
                        ended_at, "Example, Inc.", "001.20",
                        "", "", 40.7, -74, "", "", "member",
                    ],
                ])
                archive.writestr(f"trips_{index}.csv", csv_data.getvalue())

    def test_imports_twelve_months_and_all_csv_members(self):
        self.assertEqual(len(self.months), 12)
        self.assertEqual(self.months[0], "2025-05")
        self.assertEqual(self.months[-1], "2026-04")
        for month in self.months:
            self.write_archive(month, [f"{month}-first", f"{month}-second"])

        with patch("axa_data_science_challenge.trips.download.urlopen") as network:
            output = run_import(DEFAULT_END_MONTH, self.data)
        network.assert_not_called()

        trips = pl.read_parquet(output)
        self.assertEqual(output, self.data / "trips.parquet")
        self.assertEqual(trips.schema, TRIP_SCHEMA)
        months = trips.group_by("source_month").len().sort("source_month").rows()
        self.assertEqual(months, [(month, 2) for month in self.months])
        trip = trips.select("start_station_id", "end_station_id", "end_lat").row(0)
        self.assertEqual(trip, ("001.20", None, None))
        outputs = {path.name for path in self.data.iterdir() if path.is_file()}
        self.assertEqual(outputs, {".trips.lock", "trips.parquet"})
        self.assertEqual(list(self.data.glob(".trips-build-*")), [])

    def test_duplicate_does_not_replace_previously_published_parquet(self):
        for month in self.months:
            self.write_archive(month, ["duplicate"])
        previous = self.data / "trips.parquet"
        pl.DataFrame({"ride_id": ["previous"]}).write_parquet(previous, compression="zstd")
        contents = previous.read_bytes()

        with self.assertRaisesRegex(ValueError, "duplicate ride_id"):
            run_import(DEFAULT_END_MONTH, self.data)

        self.assertEqual(previous.read_bytes(), contents)
        self.assertEqual(list(self.data.glob(".trips-build-*")), [])

    def test_rounding_difference_prefers_the_start_month_archive(self):
        for month in self.months:
            self.write_archive(month, [month])
        with ZipFile(self.cache / "202505-citibike-tripdata.zip") as source:
            first_ride = source.read("trips_1.csv")
        with ZipFile(self.cache / "202506-citibike-tripdata.zip", "a") as next_month:
            next_month.writestr("overlap.csv", first_ride.replace(b"40.7", b"40.70000000000001"))

        output = run_import(DEFAULT_END_MONTH, self.data)

        trips = pl.read_parquet(output)
        self.assertEqual(trips.height, 12)
        source_month = trips.filter(pl.col("ride_id") == "2025-05")["source_month"].item()
        self.assertEqual(source_month, "2025-05")

    def test_numeric_station_id_variants_only_apply_to_duplicate_rides(self):
        for month in self.months:
            self.write_archive(month, [month])
        with ZipFile(self.cache / "202505-citibike-tripdata.zip") as source:
            first_ride = source.read("trips_1.csv")
        with ZipFile(self.cache / "202506-citibike-tripdata.zip", "a") as next_month:
            next_month.writestr("overlap.csv", first_ride.replace(b"001.20", b"001.2"))
        output = run_import(DEFAULT_END_MONTH, self.data)
        trip = pl.read_parquet(output).filter(pl.col("ride_id") == "2025-05")
        self.assertEqual(trip.select("start_station_id", "source_month").row(0), ("001.20", "2025-05"))

    def test_different_nonnumeric_station_ids_remain_conflicts(self):
        for month in self.months:
            self.write_archive(month, [month])
        with ZipFile(self.cache / "202505-citibike-tripdata.zip") as source:
            first_ride = source.read("trips_1.csv")
        with ZipFile(self.cache / "202506-citibike-tripdata.zip", "a") as next_month:
            next_month.writestr("overlap.csv", first_ride.replace(b"001.20", b"SYS038"))
        with self.assertRaisesRegex(ValueError, "conflicting duplicate ride_id"):
            run_import(DEFAULT_END_MONTH, self.data)

    def test_parquet_preserves_unique_sorted_source_ride_ids(self):
        for month in self.months:
            self.write_archive(month, [f"{month}-z", f"{month}-a"])
        output = run_import(DEFAULT_END_MONTH, self.data)
        ids = pl.read_parquet(output)["ride_id"].to_list()
        self.assertEqual(ids, [f"{month}-{suffix}" for month in self.months for suffix in ("a", "z")])

    def test_verifier_rejects_invalid_ride_ids_and_row_counts(self):
        for month in self.months:
            self.write_archive(month, [month])
        output = run_import(DEFAULT_END_MONTH, self.data)
        expected = dict.fromkeys(self.months, 1)
        trips = pl.read_parquet(output)

        for ride_id, error in ((self.months[0], "duplicate"), (None, "missing ride_id")):
            with self.subTest(ride_id=ride_id):
                invalid = trips.head(1).with_columns(pl.lit(ride_id, dtype=pl.String).alias("ride_id"))
                pl.concat([invalid, trips]).write_parquet(output, compression="zstd")
                with self.assertRaisesRegex(ValueError, error):
                    verify_parquet(output, expected)

        trips.head(11).write_parquet(output, compression="zstd")
        with self.assertRaisesRegex(ValueError, "Unexpected Parquet row counts"):
            verify_parquet(output, expected)

    def test_verifier_rejects_duplicate_ride_id_across_batches(self):
        ids = pl.Series("ride_id", ["duplicate", "next"])
        with self.assertRaisesRegex(ValueError, "duplicate or unsorted ride IDs"):
            validate_ride_ids(ids, "duplicate")

    def test_station_id_conflict_keeps_previous_parquet(self):
        for month in self.months:
            self.write_archive(month, [month])
        with ZipFile(self.cache / "202505-citibike-tripdata.zip") as source:
            first_ride = source.read("trips_1.csv")
        with ZipFile(self.cache / "202506-citibike-tripdata.zip", "a") as next_month:
            next_month.writestr("overlap.csv", first_ride.replace(b"001.20", b"001.21"))
        previous = self.data / "trips.parquet"
        pl.DataFrame({"ride_id": ["previous"]}).write_parquet(previous, compression="zstd")
        contents = previous.read_bytes()
        with self.assertRaisesRegex(ValueError, "conflicting duplicate ride_id"):
            run_import(DEFAULT_END_MONTH, self.data)
        self.assertEqual(previous.read_bytes(), contents)

    def test_cross_archive_duplicate_without_start_month_copy_blocks_publication(self):
        for month in self.months:
            self.write_archive(month, [month])
        self.write_archive(self.months[1], [self.months[1], "duplicate"], trip_month=self.months[0])
        with ZipFile(self.cache / "202506-citibike-tripdata.zip") as source:
            overlap = source.read("trips_2.csv")
        with ZipFile(self.cache / "202507-citibike-tripdata.zip", "a") as later_month:
            later_month.writestr("overlap.csv", overlap)

        with self.assertRaisesRegex(ValueError, "absent from its start-month archive"):
            run_import(DEFAULT_END_MONTH, self.data)

    def test_missing_month_stops_import(self):
        for month in self.months[:-1]:
            self.write_archive(month, [month])

        with patch("axa_data_science_challenge.trips.download.urlopen", side_effect=AssertionError("unexpected network request")) as network:
            with self.assertRaisesRegex(FileNotFoundError, "202604-citibike-tripdata.zip"):
                run_import(DEFAULT_END_MONTH, self.data)

        network.assert_not_called()
        self.assertFalse((self.data / "trips.parquet").exists())

    def test_invalid_cached_archive_stops_without_an_alternate_download(self):
        invalid_month = self.months[0]
        (self.cache / f"{invalid_month.replace('-', '')}-citibike-tripdata.zip").write_bytes(
            b"truncated archive"
        )
        for month in self.months[1:]:
            self.write_archive(month, [month])

        with patch("axa_data_science_challenge.trips.download.urlopen") as network:
            with self.assertRaisesRegex(ValueError, "202505-citibike-tripdata.zip"):
                run_import(DEFAULT_END_MONTH, self.data)

        network.assert_not_called()
        self.assertFalse((self.data / "trips.parquet").exists())

    def test_exports_only_local_ride_starts_within_the_analysis_window(self):
        for month in self.months:
            self.write_archive(month, [month])
        self.write_archive("2025-05", ["first-in-window"], started_at="2025-05-01 00:00:00")
        self.write_archive("2026-04", ["crossing-end"], started_at="2026-04-30 23:59:59", ended_at="2026-05-01 00:04:00")
        for ride_id, started_at, target in (
            ("before-window", "2025-04-30 23:59:59", "202505"),
            ("at-exclusive-end", "2026-05-01 00:00:00", "202604"),
        ):
            self.write_archive("2026-05", [ride_id], started_at=started_at, ended_at="2026-05-01 00:04:00")
            with ZipFile(self.cache / "202605-citibike-tripdata.zip") as source:
                boundary = source.read("trips_1.csv")
            with ZipFile(self.cache / f"{target}-citibike-tripdata.zip", "a") as archive:
                archive.writestr(f"{ride_id}.csv", boundary)

        output = run_import(DEFAULT_END_MONTH, self.data)
        trips = pl.read_parquet(output)
        self.assertEqual(trips["started_at"].min(), "2025-05-01 00:00:00")
        self.assertEqual(trips["started_at"].max(), "2026-04-30 23:59:59")
        self.assertEqual(trips.filter(pl.col("ride_id") == "crossing-end")["ended_at"].item(), "2026-05-01 00:04:00")
        self.assertEqual(trips.height, 12)

    def test_no_trips_started_in_requested_calendar_month_stops_publication(self):
        for month in self.months[1:]:
            self.write_archive(month, [month])
        self.write_archive(self.months[0], [self.months[0]], trip_month=self.months[1])

        with self.assertRaisesRegex(ValueError, r"Citi Bike ride-start month coverage differs. Missing: .*2025-05"):
            run_import(DEFAULT_END_MONTH, self.data)

        self.assertFalse((self.data / "trips.parquet").exists())

    def test_download_publishes_valid_zip_and_checksum(self):
        binary = io.BytesIO()
        with ZipFile(binary, "w") as archive:
            archive.writestr("trips.csv", ",".join(SOURCE_COLUMNS))
        payload = binary.getvalue()

        with patch("axa_data_science_challenge.trips.download.urlopen") as network:
            response = network.return_value.__enter__.return_value
            response.status = 200
            response.headers = {"Content-Length": str(len(payload))}
            response.read.side_effect = [payload, b""]
            downloaded = download_archive(self.months[0], self.cache)

        self.assertEqual(downloaded.path.read_bytes(), payload)
        self.assertEqual(downloaded.sha256, sha256(payload).hexdigest())

    def test_empty_archive_blocks_publication(self):
        for month in self.months[1:]:
            self.write_archive(month, [month])
        with ZipFile(self.cache / "202505-citibike-tripdata.zip", "w") as archive:
            archive.writestr("trips.csv", ",".join(SOURCE_COLUMNS))

        with self.assertRaisesRegex(ValueError, "archive contains no trip rows"):
            run_import(DEFAULT_END_MONTH, self.data)

    def test_malformed_row_blocks_publication_with_its_source_line(self):
        for month in self.months[1:]:
            self.write_archive(month, [month])
        with ZipFile(self.cache / "202505-citibike-tripdata.zip", "w") as archive:
            archive.writestr("trips.csv", ",".join(SOURCE_COLUMNS) + "\nshort-row\n")

        with self.assertRaisesRegex(ValueError, "trips.csv, CSV line 2"):
            run_import(DEFAULT_END_MONTH, self.data)

    def test_month_window_rejects_malformed_and_unsupported_end_dates(self):
        with self.assertRaisesRegex(ValueError, "YYYY-MM"):
            months_ending("2026-2")
        with self.assertRaisesRegex(ValueError, "eleven preceding calendar months"):
            months_ending("0001-11")

    def test_invalid_source_timestamps_block_publication(self):
        invalid_timestamps = {
            "2025-12-01T10:00:00": "expected a local timestamp",
            "2025-12-32 10:00:00": "invalid started_at",
            "2025-12-01 10:00:00+00:00": "unexpected time zone",
        }
        for month in self.months[1:]:
            self.write_archive(month, [month])

        for timestamp, message in invalid_timestamps.items():
            with self.subTest(timestamp=timestamp):
                self.write_archive(self.months[0], [self.months[0]], started_at=timestamp)
                with self.assertRaisesRegex(ValueError, message):
                    run_import(DEFAULT_END_MONTH, self.data)
