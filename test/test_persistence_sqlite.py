import datetime
import os
import tempfile
import unittest
from contextlib import closing

from persistence.sqlite import SqliteDatabase, dumps_json, loads_json, parse_datetime


class PersistenceSqliteTests(unittest.TestCase):
    def test_database_initializes_schema_and_parent_directory(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = os.path.join(temp_dir, "nested", "service.sqlite3")
            db = SqliteDatabase(db_path)
            db.init_schema([
                "CREATE TABLE IF NOT EXISTS items (id TEXT PRIMARY KEY, payload TEXT NOT NULL)"
            ])
            db.executemany(
                "INSERT INTO items(id, payload) VALUES (?, ?)",
                [("one", dumps_json({"name": "测试"}))],
            )

            with closing(db.connect()) as conn:
                row = conn.execute("SELECT payload FROM items WHERE id = ?", ("one",)).fetchone()

            self.assertEqual(loads_json(row["payload"]), {"name": "测试"})
            self.assertTrue(os.path.exists(db_path))

    def test_datetime_helpers_round_trip(self):
        value = datetime.datetime.now(datetime.UTC)
        self.assertEqual(parse_datetime(value.isoformat()), value)


if __name__ == "__main__":
    unittest.main()


