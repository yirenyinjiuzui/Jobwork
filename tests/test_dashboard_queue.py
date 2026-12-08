from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workbench import HK, Store


class DashboardQueue(unittest.TestCase):
    def test_state_keeps_all_ranked_actionable_records(self):
        clock = datetime(2026, 12, 7, 10, tzinfo=HK)
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / 'queue.sqlite3')
            expected = []
            for index in reversed(range(9)):
                row = store.save_application(dict(
                    company='Fictional Dashboard Lab', title='Intern',
                    requisition=f'DASH-{index}', status='assessment',
                    deadline=(clock + timedelta(days=index)).isoformat()))
                expected.insert(0, row['id'])
            for status in ('waiting', 'submitted', 'closed', 'saved'):
                store.save_application(dict(company='Fictional Dashboard Lab',
                    title='Intern', requisition=status, status=status))
            with patch('workbench.datetime', wraps=datetime) as fake:
                fake.now.return_value = clock
                tasks = store.state()['today']
            self.assertEqual([row['id'] for row in tasks], expected)
            self.assertIn('今天', tasks[0]['reason'])
            self.assertIn('8 天后', tasks[-1]['reason'])

    def test_date_only_deadline_remains_actionable_until_hong_kong_midnight(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / 'boundary.sqlite3')
            ids = {}
            for req, status, fields in (
                ('saved-date', 'saved', {'deadline': '2026-12-09'}),
                ('assessment-date', 'assessment', {'deadline': '2026-12-09'}),
                ('interview-date', 'interview', {'interview_reply_by': '2026-12-09'}),
                ('offer-date', 'offer', {'deadline': '2026-12-09'}),
                ('saved-timed', 'saved', {'deadline': '2026-12-09T23:59+08:00'}),
                ('assessment-timed', 'assessment', {'deadline': '2026-12-09T23:59+08:00'}),
            ):
                ids[req] = store.save_application(dict(
                    company='Fictional Boundary Lab', title='Intern',
                    requisition=req, status=status, **fields))['id']
            def today(clock):
                with patch('workbench.datetime', wraps=datetime) as fake:
                    fake.now.return_value = clock
                    return {row['id']: row['reason'] for row in store.state()['today']}
            before_midnight = datetime(2026, 12, 9, 23, 59, 59, 999999, tzinfo=HK)
            active = today(before_midnight)
            for req in ('saved-date', 'assessment-date', 'interview-date', 'offer-date'):
                self.assertIn('今天', active[ids[req]])
            self.assertNotIn(ids['saved-timed'], active)
            self.assertIn('时间已过', active[ids['assessment-timed']])
            expired = today(before_midnight + timedelta(microseconds=1))
            self.assertNotIn(ids['saved-date'], expired)
            for req in ('assessment-date', 'interview-date', 'offer-date'):
                self.assertIn('时间已过', expired[ids[req]])
            self.assertEqual({row['id']: row['deadline'] for row in store.applications()}[ids['saved-date']], '2026-12-09')
            self.assertEqual({row['id'] for row in store.applications()}, set(ids.values()))
