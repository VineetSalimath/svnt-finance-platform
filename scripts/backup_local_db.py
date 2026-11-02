"""Before a local schema change, make and integrity-check a private SQLite copy."""
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


def backup(data):
    source = data / 'db.sqlite3'
    if not source.exists():
        return None
    folder = data / 'backups'
    folder.mkdir(mode=0o700, exist_ok=True)
    destination = folder / f"before-sso-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{uuid4().hex[:8]}.sqlite3"
    # SQLite's backup API gives a consistent copy even when WAL is in use.
    with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)) as src:
        with closing(sqlite3.connect(destination)) as dst:
            src.backup(dst)
            if dst.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise RuntimeError('Backup integrity check failed.')
    if os.name != 'nt':
        destination.chmod(0o600)
    return destination


if __name__ == '__main__':
    if os.environ.get('SVNT_DB_ENGINE', 'sqlite') == 'postgresql':
        raise SystemExit('This launcher is for local SQLite testing. Use the server PostgreSQL backup procedure.')
    data = Path(os.environ.get('SVNT_DATA_DIR', Path(__file__).resolve().parent.parent / 'var')).resolve()
    result = backup(data)
    print('Private database backup verified.' if result else 'No existing local database to back up.')
