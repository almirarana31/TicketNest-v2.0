"""Build and verify the single TicketNest distribution from an explicit manifest."""

import hashlib
import os
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
NAME = "TicketNest-v2.0.zip"
FILES = (
    ".env.example", ".gitignore", "AGENTS.md", "QA_REPORT.md", "README.md", "RELEASE_NOTES.md", "SETUP.md", "VISUAL_GUIDE.md",
    "bot.py", "setup.ps1", "start.cmd", "pytest.ini", "requirements.txt", "migrations/001_initial.sql", "migrations/002_records.sql",
    "scripts/backup.py", "scripts/build_release.py",
    "tests/conftest.py", "tests/test_commands.py", "tests/test_lifecycle.py", "tests/test_records.py", "tests/test_storage.py",
    "ticketnest/__init__.py", "ticketnest/commands.py", "ticketnest/config.py", "ticketnest/db.py",
    "ticketnest/maintenance.py", "ticketnest/permissions.py", "ticketnest/tickets.py",
    "ticketnest/transcripts.py", "ticketnest/views.py", "ticketnest/audit.py", "ticketnest/records.py",
    "ticketnest/record_commands.py", "ticketnest/record_views.py",
)


def build():
    directory = ROOT / "release"
    directory.mkdir(exist_ok=True)
    destination = directory / NAME
    payloads = {}
    for name in sorted(FILES):
        path = ROOT / name
        if path.resolve() != path or not path.is_file():
            raise RuntimeError(f"Expected a regular source file at {name}")
        payloads[name] = path.read_bytes().replace(b"\r\n", b"\n")
    with tempfile.NamedTemporaryFile(prefix=".ticketnest-", suffix=".tmp", dir=directory, delete=False) as staged:
        archive = Path(staged.name)
    try:
        with ZipFile(archive, "w", compression=ZIP_DEFLATED, compresslevel=9) as output:
            for name, payload in payloads.items():
                info = ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                output.writestr(info, payload, compress_type=ZIP_DEFLATED, compresslevel=9)
        with ZipFile(archive) as output, tempfile.TemporaryDirectory(dir=directory) as staging:
            if output.namelist() != list(payloads) or output.testzip():
                raise RuntimeError("Archive verification failed")
            extracted = Path(staging)
            output.extractall(extracted)
            if any((extracted / name).read_bytes() != data for name, data in payloads.items()):
                raise RuntimeError("Extracted source differs from release inputs")
        os.replace(archive, destination)
    finally:
        archive.unlink(missing_ok=True)
    digest = hashlib.sha256(destination.read_bytes()).hexdigest()
    return destination, digest


if __name__ == "__main__":
    path, sha256 = build()
    print(path)
    print(f"SHA-256 {sha256}")
