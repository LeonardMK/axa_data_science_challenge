import csv
import io
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from citibike.download import download_archive
from citibike.ingest import run_import
from citibike.load import SOURCE_COLUMNS
from citibike.period import DEFAULT_END_MONTH, months_ending


class ImportTest(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.data = Path(temporary.name)
        self.cache = self.data / "trips"
        self.cache.mkdir()
        self.months = months_ending(DEFAULT_END_MONTH)

    def write_archive(self, month, ride_ids, *, trip_month=None, started_at=None):
        trip_month = month if trip_month is None else trip_month
        started_at = f"{trip_month}-01 08:15:00" if started_at is None else started_at
        archive_name = f"{month.replace('-', '')}-citibike-tripdata.zip"
        with ZipFile(self.cache / archive_name, "w") as archive:
            for index, ride_id in enumerate(ride_ids, start=1):
                csv_data = io.StringIO(newline="")
                csv.writer(csv_data).writerows([
                    SOURCE_COLUMNS,
                    [
                        ride_id, "electric_bike", started_at,
                        f"{month}-01 08:22:00", "Example, Inc.", "001.20",
                        "", "", 40.7, -74, "", "", "member",
                    ],
                ])
                archive.writestr(f"trips_{index}.csv", csv_data.getvalue())

    def test_imports_twelve_months_and_all_csv_members(self):
        self.assertEqual(len(self.months), 12)
        self.assertEqual(self.months[0], "2025-12")
        self.assertEqual(self.months[-1], "2026-11")
        for month in self.months:
            self.write_archive(month, [f"{month}-first", f"{month}-second"])

        with patch("citibike.download.urlopen") as network:
            database = run_import(DEFAULT_END_MONTH, self.data)
        network.assert_not_called()

        with closing(sqlite3.connect(database)) as connection:
            columns = connection.execute("PRAGMA table_info(trips)").fetchall()
            self.assertEqual([column[1] for column in columns if column[5]], ["ride_id"])
            months = connection.execute(
                "SELECT source_month, count(*) FROM trips GROUP BY source_month ORDER BY source_month"
            ).fetchall()
            self.assertEqual(months, [(month, 2) for month in self.months])
            trip = connection.execute(
                "SELECT start_station_id, end_station_id, end_lat FROM trips LIMIT 1"
            ).fetchone()
            self.assertEqual(trip, ("001.20", None, None))
            self.assertEqual(connection.execute("PRAGMA quick_check").fetchone(), ("ok",))

    def test_duplicate_does_not_replace_previously_published_database(self):
        for month in self.months:
            self.write_archive(month, ["duplicate"])
        previous = self.data / "trips.sqlite"
        with closing(sqlite3.connect(previous)) as connection, connection:
            connection.execute("CREATE TABLE previous_build (value TEXT)")
        contents = previous.read_bytes()

        with self.assertRaisesRegex(ValueError, "duplicate ride_id"):
            run_import(DEFAULT_END_MONTH, self.data)

        self.assertEqual(previous.read_bytes(), contents)
        self.assertEqual(list(self.data.glob(".trips-build-*")), [])

    def test_rounding_difference_prefers_the_start_month_archive(self):
        for month in self.months:
            self.write_archive(month, [month])
        with ZipFile(self.cache / "202512-citibike-tripdata.zip") as source:
            first_ride = source.read("trips_1.csv")
        with ZipFile(self.cache / "202601-citibike-tripdata.zip", "a") as next_month:
            next_month.writestr("overlap.csv", first_ride.replace(b"40.7", b"40.70000000000001"))

        database = run_import(DEFAULT_END_MONTH, self.data)

        with closing(sqlite3.connect(database)) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM trips").fetchone(), (12,))
            source_month = connection.execute(
                "SELECT source_month FROM trips WHERE ride_id = '2025-12'"
            ).fetchone()
            self.assertEqual(source_month, ("2025-12",))

    def test_numeric_station_id_variants_only_apply_to_duplicate_rides(self):
        for month in self.months:
            self.write_archive(month, [month])
        with ZipFile(self.cache / "202512-citibike-tripdata.zip") as source:
            first_ride = source.read("trips_1.csv")
        with ZipFile(self.cache / "202601-citibike-tripdata.zip", "a") as next_month:
            next_month.writestr("overlap.csv", first_ride.replace(b"001.20", b"001.2"))
        database = run_import(DEFAULT_END_MONTH, self.data)
        with closing(sqlite3.connect(database)) as connection:
            stored = connection.execute(
                "SELECT start_station_id, source_month FROM trips WHERE ride_id = '2025-12'"
            ).fetchone()
            self.assertEqual(stored, ("001.20", "2025-12"))

    def test_different_nonnumeric_station_ids_remain_conflicts(self):
        for month in self.months:
            self.write_archive(month, [month])
        with ZipFile(self.cache / "202512-citibike-tripdata.zip") as source:
            first_ride = source.read("trips_1.csv")
        with ZipFile(self.cache / "202601-citibike-tripdata.zip", "a") as next_month:
            next_month.writestr("overlap.csv", first_ride.replace(b"001.20", b"SYS038"))
        with self.assertRaisesRegex(ValueError, "conflicting duplicate ride_id"):
            run_import(DEFAULT_END_MONTH, self.data)

    def test_sorted_insert_keeps_source_id_and_rejects_duplicate_primary_key(self):
        for month in self.months:
            self.write_archive(month, [f"{month}-z", f"{month}-a"])
        database = run_import(DEFAULT_END_MONTH, self.data)
        with closing(sqlite3.connect(database)) as connection:
            insertion_order = [row[0] for row in connection.execute("SELECT ride_id FROM trips ORDER BY rowid")]
            self.assertEqual(insertion_order, sorted(insertion_order))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("INSERT INTO trips SELECT * FROM trips LIMIT 1")

    def test_station_id_conflict_keeps_previous_database(self):
        for month in self.months:
            self.write_archive(month, [month])
        with ZipFile(self.cache / "202512-citibike-tripdata.zip") as source:
            first_ride = source.read("trips_1.csv")
        with ZipFile(self.cache / "202601-citibike-tripdata.zip", "a") as next_month:
            next_month.writestr("overlap.csv", first_ride.replace(b"001.20", b"001.21"))
        previous = self.data / "trips.sqlite"
        with closing(sqlite3.connect(previous)) as connection, connection:
            connection.execute("CREATE TABLE previous_build (value TEXT)")
        contents = previous.read_bytes()
        with self.assertRaisesRegex(ValueError, "conflicting duplicate ride_id"):
            run_import(DEFAULT_END_MONTH, self.data)
        self.assertEqual(previous.read_bytes(), contents)

    def test_cross_archive_duplicate_without_start_month_copy_blocks_publication(self):
        for month in self.months:
            self.write_archive(month, [month])
        self.write_archive(self.months[1], [self.months[1], "duplicate"], trip_month=self.months[0])
        with ZipFile(self.cache / "202601-citibike-tripdata.zip") as source:
            overlap = source.read("trips_2.csv")
        with ZipFile(self.cache / "202602-citibike-tripdata.zip", "a") as later_month:
            later_month.writestr("overlap.csv", overlap)

        with self.assertRaisesRegex(ValueError, "absent from its start-month archive"):
            run_import(DEFAULT_END_MONTH, self.data)

    def test_missing_month_stops_import(self):
        for month in self.months[:-1]:
            self.write_archive(month, [month])

        with patch("citibike.download.urlopen", side_effect=AssertionError("unexpected network request")) as network:
            with self.assertRaisesRegex(FileNotFoundError, "202611-citibike-tripdata.zip"):
                run_import(DEFAULT_END_MONTH, self.data)

        network.assert_not_called()
        self.assertFalse((self.data / "trips.sqlite").exists())

    def test_invalid_cached_archive_stops_without_an_alternate_download(self):
        invalid_month = self.months[0]
        (self.cache / f"{invalid_month.replace('-', '')}-citibike-tripdata.zip").write_bytes(
            b"truncated archive"
        )
        for month in self.months[1:]:
            self.write_archive(month, [month])

        with patch("citibike.download.urlopen") as network:
            with self.assertRaisesRegex(ValueError, "202512-citibike-tripdata.zip"):
                run_import(DEFAULT_END_MONTH, self.data)

        network.assert_not_called()
        self.assertFalse((self.data / "trips.sqlite").exists())

    def test_retains_trips_started_before_the_analysis_window(self):
        for month in self.months:
            self.write_archive(month, [month])
        self.write_archive("2025-11", ["boundary"])
        with ZipFile(self.cache / "202511-citibike-tripdata.zip") as source:
            boundary = source.read("trips_1.csv")
        with ZipFile(self.cache / "202512-citibike-tripdata.zip", "a") as archive:
            archive.writestr("boundary.csv", boundary)
        database = run_import(DEFAULT_END_MONTH, self.data)
        with closing(sqlite3.connect(database)) as connection:
            start = connection.execute(
                "SELECT started_at FROM trips WHERE ride_id = 'boundary'"
            ).fetchone()
            self.assertTrue(start[0].startswith("2025-11"))

    def test_no_trips_started_in_requested_calendar_month_stops_publication(self):
        for month in self.months[1:]:
            self.write_archive(month, [month])
        self.write_archive(self.months[0], [self.months[0]], trip_month=self.months[1])

        with self.assertRaisesRegex(ValueError, "No rides started in the requested month 2025-12"):
            run_import(DEFAULT_END_MONTH, self.data)

        self.assertFalse((self.data / "trips.sqlite").exists())

    def test_download_publishes_valid_zip_and_checksum(self):
        binary = io.BytesIO()
        with ZipFile(binary, "w") as archive:
            archive.writestr("trips.csv", ",".join(SOURCE_COLUMNS))
        payload = binary.getvalue()

        with patch("citibike.download.urlopen") as network:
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
        with ZipFile(self.cache / "202512-citibike-tripdata.zip", "w") as archive:
            archive.writestr("trips.csv", ",".join(SOURCE_COLUMNS))

        with self.assertRaisesRegex(ValueError, "archive contains no trip rows"):
            run_import(DEFAULT_END_MONTH, self.data)

    def test_malformed_row_blocks_publication_with_its_source_line(self):
        for month in self.months[1:]:
            self.write_archive(month, [month])
        with ZipFile(self.cache / "202512-citibike-tripdata.zip", "w") as archive:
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
