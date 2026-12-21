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
            store.mark_read(through_id=state['notifications'][0]['id'])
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

    def test_bulk_read_does_not_mark_alerts_arriving_after_the_dashboard_snapshot(self):
        from threading import Thread
        from urllib.error import HTTPError
        from urllib.request import Request, urlopen
        import json
        from server import WorkbenchServer

        with TemporaryDirectory() as directory:
            path = Path(directory) / 'notifications.sqlite3'
            store = Store(path)
            now = '2026-12-21'
            with store.connect(True) as db:
                db.executemany(
                    'INSERT INTO notifications(title,body,url,created_at) VALUES (?,?,?,?)',
                    [(f'Fictional old alert {i}', '', '', now) for i in range(502)])
            with WorkbenchServer(('127.0.0.1',0), store) as server:
                thread = Thread(target=server.serve_forever, daemon=True)
                thread.start()
                url = f'http://127.0.0.1:{server.server_port}'
                def get():
                    with urlopen(url+'/api/state', timeout=4) as response:
                        return json.load(response)
                def mark(payload):
                    req=Request(url+'/api/notifications/read', json.dumps(payload).encode(),
                                headers={'Content-Type':'application/json'})
                    with urlopen(req, timeout=4) as response:
                        return json.load(response)
                try:
                    first=get()
                    self.assertEqual(first['unread_notification_count'],502)
                    with store.connect(True) as db:
                        new=db.execute('INSERT INTO notifications(title,body,url,created_at) VALUES (?,?,?,?)',
                                       ('Fictional earlier cutoff', '', '', now)).lastrowid
                    cutoff=first['notifications'][0]['id']
                    self.assertGreater(new,cutoff)
                    for _ in range(2):
                        mark({'through_id':cutoff})
                        self.assertEqual(get()['unread_notification_count'],1)
                    for invalid in ({}, {'through_id':False}, {'through_id':0}, {'through_id':2**60},
                                    {'through_id':'502'}, {'id':new,'through_id':cutoff}):
                        with self.subTest(invalid=invalid), self.assertRaises(HTTPError) as err:
                            mark(invalid)
                        self.assertEqual(err.exception.code,400)
                        self.assertEqual(get()['unread_notification_count'],1)
                    self.assertEqual(Store(path).state()['unread_notification_count'],1)
                    self.assertEqual(Store(path).state()['notifications'][0]['id'],new)
                    mark({'id':new})
                    self.assertEqual(get()['unread_notification_count'],0)
                finally:
                    server.shutdown()
                    thread.join(3)
