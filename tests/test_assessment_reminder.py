"""An identified assessment reminder must not erase an earlier deadline."""
import base64
from datetime import datetime
from email.message import EmailMessage
from email.utils import format_datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.request import Request, urlopen

from server import WorkbenchServer
from tracker import parse_notice
from workbench import HK, Store, prioritize


IDENTITY = dict(company='Fictional Reminder Lab', title='Software Intern', requisition='HK-1')
PREFIX = 'Company: Fictional Reminder Lab\nRole: Software Intern\nJob ID: HK-1\n'


def message(task, body):
    return PREFIX + f'Assessment ID: {task}\n' + body


def sent(day):
    return f'2026-12-{day:02}T10:00+08:00'


class ReminderTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / 'fake.sqlite3'
        self.store = Store(self.file)
        self.a = self.store.save_application(dict(IDENTITY, status='submitted', submitted_at='2026-12-01'))
        self.b = self.store.save_application(dict(IDENTITY, requisition='HK-2', status='interview',
            submitted_at='2026-12-01', interview_at='2027-01-25T14:00+08:00',
            interview_reply_by='2027-01-18'))

    def apply(self, task, body, day, **overrides):
        n = parse_notice(message(task, body), sent(day))
        return self.store.import_notice(n, id=self.a['id'], overrides=overrides)

    def current(self):
        return next(row for row in Store(self.file).state()['applications'] if row['id'] == self.a['id'])

    def check_other(self):
        self.assertEqual(next(row for row in Store(self.file).applications() if row['id'] == self.b['id']), self.b)

    def test_default_http_confirm_paste_and_eml_keep_deadline_calendar_and_history(self):
        server = WorkbenchServer(('127.0.0.1', 0), self.store)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f'http://127.0.0.1:{server.server_port}'

        def post(path, payload):
            request = Request(url + path, json.dumps(payload).encode(), headers={'Content-Type': 'application/json'})
            with urlopen(request, timeout=4) as response:
                self.assertEqual(response.status, 200)
                return json.load(response)

        def preview(task, body, day, eml=False):
            text = message(task, body)
            data = dict(text=text, received_at=sent(day))
            if eml:
                mail = EmailMessage()
                mail['From'] = 'hiring@example.invalid'
                mail['To'] = 'candidate@example.invalid'
                mail['Date'] = format_datetime(datetime.fromisoformat(sent(day)))
                mail['Message-ID'] = f'<fake-{task}-{day}@example.invalid>'
                mail.set_content(text)
                data = dict(eml_base64=base64.b64encode(mail.as_bytes()).decode())
            before = Store(self.file).state()
            p = post('/api/notice/preview', data)
            self.assertEqual(p['match']['match_id'], self.a['id'])
            self.assertFalse(p['notice']['requires_review'])
            self.assertEqual(Store(self.file).state(), before)  # Preview never writes.
            return p

        def confirm(p):
            return post('/api/notice/apply', dict(token=p['token'], application_id=self.a['id']))

        def calendar():
            with urlopen(url + f"/api/calendar?id={self.a['id']}", timeout=4) as response:
                return response.read().decode().replace('\r\n ', '')

        confirm(preview('A-1', 'Online assessment. Deadline: 2027-01-20 10:00 HKT.', 2))
        original = self.current()
        first_calendar = calendar()
        uid = next(line for line in first_calendar.splitlines() if line.startswith('UID:'))
        for day, eml in ((3, False), (5, True)):
            with self.subTest(eml=eml):
                if eml:
                    # Independently reconstruct the original date after the
                    # pasted reminder, even on a failing baseline.
                    confirm(preview('A-1', 'Online assessment invitation. Deadline: 2027-01-20 10:00 HKT.', 4))
                p = preview('A-1', 'Online assessment invitation. Please see the instructions provided earlier.', day, eml)
                self.assertEqual(p['notice']['deadline'], '')
                r = confirm(p)
                self.assertTrue(r['applied'])
                latest = self.current()
                self.assertEqual(latest['deadline'], original['deadline'])
                self.assertEqual(latest['date_precision']['deadline'], 'exact')
                self.assertEqual(latest['assessment_tasks'][0]['deadline'], original['deadline'])
                self.assertEqual(latest['assessment_tasks'][0]['precision'], 'exact')
                self.assertIn('DTSTART:20270120T020000Z', calendar())
                self.assertIn(uid, calendar())
                todo = prioritize([latest], datetime(2027, 1, 19, 10, tzinfo=HK))[0]
                self.assertEqual(todo['reason'], '待完成网测 · 明天（香港时间）')
                count = len(Store(self.file).history(self.a['id']))
                self.assertTrue(confirm(preview('A-1', 'Online assessment invitation. Please see the instructions provided earlier.', day, eml))['duplicate'])
                self.assertEqual(len(Store(self.file).history(self.a['id'])), count)
                self.check_other()

    def test_two_tasks_date_only_estimated_and_valid_extension(self):
        self.apply('A-1', 'Online assessment. Deadline: 2027-01-20.', 2)
        self.apply('B-2', 'Online assessment. Deadline: 2027-01-22 10:00 HKT.', 3)
        # A relative extension of the same test has its own verified precision.
        self.apply('B-2', 'Online assessment. Please complete within another 48 hours.', 4,
                   same_assessment_confirmed=True)
        before = self.current()
        tasks = {t['id']: t for t in before['assessment_tasks']}
        self.assertEqual(tasks['A-1']['precision'], 'date')
        self.assertEqual(tasks['B-2']['precision'], 'estimated')
        for task, day in [('A-1', 5), ('B-2', 6)]:
            with self.subTest(task=task):
                self.assertTrue(self.apply(task, 'Online assessment invitation. Instructions attached.', day)['applied'])
                now = self.current()
                self.assertEqual(now['deadline'], before['deadline'])
                self.assertEqual(now['date_precision'], before['date_precision'])
                actual = {t['id']: t for t in now['assessment_tasks']}
                for name, original in tasks.items():
                    self.assertEqual((actual[name]['deadline'], actual[name]['precision']),
                                     (original['deadline'], original['precision']))
        # A genuinely new date still replaces the old one; completion removes only its own task.
        self.assertTrue(self.apply('B-2', 'Online assessment. Deadline: 2027-01-24 15:00 HKT.', 7)['applied'])
        self.assertEqual(self.current()['deadline'], '2027-01-20')
        self.assertTrue(self.apply('A-1', 'Your online assessment has been successfully completed.', 8,
                                   assessment_completion_confirmed=True)['applied'])
        self.assertEqual(self.current()['deadline'], '2027-01-24T15:00+08:00')
        self.check_other()

    def test_undated_repeat_does_not_overwrite_manual_aggregate(self):
        self.apply('A-1', 'Online assessment. Deadline: 2027-01-20 10:00 HKT.', 2)
        for manual, day in [('2027-01-19', 3), ('', 4)]:
            with self.subTest(manual=manual):
                self.store.save_application(dict(id=self.a['id'], deadline=manual))
                before = self.current()
                self.assertTrue(self.apply('A-1', 'Online assessment invitation. Instructions attached.', day)['applied'])
                after = self.current()
                self.assertEqual(after['deadline'], before['deadline'])
                self.assertEqual(after['date_precision'], before['date_precision'])
                self.assertEqual(after['assessment_tasks'][0]['deadline'], '2027-01-20T10:00+08:00')
        self.check_other()

    def test_new_undated_task_and_explicit_deadline_edit_remain_supported(self):
        self.apply('A-1', 'Online assessment invitation. Instructions attached.', 2)
        self.assertEqual(self.current()['deadline'], '')
        self.apply('A-1', 'Online assessment invitation. Instructions attached.', 3, deadline='2027-01-20')
        self.assertEqual(self.current()['deadline'], '2027-01-20')
        self.apply('A-1', 'Online assessment. Deadline: 2027-01-22.', 4, deadline='')
        self.assertEqual(self.current()['deadline'], '')
        self.apply('B-2', 'Online assessment. Deadline: 2027-01-24.', 5)
        self.apply('C-3', 'Online assessment invitation. Instructions attached.', 6)
        self.assertEqual(self.current()['deadline'], '2027-01-24')
        self.check_other()
