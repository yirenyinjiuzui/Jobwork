from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import urlopen
import unittest

from calendar_export import export_application, export_applications
from server import WorkbenchServer
from workbench import Store


class BulkCalendarTests(unittest.TestCase):
    def test_combined_events_match_individual_exports_and_skip_inactive(self):
        with TemporaryDirectory() as folder:
            store = Store(Path(folder) / 'test.sqlite3')
            for title, status, fields in [
                ('Assessment', 'assessment', {'deadline':'2026-12-09'}),
                ('Interview', 'interview', {'interview_at':'2026-12-10T13:00+08:00',
                                             'interview_reply_by':'2026-12-08'}),
                ('Closed', 'closed', {'deadline':'2026-12-09'}),
                ('Waiting', 'waiting', {'deadline':'2026-12-10'}),
                ('No date', 'saved', {})]:
                store.save_application(dict(company='Fictional Lab', title=title, status=status, **fields))
            records, namespace = store.calendar_rows()
            clock = datetime(2026,12,7,tzinfo=timezone.utc)
            combined = export_applications(records, namespace, clock).decode()
            self.assertEqual(combined.count('BEGIN:VCALENDAR'), 1)
            self.assertEqual(combined.count('END:VCALENDAR'), 1)
            self.assertEqual(combined.count('BEGIN:VEVENT'), 3)
            self.assertNotIn('Closed', combined)
            self.assertNotIn('Waiting', combined)
            self.assertNotIn('No date', combined)
            def uids(blob):
                return {x for x in blob.splitlines() if x.startswith('UID:')}
            expected = set()
            for row in records[:2]:
                single, ns = store.calendar_row(row['id'])
                expected |= uids(export_application(single, ns, clock).decode())
            self.assertEqual(len(expected), 3)
            self.assertEqual(uids(combined), expected)
            self.assertIn('DTSTART:20261210T050000Z', combined)
            self.assertIn('DTSTART;VALUE=DATE:20261209', combined)
            self.assertEqual(Store(store.file).calendar_rows()[0], records)

    def test_http_attachment_and_empty_response(self):
        with TemporaryDirectory() as folder:
            store = Store(Path(folder) / 'test.sqlite3')
            server = WorkbenchServer(('127.0.0.1',0), store)
            t = Thread(target=server.serve_forever, daemon=True)
            t.start()
            url = f'http://127.0.0.1:{server.server_port}/api/calendar/all'
            try:
                with self.assertRaises(HTTPError) as error:
                    urlopen(url, timeout=4)
                self.assertEqual(error.exception.code, 400)
                store.save_application(dict(company='Fictional', title='Offer', status='offer', deadline='2026-12-09'))
                with urlopen(url, timeout=4) as response:
                    self.assertEqual(response.headers.get_content_type(), 'text/calendar')
                    self.assertIn('job-dates.ics', response.headers['Content-Disposition'])
                    self.assertEqual(response.read().count(b'BEGIN:VEVENT'), 1)
            finally:
                server.shutdown()
                server.server_close()
                t.join(timeout=3)
