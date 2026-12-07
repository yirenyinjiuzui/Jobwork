from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3
import tempfile
import unittest

from workbench import HK, Store, prioritize
from data_snapshot import validate


class FollowUp(unittest.TestCase):
    def test_personal_date_survives_reopen_and_does_not_replace_deadlines(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'follow.sqlite3'
            store = Store(path)
            clock = datetime(2026, 12, 7, 9, tzinfo=HK)
            def app(req, status, **fields):
                return store.save_application(dict(company='Fictional Follow-up Lab',
                    title='Intern', requisition=req, status=status, **fields))
            due = app('due', 'waiting', follow_up_on='2026-12-07', deadline='2026-12-12')
            overdue = app('overdue', 'submitted', follow_up_on='2026-12-06')
            future = app('future', 'waiting', follow_up_on='2026-12-08')
            hard = app('hard', 'assessment', deadline='2026-12-07T10:00+08:00',
                       follow_up_on='2026-12-06')
            app('closed', 'closed', follow_up_on='2026-12-06')
            app('blank', 'waiting')
            store = Store(path)
            rows = prioritize(store.applications(), clock)
            self.assertEqual([r['id'] for r in rows], [hard['id'], overdue['id'], due['id']])
            self.assertIn('已逾期 1 天', rows[1]['reason'])
            self.assertIn('今天', rows[2]['reason'])
            self.assertEqual(rows[2]['deadline'], '2026-12-12')
            moved = store.save_application(dict(id=due['id'], follow_up_on='2026-12-09'))
            self.assertEqual(moved['deadline'], '2026-12-12')
            self.assertEqual(moved['status'], 'waiting')
            self.assertNotIn(due['id'], [r['id'] for r in prioritize(store.applications(), clock)])
            store.save_application(dict(id=overdue['id'], follow_up_on=''))
            self.assertNotIn(overdue['id'], [r['id'] for r in prioritize(store.applications(), clock)])
            with self.assertRaises(ValueError):
                store.save_application(dict(id=future['id'], follow_up_on='2026-02-30'))
            with closing(sqlite3.connect(path)) as db, db:
                self.assertEqual(validate(db)['applications'], 6)

    def test_migrates_legacy_db_and_preserves_records(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'legacy.sqlite3'
            store = Store(path)
            row = store.save_application(dict(company='Synthetic',title='Intern',status='waiting'))
            with closing(sqlite3.connect(path)) as db, db:
                db.execute('ALTER TABLE applications DROP COLUMN follow_up_on')
                self.assertEqual(validate(db)['applications'], 1)
            migrated = Store(path).applications()[0]
            self.assertEqual(migrated['id'], row['id'])
            self.assertEqual(migrated['follow_up_on'], '')
            self.assertEqual(migrated['status'], 'waiting')
