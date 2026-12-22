"""Time imports. Usage: python bench.py"""
import csv, os, tempfile, time
from core.database import Database
from query.importer import import_file

for size in (1_000, 10_000):
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "bench.csv")
        with open(path, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["id", "name", "score"])
            writer.writerows([i, f"user{i}", i % 100] for i in range(size))
        db = Database(os.path.join(folder, "data"))
        start = time.perf_counter()
        _, inserted, _ = import_file(db, path)
        print(f"{inserted} rows: {time.perf_counter() - start:.2f}s")