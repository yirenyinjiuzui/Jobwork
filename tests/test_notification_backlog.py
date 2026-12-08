from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from workbench import Store


class NotificationBacklog(unittest.TestCase):
    def test_older_unread_remains_visible_and_count_is_complete(self):
        with TemporaryDirectory() as directory:
            store = Store(Path(directory) / 'notifications.sqlite3')
            with store.connect(True) as db:
                db.executemany(
                    'INSERT INTO notifications(title,body,url,created_at,read) VALUES (?,?,?,?,?)',
                    [(f'Fictional alert {i}', '', '', '2026-12-07', int(i >= 4)) for i in range(260)])
            state = store.state()
            self.assertEqual(len(state['notifications']), 250)
            self.assertTrue(all(n['read'] for n in state['notifications']))
            self.assertEqual(state['unread_notification_count'], 4)
            self.assertEqual([n['title'] for n in state['older_unread_notifications']],
                             ['Fictional alert 3', 'Fictional alert 2', 'Fictional alert 1', 'Fictional alert 0'])
            store.mark_read(state['older_unread_notifications'][0]['id'])
            self.assertEqual(store.state()['unread_notification_count'], 3)
            self.assertEqual(len(store.state()['older_unread_notifications']), 3)
            store.mark_read()
            self.assertEqual(store.state()['unread_notification_count'], 0)
            self.assertEqual(store.state()['older_unread_notifications'], [])

    def test_large_backlog_is_bounded_and_remains_counted(self):
        with TemporaryDirectory() as directory:
            store = Store(Path(directory) / 'backlog.sqlite3')
            with store.connect(True) as db:
                db.executemany(
                    'INSERT INTO notifications(title,body,url,created_at) VALUES (?,?,?,?)',
                    [(f'Fictional alert {i}', '', '', '2026-12-07') for i in range(501)])
            state = store.state()
            self.assertEqual(state['unread_notification_count'], 501)
            recent = {n['id'] for n in state['notifications']}
            older = {n['id'] for n in state['older_unread_notifications']}
            self.assertEqual(len(recent), 250)
            self.assertEqual(len(older), 250)
            self.assertFalse(recent & older)
            store.mark_read(min(older))
            next_state = store.state()
            self.assertEqual(next_state['unread_notification_count'], 500)
            self.assertIn(1, {n['id'] for n in next_state['older_unread_notifications']})
