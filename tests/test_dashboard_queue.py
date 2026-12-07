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
