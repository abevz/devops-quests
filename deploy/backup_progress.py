#!/usr/bin/env python3
"""Private online copy; never initialize or migrate the source database."""

import argparse
import os
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path


def backup(source, destination):
    source, destination = Path(source).resolve(), Path(destination).absolute()
    if not source.is_file():
        raise FileNotFoundError(source)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(destination)
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(destination.parent, 0o700)
    fd, temporary = tempfile.mkstemp(dir=destination.parent, prefix=".snapshot-")
    try:
        os.close(fd)
        with (
            closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as reader,
            closing(sqlite3.connect(temporary)) as writer,
        ):
            reader.backup(writer)
            if writer.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("Backup integrity check failed")
        # Same filesystem, atomic publication, no replacement of a racing backup.
        os.link(temporary, destination)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return destination


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    stamp = subprocess.check_output(
        ["date", "-u", "+%Y%m%dT%H%M%SZ"], text=True
    ).strip()
    target = backup(args.source, args.directory / (stamp + "-progress.db"))
    print("DevOps Quests backup integrity: ok; " + str(target))


if __name__ == "__main__":
    main()
