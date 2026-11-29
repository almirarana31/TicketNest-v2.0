"""Create a consistent backup without copying a live WAL database."""

import argparse
import sqlite3
from contextlib import closing
from pathlib import Path


def backup(source, destination):
    source = source.resolve(strict=True)
    destination = destination.resolve()
    with destination.open("xb"):
        pass
    try:
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src:
            with closing(sqlite3.connect(destination)) as dst:
                src.backup(dst)
                if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise RuntimeError("Backup failed integrity check")
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    options = parser.parse_args()
    backup(options.source, options.destination)
    print("Backup created and integrity checked.")
