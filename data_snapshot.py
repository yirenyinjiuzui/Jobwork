"""Verified SQLite snapshots. Never instantiate Store or migrate the source."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import shutil
import tempfile
import sys
import time
from contextlib import closing, contextmanager


def readonly(path):
    return sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=5)


def validate_schema(db):
    # Reconstructed from visible v1.1.12 work record; never migrate the source.
    from workbench import SCHEMA
    with closing(sqlite3.connect(':memory:')) as reference:
        reference.executescript(SCHEMA)
        tables=[r[0] for r in reference.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        optional={'applications':{'resume_label','submitted_at','interview_reply_by','follow_up_on'},'history':{'sent_precision'}}
        def unique_columns(con,table):
            # A partial unique index does not satisfy an unqualified
            # ON CONFLICT target even when it uses the same columns.
            return {(bool(idx[4]), tuple(r[2] for r in con.execute('PRAGMA index_info("'+idx[1].replace('"','""')+'")')))
                    for idx in con.execute('PRAGMA index_list("'+table+'")') if idx[2]}
        def foreign_keys(con,table):
            return sorted(tuple(r[2:]) for r in con.execute('PRAGMA foreign_key_list("'+table+'")'))
        for table in tables:
            row=db.execute('SELECT type,sql FROM sqlite_master WHERE name=?',(table,)).fetchone()
            if not row or row[0]!='table' or not row[1] or 'VIRTUAL TABLE' in row[1].upper():
                raise ValueError('Not a supported workbench backup: missing ordinary table '+table)
            expected={r[1]:r for r in reference.execute('PRAGMA table_info("'+table+'")')}
            actual={r[1]:r for r in db.execute('PRAGMA table_info("'+table+'")')}
            missing=set(expected)-set(actual)-optional.get(table,set())
            extra=set(actual)-set(expected)
            if missing or extra:
                raise ValueError('Incompatible table '+table+'; missing columns: '+','.join(sorted(missing))+'; unsupported columns: '+','.join(sorted(extra)))
            for name,col in actual.items():
                if tuple(col[2:])!=tuple(expected[name][2:]):
                    raise ValueError('Incompatible column definition: '+table+'.'+name)
            if unique_columns(db,table)!=unique_columns(reference,table):
                raise ValueError('Incompatible uniqueness/primary-key indexes: '+table)
            if foreign_keys(db,table)!=foreign_keys(reference,table):
                raise ValueError('Incompatible foreign-key structure: '+table)
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='trigger' AND tbl_name=?",(table,)).fetchone():
                raise ValueError('Unsupported trigger on workbench table: '+table)
        for (raw,) in db.execute('SELECT date_precision FROM applications'):
            try:valid=isinstance(json.loads(raw),dict)
            except (TypeError,ValueError):valid=False
            if not valid:raise ValueError('Unreadable applications.date_precision JSON; keep backup for repair')
        return tables


def validate(db):
    if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
        raise ValueError('Database integrity check failed')
    if db.execute('PRAGMA foreign_key_check').fetchone() is not None:
        raise ValueError('Database foreign key check failed')
    tables=validate_schema(db)
    counts = {}
    for table in tables:
        counts[table] = db.execute('SELECT count(*) FROM "' + table + '"').fetchone()[0]
    return counts


def file_digest(path):
    digest=hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024*1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


@contextmanager
def checked_backup_copy(source, expected_sha256=None):
    if expected_sha256 is not None:
        expected_sha256=expected_sha256.strip().lower()
        if not re.fullmatch(r'[0-9a-f]{64}',expected_sha256):
            raise ValueError('Expected SHA256 must contain exactly 64 hexadecimal characters')
    # Only check a standalone, closed snapshot. Never open the original with
    # SQLite, create sidecars beside it, or migrate its schema.
    source=Path(source).expanduser().resolve(strict=True)
    if not source.is_file():
        raise ValueError('Source must be an existing backup file')
    def require_standalone():
        if any(os.path.lexists(str(source)+suffix) for suffix in ('-wal','-shm','-journal')):
            raise ValueError('Backup has SQLite sidecars; create a standalone backup first')
    require_standalone()
    with tempfile.TemporaryDirectory(prefix='workbench-verify-') as folder:
        copy=Path(folder)/'check.sqlite3'
        shutil.copyfile(source,copy)
        digest=file_digest(copy)
        with closing(readonly(copy)) as db:
            if db.execute('PRAGMA journal_mode').fetchone()[0].lower()=='wal':
                raise ValueError('Backup is in WAL mode; create a standalone backup first')
            counts=validate(db)
        require_standalone()
        if file_digest(source)!=digest:
            raise ValueError('Backup changed during verification; retry with a closed copy')
        if expected_sha256 is not None and digest!=expected_sha256:
            raise ValueError('SHA256 does not match the original backup report; actual SHA256: '+digest)
        yield copy, {'path':str(source),'sha256':digest,'counts':counts}


def verify_backup(source, expected_sha256=None):
    with checked_backup_copy(source, expected_sha256) as (_, report):
        return report


def restore_verified(source, destination, expected_sha256):
    # Restore from exactly the checked bytes, not a second open of the
    # original path, which could now point to a different backup.
    with checked_backup_copy(source, expected_sha256) as (copy, _):
        return snapshot(copy, destination)


def snapshot(source, destination):
    source = Path(source).expanduser().resolve(strict=True)
    destination = Path(destination).expanduser().absolute()
    if not source.is_file():
        raise ValueError('Source must be an existing database file')
    if not destination.parent.is_dir():
        raise ValueError('Destination parent folder must already exist')
    for name in (destination, Path(str(destination)+'-wal'), Path(str(destination)+'-shm'), Path(str(destination)+'-journal')):
        if os.path.lexists(name):
            raise FileExistsError('Destination or its SQLite sidecar already exists: ' + str(name))
    # Exclusive creation also guards against another backup selecting this name.
    fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    try:
        deadline = time.monotonic() + 30
        def progress(status, remaining, total):
            if time.monotonic() > deadline:
                raise TimeoutError('Snapshot timed out; retry when database is less busy')
        with closing(readonly(source)) as src, closing(sqlite3.connect(destination)) as dst:
            src.backup(dst, pages=128, progress=progress, sleep=0.05)
            # Standalone artifact: no dependency on WAL/SHM files after close.
            dst.execute('PRAGMA journal_mode=DELETE')
            dst.commit()
        with closing(readonly(destination)) as check:
            counts = validate(check)
        digest = file_digest(destination)
        return {'path': str(destination.resolve()), 'sha256': digest, 'counts': counts}
    except BaseException:
        # Only files owned by this failed, exclusively created destination.
        for path in (destination, Path(str(destination)+'-wal'), Path(str(destination)+'-shm'), Path(str(destination)+'-journal')):
            path.unlink(missing_ok=True)
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description='Verified data backup/restore into a NEW SQLite file; never overwrite.')
    parser.add_argument('action', nargs='?', choices=('backup', 'restore', 'verify'))
    parser.add_argument('source', nargs='?')
    parser.add_argument('destination', nargs='?')
    parser.add_argument('--expected-sha256', help='With verify or restore: compare against the SHA256 from the original backup report.')
    args = parser.parse_args(argv)
    expected_sha256=args.expected_sha256
    if expected_sha256 is not None and args.action not in ('verify','restore'):
        parser.error('--expected-sha256 requires the verify or restore action')
    try:
        if args.action is None:
            print('Database backup / restore (NOT program ZIP/TXT recovery).')
            print('1 = backup; 2 = restore to NEW database; 3 = verify a closed backup; 4 = verify and compare SHA256; 5 = compare SHA256 and restore to NEW database. Existing files are never replaced.')
            action = input('Choice [1/2/3/4/5]: ').strip()
            if action not in ('1','2','3','4','5'):
                raise ValueError('Choose 1, 2, 3, 4 or 5')
            source = input('Existing source database full path: ').strip().strip('"')
            verifying = action in ('3','4')
            destination = None if verifying else input('NEW destination database full path (parent folder must exist): ').strip().strip('"')
            if action in ('4','5'):
                expected_sha256=input('Expected SHA256 from the original backup report: ').strip()
        else:
            source, destination = args.source, args.destination
            verifying = args.action=='verify'
        if verifying:
            if not source or destination:
                raise ValueError('Verify requires only the existing backup path')
            result=verify_backup(source,expected_sha256)
            print('VERIFIED: temporary copy checked; integrity_check=ok; foreign_key_check=ok; workbench_schema=ok')
            if expected_sha256 is not None:
                print('SHA256 matches the original backup report.')
            print('Check only; no restored installation created. Compare record counts with the original backup report.')
            if expected_sha256 is None:
                print('Compare SHA256 manually, or use option 4 to check it automatically.')
        else:
            if not source or not destination:
                raise ValueError('Both source and destination paths are required')
            if expected_sha256 is not None:
                result = restore_verified(source, destination, expected_sha256)
                print('Source backup SHA256 matches the original backup report.')
            else:
                result = snapshot(source, destination)
            print('SUCCESS: independent snapshot reopened; integrity_check=ok; foreign_key_check=ok; workbench_schema=ok')
        print('File:', result['path'])
        print('Applications:', result['counts']['applications'], '; Jobs:', result['counts']['jobs'], '; History:', result['counts']['history'])
        print('SHA256:', result['sha256'])
        print('Keep the original installation and backup. Verify records before using the new installation.')
        return 0
    except (OSError, ValueError, sqlite3.Error, EOFError) as exc:
        print('FAILED: ' + str(exc) + '. Original database and source backup were not replaced. Keep them; choose a known workbench backup or request repair. Start the new installation only after SUCCESS; do not delete the current data.', file=sys.stderr)
        return 1

if __name__ == '__main__':
    sys.exit(main())
