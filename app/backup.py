"""Backups of everything the tool stores: the database, copied consistently while the tool runs, and uploaded CVs.

    python -m app.backup                        write cdp-backup-<UTC time>.tar.gz to CDP_BACKUP_DIR (default <data>/backups)
    python -m app.backup /path/to/folder        write it there instead
    python -m app.backup --restore FILE --yes   replace the current data with a backup (stop the tool first)

Backups contain personal data (CVs, answers, decisions): store them as securely as the live data.
A restore keeps the replaced data beside it (*.before-restore-<time>) until you delete it.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from app import config


def _paths() -> tuple[Path, Path]:
    return Path(config.settings.db_path), Path(config.settings.upload_dir)


def default_dir() -> Path:
    return Path(os.environ.get("CDP_BACKUP_DIR") or Path(config.settings.db_path).parent / "backups")


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def create(dest: str | Path | None = None, keep: int | None = None) -> Path:
    """Write one backup archive and keep only the newest `keep` (CDP_BACKUP_KEEP, default 14)."""
    db_path, uploads = _paths()
    folder = Path(dest or default_dir())
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"cdp-backup-{_stamp()}.tar.gz"
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        snap = Path(tmp) / "cdp.sqlite3"
        src, dst = sqlite3.connect(db_path), sqlite3.connect(snap)
        try:
            src.backup(dst)                      # consistent copy, safe while the tool is running
        finally:
            src.close()
            dst.close()
        partial = Path(tmp) / "archive.tar.gz"
        with tarfile.open(partial, "w:gz") as tar:
            tar.add(snap, arcname="cdp.sqlite3")
            if uploads.exists():
                tar.add(uploads, arcname="uploads")
        partial.replace(out)
    os.chmod(out, 0o600)
    keep = int(os.environ.get("CDP_BACKUP_KEEP", "14") or 14) if keep is None else keep
    if keep > 0:
        for old in sorted(folder.glob("cdp-backup-*.tar.gz"))[:-keep]:
            old.unlink(missing_ok=True)
    return out


def restore(archive: str | Path, yes: bool = False) -> None:
    """Replace the current database and uploads with those in `archive`."""
    if not yes:
        raise SystemExit("Restoring replaces all current data. Stop the tool, then run again with --yes.")
    db_path, uploads = _paths()
    with tarfile.open(archive, "r:gz") as tar:
        members = tar.getmembers()
        if "cdp.sqlite3" not in {m.name for m in members}:
            raise SystemExit("This is not a CDP backup (cdp.sqlite3 is missing).")
        for m in members:                        # only the expected layout, no links or path tricks
            parts = PurePosixPath(m.name).parts
            if (m.name != "cdp.sqlite3" and parts[:1] != ("uploads",)) or ".." in parts or m.issym() or m.islnk():
                raise SystemExit(f"Unexpected entry in the backup: {m.name}")
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=db_path.parent) as tmp:
            tar.extractall(tmp, filter="data")
            aside = f".before-restore-{_stamp()}"
            for p in (db_path, Path(f"{db_path}-wal"), Path(f"{db_path}-shm"), uploads):
                if p.exists():
                    p.rename(p.with_name(p.name + aside))
            Path(tmp, "cdp.sqlite3").replace(db_path)
            if Path(tmp, "uploads").exists():
                shutil.move(str(Path(tmp, "uploads")), uploads)
            else:
                uploads.mkdir(parents=True, exist_ok=True)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m app.backup", description="Back up or restore the CDP Champion Selection data.")
    ap.add_argument("folder", nargs="?", help="where to write the backup (default: CDP_BACKUP_DIR or <data>/backups)")
    ap.add_argument("--restore", metavar="FILE", help="restore this backup instead of making one")
    ap.add_argument("--yes", action="store_true", help="confirm the restore (it replaces the current data)")
    args = ap.parse_args(argv)
    if args.restore:
        restore(args.restore, args.yes)
        print(f"Restored {args.restore}. Start the tool again.")
    else:
        print(create(args.folder))


if __name__ == "__main__":
    main(sys.argv[1:])
