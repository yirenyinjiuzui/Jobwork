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

    def test_personal_followup_exports_only_in_waiting_stages(self):
        with TemporaryDirectory() as folder:
            store = Store(Path(folder) / 'test.sqlite3')
            app = store.save_application(dict(company='Fictional', title='Follow up', status='waiting',
                                              deadline='2026-12-31', follow_up_on='2026-12-09'))
            def export():
                row, ns = store.calendar_row(app['id'])
                return export_application(row, ns).decode().replace('\r\n ', '')
            initial = export()
            self.assertIn('DTSTART;VALUE=DATE:20261209', initial)
            self.assertIn('个人跟进', initial)
            self.assertIn('不是招聘方截止', initial)
            self.assertNotIn('20261231', initial)
            uid = next(line for line in initial.splitlines() if line.startswith('UID:'))
            store.save_application(dict(id=app['id'],status='submitted',follow_up_on='2026-12-10'))
            self.assertIn('DTSTART;VALUE=DATE:20261210', export())
            self.assertIn(uid, export())
            store.save_application(dict(company='Fictional',title='Interview',status='interview',
                                               interview_at='2026-12-11T13:00+08:00',follow_up_on='2026-12-09'))
            rows, ns = store.calendar_rows()
            combined = export_applications(rows, ns).decode()
            self.assertEqual(combined.count('BEGIN:VEVENT'), 2)
            self.assertIn(uid, combined)
            store.save_application(dict(id=app['id'],status='closed'))
            with self.assertRaises(ValueError):
                export()
            store.save_application(dict(id=app['id'],status='waiting',follow_up_on=''))
            with self.assertRaises(ValueError):
                export()

    def test_calendar_reminders_do_not_mark_time_busy(self):
        with TemporaryDirectory() as folder:
            store = Store(Path(folder) / 'availability.sqlite3')
            fixtures = [
                ('Apply', 'saved', {'deadline': '2026-12-14'}),
                ('Timed assessment', 'assessment', {'deadline': '2026-12-15T17:00+08:00'}),
                ('Wait', 'waiting', {'follow_up_on': '2026-12-16'}),
                ('Offer', 'offer', {'deadline': '2026-12-17'}),
                ('Date only', 'interview', {'interview_at': '2026-12-18'}),
                ('Timed interview', 'interview', {'interview_at': '2026-12-19T10:00+08:00',
                                                 'interview_reply_by': '2026-12-18T18:00+08:00'}),
            ]
            for title, status, fields in fixtures:
                store.save_application(dict(company='Fictional', title=title, status=status, **fields))
            rows, namespace = store.calendar_rows()
            before = store.state()['applications']
            bulk = export_applications(rows, namespace).decode().replace('\r\n ', '')
            events = [event.split('END:VEVENT')[0] for event in bulk.split('BEGIN:VEVENT')[1:]]
            actual = {next(line for line in event.splitlines() if line.startswith('DTSTART')):
                      [line for line in event.splitlines() if line.startswith('TRANSP:')]
                      for event in events}
            self.assertEqual(len(events), 7)
            self.assertEqual(actual, {
                'DTSTART;VALUE=DATE:20261214': ['TRANSP:TRANSPARENT'],
                'DTSTART:20261215T090000Z': ['TRANSP:TRANSPARENT'],
                'DTSTART;VALUE=DATE:20261216': ['TRANSP:TRANSPARENT'],
                'DTSTART;VALUE=DATE:20261217': ['TRANSP:TRANSPARENT'],
                'DTSTART;VALUE=DATE:20261218': ['TRANSP:TRANSPARENT'],
                'DTSTART:20261218T100000Z': ['TRANSP:TRANSPARENT'],
                'DTSTART:20261219T020000Z': ['TRANSP:OPAQUE'],
            })
            single = next(row for row in rows if row['title'] == 'Timed interview')
            self.assertEqual(export_application(single, namespace).count(b'TRANSP:TRANSPARENT'), 1)
            self.assertEqual(export_application(single, namespace).count(b'TRANSP:OPAQUE'), 1)
            self.assertEqual(store.state()['applications'], before)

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

    def test_filtered_calendar_matches_tracking_search_and_all_scope(self):
        from urllib.parse import urlencode
        with TemporaryDirectory() as folder:
            store = Store(Path(folder) / 'test.sqlite3')
            for i in range(151):
                store.save_application(dict(company='Fictional Scope', title='Intern', requisition=f'SCOPE-{i}',
                    career_type='intern', status='assessment', deadline='2026-12-10', resume_label='Resume V3'))
            for title, status, career, version in [
                ('Different version','assessment','intern','V2'),
                ('Graduate','assessment','graduate','V3'),
                ('Closed','closed','intern','V3'),
                ('No event','waiting','intern','V3'),
            ]:
                store.save_application(dict(company='Fictional Scope', title=title, status=status,
                    career_type=career, resume_label=version, deadline='2026-12-10'))
            server = WorkbenchServer(('127.0.0.1',0), store)
            t = Thread(target=server.serve_forever, daemon=True); t.start()
            url=f'http://127.0.0.1:{server.server_port}/api/calendar/'
            try:
                params=urlencode(dict(q='Fictional Ｖ３',status='assessment',career_type='intern'))
                with urlopen(url+'filtered?'+params,timeout=4) as response:
                    self.assertIn('job-dates-filtered.ics',response.headers['Content-Disposition'])
                    filtered=response.read().decode().replace('\r\n ', '')
                self.assertEqual(filtered.count('BEGIN:VEVENT'),151)
                self.assertNotIn('Graduate',filtered)
                self.assertNotIn('Different version',filtered)
                with urlopen(url+'all?'+params,timeout=4) as response:
                    all_events=response.read().decode().replace('\r\n ', '')
                self.assertEqual(all_events.count('BEGIN:VEVENT'),153)
                self.assertIn('Graduate',all_events)
                self.assertIn('Different version',all_events)
                uids=lambda body: {line for line in body.splitlines() if line.startswith('UID:')}
                self.assertEqual(len(uids(filtered)),151)
                self.assertTrue(uids(filtered)<uids(all_events))
                for query in ('q=no-match','status=closed','career_type=unsupported',''):
                    with self.assertRaises(HTTPError) as error:
                        urlopen(url+'filtered?'+query,timeout=4)
                    self.assertEqual(error.exception.code,400)
            finally:
                server.shutdown();server.server_close();t.join(timeout=3)

    def test_identified_assessments_export_independently_and_keep_uid(self):
        from tracker import parse_notice
        with TemporaryDirectory() as folder:
            store = Store(Path(folder) / 'test.sqlite3')
            app = store.save_application(dict(company='Fictional Calendar Lab', title='Intern',
                                              requisition='C-1', status='submitted', submitted_at='2026-12-01T09:00+08:00'))
            identity = dict(company=app['company'], requisition=app['requisition'])
            for i, day in enumerate((10, 12)):
                notice = parse_notice(f'Assessment ID: TEST-{i+1}\nOnline assessment. Deadline: 2026-12-{day} 10:00 HKT.',
                                      f'2026-12-0{i+2}T09:00+08:00', **identity)
                self.assertTrue(store.import_notice(notice, id=app['id'])['applied'])

            def events(text):
                return [event for event in text.decode().replace('\r\n ', '').split('BEGIN:VEVENT')[1:]]
            def single():
                row, ns = Store(store.file).calendar_row(app['id'])
                return events(export_application(row, ns))
            def uid(event):
                return next(line for line in event.splitlines() if line.startswith('UID:'))

            before = store.state()['applications']
            items = single()
            self.assertEqual(len(items), 2)
            first = next(event for event in items if 'TEST-1' in event.split('DESCRIPTION:')[0])
            second = next(event for event in items if 'TEST-2' in event.split('DESCRIPTION:')[0])
            self.assertIn('DTSTART:20261210T020000Z', first)
            self.assertIn('DTSTART:20261212T020000Z', second)
            self.assertNotEqual(uid(first), uid(second))
            rows, ns = store.calendar_rows()
            self.assertEqual({uid(event) for event in events(export_applications(rows, ns))}, {uid(first), uid(second)})
            self.assertEqual(store.state()['applications'], before)
            receipt = parse_notice('Company: Fictional Calendar Lab\nRole: Intern\nJob ID: C-1\nAssessment ID: TEST-1\nYour online assessment has been successfully completed.',
                                   '2026-12-04T09:00+08:00', **identity)
            self.assertTrue(store.import_notice(receipt,id=app['id'],overrides={'assessment_completion_confirmed':True})['applied'])
            remaining = single()
            self.assertEqual(len(remaining), 1)
            self.assertEqual(uid(remaining[0]), uid(second))
            self.assertNotIn('TEST-1', remaining[0])
            store.save_application(dict(id=app['id'],deadline='2026-12-15'))
            manual = single()
            self.assertEqual(len(manual), 1)
            self.assertIn('DTSTART;VALUE=DATE:20261215', manual[0])
            self.assertNotIn('TEST-2', manual[0].split('DESCRIPTION:')[0])
            self.assertIn('台账截止与已识别测评日期不一致', manual[0])
            store.save_application(dict(id=app['id'],deadline=''))
            with self.assertRaises(ValueError):
                single()

    def test_same_day_identified_tasks_and_undated_completed_tasks(self):
        row = dict(id=9,company='Synthetic',title='Intern',status='assessment',
                   deadline='2026-12-11', date_precision={'deadline':'date'},
                   assessment_tasks=[
                       {'id':'One','deadline':'2026-12-11','completed':False,'precision':'date'},
                       {'id':'Two','deadline':'2026-12-11','completed':False,'precision':'estimated'},
                       {'id':'Done','deadline':'2026-12-10','completed':True,'precision':'date'},
                       {'id':'Unknown','deadline':'','completed':False,'precision':'unknown'},
                   ])
        text = export_application(row,'fixture').decode().replace('\r\n ', '')
        self.assertEqual(text.count('BEGIN:VEVENT'),2)
        self.assertEqual(text.count('DTSTART;VALUE=DATE:20261211'),2)
        self.assertIn('[One]',text)
        self.assertIn('[Two]：Synthetic · Intern（推算，请核对）',text)
        self.assertNotIn('[Done]',text)
        self.assertNotIn('[Unknown]',text)
        self.assertEqual(len({line for line in text.splitlines() if line.startswith('UID:')}),2)
        row['status']='closed'
        with self.assertRaises(ValueError):
            export_application(row,'fixture')
