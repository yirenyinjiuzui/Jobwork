from base64 import b64encode
from datetime import datetime, timedelta
from email.message import EmailMessage
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import urlopen, Request
from unittest.mock import patch

from server import WorkbenchServer, recognize_image, InputError
from workbench import HK, Store, prioritize

class API(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.store = Store(Path(cls.folder.name)/'app.sqlite3')
        cls.server = WorkbenchServer(('127.0.0.1',0),cls.store)
        cls.url=f'http://127.0.0.1:{cls.server.server_port}'
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)
        cls.folder.cleanup()

    def get(self,path):
        with urlopen(self.url+path,timeout=4) as r:
            return json.load(r)

    def post(self,path,data,*,expect=None):
        req=Request(self.url+path,json.dumps(data).encode(),headers={'Content-Type':'application/json'})
        try:
            with urlopen(req,timeout=4) as r:
                if expect:
                    self.fail(f'expected {expect}')
                self.assertEqual(r.status,200)
                return json.load(r)
        except HTTPError as e:
            if expect is None:
                self.fail(f'{e}: {e.read().decode()}')
            self.assertEqual(e.code,expect)
            return json.load(e)

    def test_cancelled_interview_todo_requests_new_arrangement_until_rescheduled(self):
        identity=dict(company='Fictional Rebooking',title='Intern',requisition='REBOOK-1')
        add=lambda req, **attrs: self.post('/api/application',dict(identity, requisition=req,
            status='interview',submitted_at='2026-12-01',**attrs))['application']
        cancelled=add('REBOOK-1',interview_at='2099-12-20 15:00',interview_reply_by='2099-12-19')
        other=add('REBOOK-2',interview_at='2099-12-20 15:00')
        undated=add('REBOOK-3')
        def receive(text, date):
            preview=self.post('/api/notice/preview',dict(identity,text=text,received_at=date))
            self.assertEqual(preview['match']['match_id'],cancelled['id'])
            return self.post('/api/notice/apply',dict(token=preview['token'],application_id=cancelled['id']))
        def todo(app):
            return next(row for row in self.get('/api/state')['today'] if row['id']==app['id'])

        receive('Your interview has been cancelled.', '2026-12-15 09:00')
        task=todo(cancelled)
        self.assertEqual(task['status'],'interview')
        self.assertFalse(task['interview_at'])
        self.assertFalse(task['interview_reply_by'])
        self.assertIn('重新安排面试',task['next_action'])
        self.assertEqual(task['reason'],'面试安排待确认')
        self.assertEqual(todo(undated)['reason'],'面试安排待确认')
        self.assertIn('待参加面试',todo(other)['reason'])
        with self.assertRaises(HTTPError) as no_calendar:
            urlopen(self.url+f"/api/calendar?id={cancelled['id']}",timeout=4)
        self.assertEqual(no_calendar.exception.code,400)
        receive('Interview rescheduled. Date/Time: 2099-12-22 15:00 HKT.', '2026-12-16 09:00')
        self.assertIn('待参加面试',todo(cancelled)['reason'])
        self.assertEqual(todo(cancelled)['interview_at'],'2099-12-22T15:00+08:00')
        self.assertEqual(todo(other)['interview_at'],other['interview_at'])

    def test_application_field_guard_preserves_other_changes_and_rejects_stale_edits(self):
        save=lambda d,**kw:self.post('/api/application',d,**kw)
        app=save(dict(company='Synthetic concurrent edits',title='Intern',status='interview',
            interview_at='2026-12-10 14:00',interview_reply_by='2026-12-09'))['application']
        id=app['id']
        save(dict(id=id,title='Updated elsewhere',interview_reply_by='2026-12-10'))
        merged=save(dict(id=id,next_action='Prepare locally',expected_fields={'next_action':''}))['application']
        self.assertEqual(merged['title'],'Updated elsewhere')
        self.assertEqual(merged['interview_reply_by'],'2026-12-10')
        conflict=save(dict(id=id,status='closed',expected_fields={'status':'interview',
            'interview_reply_by':'2026-12-09'}),expect=400)
        self.assertIn('未覆盖新内容',conflict['error'])
        save(dict(id=id,title='Stale',expected_fields={'title':'Intern'}),expect=400)
        save(dict(id=id,status='closed',expected_fields={'status':'interview'}),expect=400)
        still_current=next(a for a in self.get('/api/state')['applications'] if a['id']==id)
        self.assertEqual(merged,still_current)

    def test_confirming_estimated_submission_moves_only_selected_export_row(self):
        from urllib.parse import urlencode
        key = dict(company='Fictional Review', title='Test Intern', status='interview',
                   interview_at='2027-01-03 14:00', submitted_at='2026-12-10')
        def add(req):
            with self.store.connect(True) as db:
                return Store._save_application(db, dict(key, requisition=req,
                    date_precision={'submitted_at':'estimated', 'interview_at':'exact'}))
        a, b = add('CONFIRM-A'), add('CONFIRM-B')
        def export(endpoint, **filters):
            with urlopen(self.url+endpoint+'?'+urlencode(dict(q='Fictional Review', **filters)), timeout=4) as response:
                return response.read().decode('utf-8-sig').replace('\r\n ', '')
        self.post('/api/application', dict(id=a['id'], next_action='Fictional notes'))
        for endpoint in ('/api/export','/api/calendar/filtered'):
            self.assertIn('CONFIRM-A', export(endpoint, submission_date='unknown'))
        confirmed = self.post('/api/application', dict(id=a['id'], submitted_at=a['submitted_at'],
            expected_fields={'submitted_at':a['submitted_at']}))['application']
        self.assertEqual(confirmed['date_precision'], {'submitted_at':'date', 'interview_at':'exact'})
        for endpoint in ('/api/export','/api/calendar/filtered'):
            unknown = export(endpoint, submission_date='unknown')
            known = export(endpoint, submitted_from='2026-12-10', submitted_to='2026-12-10')
            self.assertIn('CONFIRM-A', known)
            self.assertNotIn('CONFIRM-B', known)
            self.assertNotIn('CONFIRM-A', unknown)
            self.assertIn('CONFIRM-B', unknown)
        self.assertEqual(next(x for x in self.get('/api/state')['applications'] if x['id']==b['id']), b)

    def test_unknown_submission_date_export_excludes_saved_and_confirmed_dates(self):
        rows=[
            ('Unrecorded','interview','', '2026-12-18 09:00'),
            ('Estimate','interview','2026-12-04','2026-12-18 10:00'),
            ('Confirmed','interview','2026-12-04','2026-12-18 11:00'),
            ('Not yet submitted','saved','',''),
        ]
        for title,status,submitted_at,interview_at in rows:
            app=self.post('/api/application',dict(company='Fictional Missing Date',title=title,status=status,
                submitted_at=submitted_at,interview_at=interview_at,career_type='intern'))['application']
            if title=='Estimate':
                with self.store.connect(True) as db:
                    db.execute('UPDATE applications SET date_precision=? WHERE id=?',
                        (json.dumps({'submitted_at':'estimated','interview_at':'exact'}),app['id']))
        before=self.get('/api/state')['applications']
        for endpoint in ('/api/export','/api/calendar/filtered'):
            query='?q=Fictional+Missing+Date&career_type=intern&submission_date=unknown'
            with urlopen(self.url+endpoint+query,timeout=4) as r:
                body=r.read().decode('utf-8-sig').replace('\r\n ','')
            self.assertIn('Unrecorded',body)
            self.assertIn('Estimate',body)
            self.assertNotIn('Confirmed',body)
            self.assertNotIn('Not yet submitted',body)
            for params in ('?submission_date=unsupported','?submission_date=unknown&submitted_from=2026-12-01'):
                with self.assertRaises(HTTPError) as error:
                    urlopen(self.url+endpoint+params,timeout=4)
                self.assertEqual(error.exception.code,400)
        self.assertEqual(self.get('/api/state')['applications'],before)

    def test_recent_confirmed_notice_index_is_bounded_and_read_only(self):
        with tempfile.TemporaryDirectory() as folder:
            store=Store(Path(folder)/'recent.sqlite3')
            self.assertEqual(store.recent_history(),{'events':[],'has_more':False})
            a=store.save_application(dict(company='Fiction A',title='Analyst',status='submitted'))
            b=store.save_application(dict(company='Fiction B',title='Engineer',status='waiting'))
            with store.connect(True) as db:
                for i in range(51):
                    db.execute("""INSERT INTO history(application_id,fingerprint,created_at,received_at,status,source_url,notes,applied)
                        VALUES (?,?,?,?,?,?,?,?)""",(a['id'] if i%2 else b['id'],str(i),'2026-12-10T10:00:00+08:00','2026-12-09','interview','https://example.invalid/private','PRIVATE NOTICE',i%2))
            before=store.applications()
            result=store.recent_history()
            self.assertTrue(result['has_more'])
            self.assertEqual([event['id'] for event in result['events']],list(range(51,1,-1)))
            self.assertEqual({e['company'] for e in result['events']},{'Fiction A','Fiction B'})
            self.assertEqual({e['applied'] for e in result['events']},{0,1})
            self.assertTrue(all('notes' not in e and 'source_url' not in e and 'fingerprint' not in e for e in result['events']))
            self.assertEqual(store.applications(),before)
            self.assertEqual(len(store.history(a['id']))+len(store.history(b['id'])),51)

    def test_mail_submission_chronology_and_changed_confirmation(self):
        from test_mail_chronology import BASE
        from email.message import EmailMessage
        m=EmailMessage();m['Date']='Tue, 10 Nov 2026 10:00:00 +0800'
        m.set_content('Company: Fictional Timing Lab\nRole: Test Developer\nJob ID: TIME-1\nInterview invitation\nDate/Time: 2026-12-02 14:00 HKT')
        raw={'eml_base64':b64encode(m.as_bytes()).decode()}
        a=self.post('/api/application',{**BASE,'submitted_at':'2026-11-11T10:00+08:00'})['application']
        preview=self.post('/api/notice/preview',raw)
        self.assertIsNone(preview['match']['match_id']);self.assertTrue(preview['notice']['requires_review'])
        self.assertIn('2026-12-02',preview['notice']['timing_evidence']['event_at'])
        self.post('/api/notice/apply',dict(token=preview['token'],application_id=a['id']),expect=400)
        result=self.post('/api/notice/apply',dict(token=preview['token'],application_id=a['id'],overrides={'review_confirmed':True}))
        self.assertFalse(result['applied']);self.assertEqual(result['application']['status'],'saved')
        self.post('/api/application',{**a,'submitted_at':'2026-11-01T10:00+08:00'})
        preview=self.post('/api/notice/preview',raw);self.assertEqual(preview['match']['match_id'],a['id'])
        self.post('/api/application',{**a,'submitted_at':'2026-11-12T10:00+08:00'})
        error=self.post('/api/notice/apply',dict(token=preview['token'],application_id=a['id'],overrides={'review_confirmed':True}),expect=400)
        self.assertIn('重新预览',error['error'])
        self.assertEqual(next(x for x in self.get('/api/state')['applications'] if x['id']==a['id'])['status'],'saved')
        m.set_content('Company: Fictional Unknown Timing\nRole: Test Developer\nInterview invitation')
        unknown=self.post('/api/notice/preview',{'eml_base64':b64encode(m.as_bytes()).decode()})
        self.assertTrue(unknown['notice']['requires_review']);self.assertIsNone(unknown['match']['match_id'])

    def test_public_source_absence_review_http_and_confirmed_closure(self):
        from discovery import manual_job
        src=self.post('/api/source',dict(provider='greenhouse',board='httpfictional',company='Fictional HTTP Source'))['source']
        item=manual_job(dict(company='Fictional HTTP Source',title='Data Intern',url='https://example.invalid/jobs/httpA',requisition='HTTP-A'))
        item['source_id']='greenhouse:httpfictional:A'
        with patch('discovery.fetch_jobs',return_value=[item]):self.post('/api/source/check',{'id':src['id']})
        job=next(j for j in self.get('/api/state')['jobs'] if j['board_id']==src['id'])
        app=self.post('/api/job/save',{'id':job['id']})['application']
        with patch('discovery.fetch_jobs',return_value=[]):result=self.post('/api/source/check',{'id':src['id']})
        self.assertEqual(result['results'][0]['closed'],0)
        job=next(j for j in self.get('/api/state')['jobs'] if j['id']==job['id'])
        self.assertTrue(job['active']);self.assertIn('暂不可核实',job['source_verification']['message'])
        payload=dict(id=job['id'],token=job['source_verification']['close_token'],evidence_url=job['url'],reason='Synthetic page says applications are closed')
        self.post('/api/job/confirm-closed',payload,expect=400)
        confirmed=self.post('/api/job/confirm-closed',{**payload,'reviewed':True})
        self.assertFalse(confirmed['job']['active']);self.assertEqual(confirmed['evidence']['url'],job['url'])
        self.assertEqual(next(a for a in self.get('/api/state')['applications'] if a['id']==app['id']),app)
        self.post('/api/job/confirm-closed',{**payload,'reviewed':True},expect=400)
        with patch('discovery.fetch_jobs',return_value=[item]):result=self.post('/api/source/check',{'id':src['id']})
        self.assertEqual(result['results'][0]['reopened'],1)

    def test_plain_receipt_preview_and_sequential_confirmation_preserve_tasks(self):
        a=self.post('/api/application',dict(company='Fictional HTTP Receipts',title='Test Developer',requisition='ACK-A',status='assessment',deadline='2026-12-01T10:00+08:00',next_action='Keep assessment task'))['application']
        b=self.post('/api/application',dict(company='Fictional HTTP Receipts',title='Test Developer',requisition='ACK-B',status='interview',interview_at='2026-12-02T10:00+08:00'))['application']
        previews=[]
        for stamp,extra in [('2026-11-20T10:00+08:00',''),('2026-11-02T10:00+08:00',' Reference: old receipt.')]:
            preview=self.post('/api/notice/preview',dict(company=a['company'],title=a['title'],requisition=a['requisition'],received_at=stamp,text='Your application for Test Developer was submitted. Thank you for applying.'+extra))
            self.assertFalse(preview['notice']['completion']);self.assertEqual(preview['match']['match_id'],a['id']);previews.append(preview)
        for preview in previews:
            r=self.post('/api/notice/apply',dict(token=preview['token'],application_id=a['id']))
            self.assertFalse(r['applied']);self.assertEqual(r['application'],a)
        current=self.get('/api/state')['applications'];self.assertEqual(next(x for x in current if x['id']==b['id']),b)
        history=self.get('/api/history?id='+str(a['id']))
        self.assertIn('application for Test Developer',json.dumps(history))

    def test_bilingual_interview_and_history(self):
        app=self.post('/api/application',dict(company='Sample API',title='Test Intern',requisition='API-28',status='submitted'))['application']
        job2=self.post('/api/application',dict(company='Sample API',title='Test Intern',requisition='API-29',status='submitted'))['application']
        self.assertNotEqual(app['id'],job2['id'])
        for i,received,slot in [(1,'2026-11-18T14:05:40+08:00','2026-11-23 14:00'),(2,'2026-11-18T14:05:30+08:00','2026-11-24 03:00')]:
            data=dict(company='Sample API',title='Test Intern',requisition='API-28',received_at=received,
                text=f'您的面试时间已更新：{slot}（香港时间）。')
            preview=self.post('/api/notice/preview',data)
            self.assertEqual(preview['match']['match_id'],app['id'])
            self.assertEqual(len(self.get(f'/api/history?id={app["id"]}')),i-1)
            result=self.post('/api/notice/apply',dict(token=preview['token'],application_id=app['id']))
            self.assertEqual(result['applied'],i==1)
            self.assertEqual(result['application']['interview_at'],'2026-11-23T14:00+08:00')
        third=self.post('/api/notice/preview',dict(company='Sample API',title='Test Intern',requisition='API-28',
            received_at='2026-11-18T14:05:40+08:00',text='您的面试时间已更新：2026-11-23 14:00（香港时间）。'))
        self.assertTrue(self.post('/api/notice/apply',dict(token=third['token'],application_id=app['id']))['duplicate'])
        history=self.get(f'/api/history?id={app["id"]}')
        self.assertEqual([x['applied'] for x in history],[0,1])

    def test_changed_interview_slot_requires_explicit_confirmation_to_clear_old_reply(self):
        identity=dict(company='Fictional Harbor',title='Test Intern',requisition='ROUND-30')
        app=self.post('/api/application',dict(**identity,status='submitted'))['application']
        other=self.post('/api/application',dict(company='Fictional Hill',title='QA',status='interview',
            interview_at='2026-12-04 13:00',interview_reply_by='2026-12-03'))['application']

        def preview(text, received):
            return self.post('/api/notice/preview',dict(**identity,received_at=received,text=text))

        def confirm(review, clear=False, expect=None, overrides=None):
            return self.post('/api/notice/apply',dict(token=review['token'],application_id=app['id'],
                overrides={**(overrides or {}), 'clear_interview_reply':clear}),expect=expect)

        first=preview('Interview invitation. Date/Time: 2026-12-02 14:00 HKT. Please reply by 2026-12-01 18:00 HKT.','2026-11-30T08:00+08:00')
        original=confirm(first)['application']
        old_reply='2026-12-01T18:00+08:00'
        self.assertEqual(original['interview_reply_by'],old_reply)
        same=preview('Interview invitation. Date/Time: 2026-12-02T06:00Z.','2026-12-01T08:00+08:00')
        self.assertNotIn(str(app['id']),same['retained_reply_deadlines'])
        confirm(same,True,400)
        cases=[
            ('Interview rescheduled. Date/Time: 2026-12-07 14:00 HKT.','2026-11-29T08:00+08:00'),
            ('Your interview has been cancelled.','2026-12-03T09:00+08:00'),
            ('Interview rescheduled. Date/Time: 2026-12-07 14:00 HKT. Please reply by 2026-12-06 18:00 HKT.','2026-12-03T09:00+08:00'),
        ]
        for body,sent in cases:
            with self.subTest(body=body,sent=sent):
                blocked=preview(body,sent)
                self.assertNotIn(str(app['id']),blocked['retained_reply_deadlines'])
                confirm(blocked,True,400)
        later='Interview invitation for the second round. Date/Time: 2026-12-07 14:00 HKT.'
        second=preview(later,'2026-12-03T10:00+08:00')
        self.assertEqual(second['retained_reply_deadlines'][str(app['id'])],old_reply)
        self.post('/api/notice/apply',dict(token=second['token'],overrides={'clear_interview_reply':True}),expect=400)
        self.assertEqual(confirm(second)['application']['interview_reply_by'],old_reply)
        def calendar():
            with urlopen(self.url+f'/api/calendar?id={app["id"]}',timeout=4) as r:
                return r.read().decode('utf-8')
        self.assertIn('面试回复截止',calendar())
        newer=preview('Interview rescheduled. Date/Time: 2026-12-09 14:00 HKT.','2026-12-04T10:00+08:00')
        confirm(newer,True,400,dict(interview_reply_by='2026-12-08'))
        self.post('/api/application',dict(id=app['id'],interview_reply_by='2026-12-08'))
        confirm(newer,True,400)
        newer=preview('Interview rescheduled. Date/Time: 2026-12-09 14:00 HKT.','2026-12-04T10:00+08:00')
        self.assertEqual(newer['retained_reply_deadlines'][str(app['id'])],'2026-12-08')
        result=confirm(newer,True)['application']
        self.assertEqual(result['interview_at'],'2026-12-09T14:00+08:00')
        self.assertEqual(result['interview_reply_by'],'')
        self.assertNotIn('interview_reply_by',result['date_precision'])
        self.assertNotIn('面试回复截止',calendar())
        history=self.get(f'/api/history?id={app["id"]}')
        self.assertEqual(len(history),3)
        self.assertIn(old_reply,history[-1]['notes'])
        self.assertIn('手动清除',history[0]['notes'])
        self.assertEqual(next(a for a in self.get('/api/state')['applications'] if a['id']==other['id'])['interview_reply_by'],'2026-12-03')

    def test_interview_history_distinguishes_notice_from_confirmed_time(self):
        identity=dict(company='Fictional Island Lab',title='Test Intern',requisition='ROUND-AUDIT-1')
        app=self.post('/api/application',dict(**identity,status='submitted'))['application']
        id=app['id']

        def apply(body, sent, overrides=None):
            preview=self.post('/api/notice/preview',dict(**identity,text=body,received_at=sent))
            return self.post('/api/notice/apply',dict(token=preview['token'],application_id=id,overrides=overrides or {}))

        first=apply('Interview invitation for the first round. Date/Time: 2026-12-02 14:00 HKT.',
            '2026-11-29T09:00+08:00')
        self.assertTrue(first['applied'])
        second=apply('Interview invitation for the second round. Date/Time: 2026-12-07 14:00 HKT. Please reply by 2026-12-06 18:00 HKT.',
            '2026-12-03T09:00+08:00',dict(interview_at='2026-12-07 15:00',interview_reply_by=''))
        self.assertTrue(second['applied'])
        self.assertEqual(second['application']['interview_at'],'2026-12-07T15:00+08:00')
        self.assertEqual(second['application']['interview_reply_by'],'')
        history=self.get(f'/api/history?id={id}')
        self.assertEqual(len(history),2)
        self.assertIn('面试 2026-12-02T14:00+08:00',history[1]['notes'])
        self.assertNotIn('复核时手动',history[1]['notes'])
        self.assertIn('面试 2026-12-07T14:00+08:00',history[0]['notes'])
        self.assertIn('面试回复期限 2026-12-06T18:00+08:00',history[0]['notes'])
        self.assertIn('复核时手动改为面试 2026-12-07T15:00+08:00',history[0]['notes'])
        self.assertIn('复核时手动清空面试回复期限',history[0]['notes'])

        stale=apply('Interview rescheduled. Date/Time: 2026-12-08 14:00 HKT.',
            '2026-12-02T09:00+08:00',dict(interview_at='2026-12-08 17:00'))
        self.assertFalse(stale['applied'])
        self.assertEqual(stale['application']['interview_at'],'2026-12-07T15:00+08:00')
        latest=self.get(f'/api/history?id={id}')[0]
        self.assertIn('面试 2026-12-08T14:00+08:00',latest['notes'])
        self.assertNotIn('复核时手动',latest['notes'])

    def test_cancellation_with_a_date_requires_review_in_paste_and_eml(self):
        identity=dict(company='Fictional Quiet Harbor',title='QA Intern',requisition='CANCEL-14')
        app=self.post('/api/application',dict(**identity,status='interview',
            submitted_at='2026-12-01 09:00',interview_at='2026-12-17 15:00',interview_reply_by='2026-12-16'))['application']
        id=app['id']
        other=self.post('/api/application',dict(**{**identity,'requisition':'CANCEL-15'},status='interview',
            submitted_at='2026-12-01 09:00',interview_at='2026-12-19 10:00',interview_reply_by='2026-12-18'))['application']
        cases=[]
        for date_text in ('2026-12-18 14:00 HKT', '2026-12-18 14:00 CST',
                          '2026-12-18 14:00 GMT+29:00', '2026-02-30 14:00 HKT',
                          '2026-12-18 29:00 HKT', '03/04/2027 14:00 HKT',
                          '16/12/2026 15:00 HKT', '12/16/2026 15:00 HKT'):
            body='Your interview has been cancelled.\nDate/Time: '+date_text+'.'
            cases.append((date_text, body))
        cases.extend([
            ('03/04/2027', '原定03/04/2027的面试已取消。'),
            ('03/04/2027', '面试已取消。\n面试时间：03/04/2027下午2点。'),
        ])
        inputs=[]
        for date_text, body in cases:
            eml=EmailMessage()
            eml['Subject']='Interview cancelled'
            eml['Date']='Tue, 15 Dec 2026 09:30:00 +0800'
            eml.set_content('Company: '+identity['company']+'\nRole: '+identity['title']+
                '\nJob ID: '+identity['requisition']+'\n'+body)
            inputs.extend([(date_text,dict(text=body,received_at='2026-12-15 09:00')),
                          (date_text,dict(eml_base64=b64encode(eml.as_bytes()).decode()))])
        for i,(date_text,data) in enumerate(inputs,1):
            with self.subTest(i=i):
                preview=self.post('/api/notice/preview',dict(**identity,**data))
                notice=preview['notice']
                self.assertTrue(notice.get('requires_review'))
                self.assertFalse(notice['interview_at'])
                self.assertFalse(notice['interview_cancelled'])
                self.assertIn('取消和日期',notice['notes'])
                self.assertIsNone(preview['match']['match_id'])
                self.post('/api/notice/apply',dict(token=preview['token'],application_id=id),expect=400)
                result=self.post('/api/notice/apply',dict(token=preview['token'],application_id=id,
                    overrides={'review_confirmed':True}))
                self.assertFalse(result['applied'])
                self.assertEqual(result['application'],app)
                history=self.get(f'/api/history?id={id}')
                self.assertEqual(len(history),i)
                self.assertEqual(history[0]['applied'],0)
                self.assertTrue(any(date_text in e['quote'] for e in notice['evidence']))
                self.assertTrue(any(date_text in h['notes'] and not h['applied'] for h in history))
                with urlopen(self.url+f'/api/calendar?id={id}',timeout=4) as stream:
                    exported=stream.read().decode()
                self.assertIn('DTSTART:20261217T070000Z',exported)
                self.assertNotIn('DTSTART:20261218T060000Z',exported)
                self.assertEqual(next(a for a in self.get('/api/state')['applications'] if a['id']==other['id']),other)
                self.assertEqual(self.get(f"/api/history?id={other['id']}"),[])

        plain=self.post('/api/notice/preview',dict(**identity,text='Your interview has been cancelled.\n'
            'Date/Time: see https://example.invalid/archive/03/04/2027.', received_at='2026-12-16 12:00'))
        self.assertTrue(plain['notice']['interview_cancelled'])
        applied=self.post('/api/notice/apply',dict(token=plain['token'],application_id=id))
        self.assertEqual(applied['application']['status'],'interview')
        self.assertEqual(applied['application']['interview_at'],'')
        self.assertEqual(applied['application']['interview_reply_by'],'')

    def test_conflicting_timezone_preview_and_confirmation_preserve_original_slot(self):
        identity=dict(company='Fictional Zone Check',title='Software Intern',requisition='TZ16-RECHECK')
        app=self.post('/api/application',dict(**identity,status='submitted',submitted_at='2026-11-01T10:00+08:00'))['application']
        data=dict(**identity,received_at='2026-11-30T08:00+08:00')
        original=self.post('/api/notice/preview',dict(**data,text='Interview invitation. Date/Time: 2026-12-02 14:00 HKT.'))
        first=self.post('/api/notice/apply',dict(token=original['token'],application_id=app['id']))['application']
        self.assertEqual(first['interview_at'],'2026-12-02T14:00+08:00')
        later={**data,'received_at':'2026-11-30T10:00+08:00'}
        preview=self.post('/api/notice/preview',dict(**later,text='Interview rescheduled. Date/Time: 2026-12-03T10:00-05:30Z.'))
        self.assertEqual(preview['match']['match_id'],app['id'])
        self.assertEqual(preview['notice']['interview_at'],'')
        self.assertEqual(preview['notice']['date_precision']['interview_at'],'unknown')
        self.assertIn('时区',preview['notice']['notes'])
        self.assertEqual(next(a for a in self.get('/api/state')['applications'] if a['id']==app['id'])['interview_at'],first['interview_at'])
        result=self.post('/api/notice/apply',dict(token=preview['token'],application_id=app['id']))
        self.assertEqual(result['application']['interview_at'],first['interview_at'])
        self.assertEqual(next(a for a in self.get('/api/state')['applications'] if a['id']==app['id'])['interview_at'],first['interview_at'])
        self.assertEqual(result['application']['date_precision']['interview_at'],first['date_precision']['interview_at'])
        history=self.get('/api/history?id='+str(app['id']))
        self.assertIn('时区',json.dumps(history,ensure_ascii=False))
        msg=EmailMessage()
        msg['Subject']='Interview rescheduled'
        msg['Date']='Mon, 30 Nov 2026 11:00:00 +0800'
        msg.set_content('Company: '+identity['company']+'\nRole: '+identity['title']+'\nJob ID: '+identity['requisition']+'\nInterview rescheduled. Date/Time: 2026-12-03T10:00-05:30Z.')
        mail=self.post('/api/notice/preview',dict(eml_base64=b64encode(msg.as_bytes()).decode()))
        self.assertEqual(mail['notice']['interview_at'],'')
        self.assertEqual(mail['notice']['date_precision']['interview_at'],'unknown')
        self.assertIn('时区',mail['notice']['notes'])
        for j,(suffix,expected) in enumerate((('-05:30','2026-12-03T23:30+08:00'),('Z','2026-12-03T18:00+08:00')),start=12):
            p=self.post('/api/notice/preview',{**data,'text':'Interview rescheduled. Date/Time: 2026-12-03T10:00'+suffix+'.','received_at':f'2026-11-30T{j}:00+08:00'})
            self.assertEqual(p['notice']['interview_at'],expected)
            self.assertEqual(p['notice']['date_precision']['interview_at'],'exact')
            after=self.post('/api/notice/apply',dict(token=p['token'],application_id=app['id']))['application']
            self.assertEqual(after['interview_at'],expected)
            self.assertEqual(after['date_precision']['interview_at'],'exact')

    def test_malformed_timezone_full_token_preserves_saved_dates(self):
        for index, suffix in enumerate(('GMT+5.5', 'UTC-3.5', 'UTC+05:30+01:00', 'UTC+05:30extra')):
            with self.subTest(suffix=suffix):
                field='deadline' if index == 3 else 'interview_at'
                identity=dict(company='Fictional Full Offset', title='Software Intern', requisition=f'TZ16-FULL-{index}')
                app=self.post('/api/application',dict(**identity,status='submitted'))['application']
                data=dict(**identity,received_at='2026-11-30T08:00+08:00')
                if field == 'interview_at':
                    old=self.post('/api/notice/preview',dict(**data,text='Interview invitation. Date/Time: 2026-12-02 14:00 HKT.'))
                    app=self.post('/api/notice/apply',dict(token=old['token'],application_id=app['id']))['application']
                original=app[field]
                self.assertEqual(original, '2026-12-02T14:00+08:00' if field=='interview_at' else '')
                lead='Online assessment. Deadline: ' if field=='deadline' else 'Interview rescheduled. Date/Time: '
                notice=self.post('/api/notice/preview',dict(**identity,received_at='2026-11-30T10:00+08:00',
                    text=lead+'2026-12-03 10:00 '+suffix+'.'))
                self.assertEqual(notice['match']['match_id'],app['id'])
                self.assertEqual(notice['notice'][field],'')
                self.assertEqual(notice['notice']['date_precision'][field],'unknown')
                self.assertIn('时区',notice['notice']['notes'])
                result=self.post('/api/notice/apply',dict(token=notice['token'],application_id=app['id']))
                self.assertEqual(result['application'][field],original)
                current=next(a for a in self.get('/api/state')['applications'] if a['id']==app['id'])
                self.assertEqual(current[field],original)
                self.assertIn('时区',json.dumps(self.get('/api/history?id='+str(app['id'])),ensure_ascii=False))

    def test_space_separated_invitation_timezone_paste_eml_and_calendar(self):
        cases = (
            ('2027-01-06 18:30Z', '2027-01-07T02:30+08:00', '20270106T183000Z', 'exact'),
            ('2027-01-06 18:30+00:00', '2027-01-07T02:30+08:00', '20270106T183000Z', 'exact'),
            ('2027-01-06 18:30+0530', '2027-01-06T21:00+08:00', '20270106T130000Z', 'exact'),
            ('2027-01-06T18:30Z', '2027-01-07T02:30+08:00', '20270106T183000Z', 'exact'),
            ('2027-01-06 18:30 UTC', '2027-01-07T02:30+08:00', '20270106T183000Z', 'exact'),
            ('2027-01-06 14:00-15:00 HKT', '2027-01-06T14:00+08:00', '20270106T060000Z', 'exact'),
            ('2027-01-06 14:00-15:00', '2027-01-06T14:00+08:00', '20270106T060000Z', 'estimated'),
            ('2027-01-06T18:30-04:00', '2027-01-07T06:30+08:00', '20270106T223000Z', 'exact'),
            ('2027-01-06 18:30Z+03:00', '', '', 'unknown'),
            ('2027-01-06 18:30+00:00Z', '', '', 'unknown'),
            ('2027-01-06 18:30+08:60', '', '', 'unknown'),
            ('2027-01-06T18:30+08:60', '', '', 'unknown'),
            ('2027-01-06', '2027-01-06', '20270106', 'date'),
        )
        title = 'Software Engineering Intern'
        for i, (clock, local, utc, precision) in enumerate(cases):
            for channel in ('paste', 'eml'):
                with self.subTest(clock=clock, channel=channel):
                    company = f'Fictional Harbour TZ {i} {channel}'
                    a, b = [
                        self.post('/api/application', dict(company=company, title=title, requisition=req,
                                  status='submitted', submitted_at='2026-12-01T08:00+08:00'))['application']
                        for req in ('A100', 'B100')
                    ]
                    body = (f'Company: {company}\nRole: {title}\nJob ID: A100\n'
                            f'Interview invitation. Date/Time: {clock}.')
                    if channel == 'eml':
                        message = EmailMessage()
                        message['Subject'] = 'Interview invitation'
                        message['Date'] = 'Sat, 19 Dec 2026 09:00:00 +0000'
                        message['From'] = 'jobs@example.invalid'
                        message.set_content(body)
                        data = dict(eml_base64=b64encode(message.as_bytes()).decode())
                    else:
                        data = dict(text=body, company=company, title=title,
                                    requisition='A100', received_at='2026-12-19T09:00Z')
                    preview = self.post('/api/notice/preview', data)
                    applications = self.get('/api/state')['applications']
                    self.assertIn(a, applications)
                    self.assertIn(b, applications)
                    self.assertEqual(self.store.history(a['id']), [])
                    self.assertEqual(preview['match']['match_id'], a['id'])
                    self.assertEqual(preview['notice']['interview_at'], local)
                    self.assertEqual(preview['notice']['date_precision']['interview_at'], precision)
                    if not local:
                        self.assertIn('时区', preview['notice']['notes'])
                    result = self.post('/api/notice/apply', dict(token=preview['token'], application_id=a['id']))
                    self.assertEqual(result['application']['interview_at'], local)
                    self.assertIn(b, self.get('/api/state')['applications'])
                    self.assertEqual(self.store.history(b['id']), [])
                    if utc:
                        with urlopen(self.url + f'/api/calendar?id={a["id"]}', timeout=4) as response:
                            key = 'DTSTART;VALUE=DATE' if len(utc) == 8 else 'DTSTART'
                            self.assertIn(f'{key}:{utc}', response.read().decode())

    def test_valid_offset_followed_by_description_paste_and_eml(self):
        cases=(
            ('2026-12-03 10:00 GMT+05:30 - video interview.', '2026-12-03T12:30+08:00'),
            ('2026-12-03T10:00Z - video interview.', '2026-12-03T18:00+08:00'),
            ('2026-12-03 10:00 GMT+05:30 - 30 minute video interview.', '2026-12-03T12:30+08:00'),
            ('2026-12-03 10:00 GMT+05:30 - 30分钟视频面试', '2026-12-03T12:30+08:00'),
            ('2026-12-03 10:00 GMT+05:30 - 30min video interview', '2026-12-03T12:30+08:00'),
            ('2026-12-03 10:00 GMT+05:30 - 0300', ''),
            ('2026-12-03 10:00 GMT+05:30 -01:00.', ''),
            ('2026-12-03 10:00 GMT+05:30 UTC+01:00.', ''),
            ('2026-12-03T10:00+05:30 UTC+01:00', ''),
            ('2026-12-03T10:00 UTC+01:00 +05:30', ''),
            ('2026-12-03T10:00+05:30', '2026-12-03T12:30+08:00'),
            ('2026-12-03T10:00 UTC+01:00', '2026-12-03T17:00+08:00'),
        )
        for index,(stamp,expected) in enumerate(cases):
            for entry in ('paste','eml'):
                with self.subTest(entry=entry,stamp=stamp):
                    identity=dict(company='Fictional Video Interview',title='Software Intern',requisition=f'TZ16-VIDEO-{index}-{entry}')
                    app=self.post('/api/application',dict(**identity,status='submitted',submitted_at='2026-11-01T10:00+08:00'))['application']
                    original=self.post('/api/notice/preview',dict(**identity,received_at='2026-11-30T08:00+08:00',
                        text='Interview invitation. Date/Time: 2026-12-02 14:00 HKT.'))
                    old=self.post('/api/notice/apply',dict(token=original['token'],application_id=app['id']))['application']
                    self.assertEqual(old['interview_at'],'2026-12-02T14:00+08:00')
                    text='Interview rescheduled. Date/Time: '+stamp
                    if entry=='eml':
                        msg=EmailMessage()
                        msg['Subject']='Interview rescheduled'
                        msg['Date']='Mon, 30 Nov 2026 10:00:00 +0800'
                        msg.set_content('Company: '+identity['company']+'\nRole: '+identity['title']+'\nJob ID: '+identity['requisition']+'\n'+text)
                        data=dict(eml_base64=b64encode(msg.as_bytes()).decode())
                    else:
                        data=dict(**identity,received_at='2026-11-30T10:00+08:00',text=text)
                    preview=self.post('/api/notice/preview',data)
                    self.assertEqual(preview['match']['match_id'],app['id'])
                    self.assertEqual(preview['notice']['interview_at'],expected)
                    self.assertEqual(preview['notice']['date_precision']['interview_at'],'exact' if expected else 'unknown')
                    if expected:
                        self.assertNotIn('时区',preview['notice']['notes'])
                    else:
                        self.assertIn('时区',preview['notice']['notes'])
                    current=next(a for a in self.get('/api/state')['applications'] if a['id']==app['id'])
                    self.assertEqual(current['interview_at'],old['interview_at'])
                    confirmed=self.post('/api/notice/apply',dict(token=preview['token'],application_id=app['id']))['application']
                    self.assertEqual(confirmed['interview_at'],expected or old['interview_at'])
                    current=next(a for a in self.get('/api/state')['applications'] if a['id']==app['id'])
                    self.assertEqual(current['interview_at'],confirmed['interview_at'])
                    self.assertEqual(current['date_precision']['interview_at'],'exact')

    def test_interview_alternative_with_an_inferred_zone_preserves_saved_slot(self):
        for mode in ('paste', 'eml'):
            with self.subTest(mode=mode):
                identity = dict(company='Fictional Inlet', title='Analyst Intern', requisition='ALT-'+mode)
                existing = self.post('/api/application', dict(**identity, status='interview',
                    submitted_at='2026-12-01 09:00', interview_at='2026-12-18 15:00', interview_reply_by='2026-12-17'))['application']
                text = ('Interview rescheduled.\nDate/Time: 2026-12-19 15:00 HKT or 2026-12-20 14:00.\n'
                        'Please reply by 2026-12-16 22:00 HKT.')
                if mode == 'eml':
                    msg = EmailMessage()
                    msg['Subject'] = 'Interview rescheduled'
                    msg['Date'] = 'Wed, 16 Dec 2026 18:00:00 +0800'
                    msg.set_content(f"Company: {identity['company']}\nRole: {identity['title']}\n"
                                    f"Job ID: {identity['requisition']}\n" + text)
                    data = dict(eml_base64=b64encode(msg.as_bytes()).decode())
                else:
                    data = dict(**identity, text=text, received_at='2026-12-16T18:00+08:00')
                preview = self.post('/api/notice/preview', data)
                self.assertEqual(preview['notice']['interview_at'], '')
                self.assertIn('多个可能的面试时间', preview['notice']['notes'])
                self.assertEqual(preview['notice']['interview_reply_by'], '2026-12-16T22:00+08:00')
                applied = self.post('/api/notice/apply', dict(token=preview['token'], application_id=existing['id']))
                self.assertEqual(applied['application']['interview_at'], existing['interview_at'])
                self.assertEqual(applied['application']['interview_reply_by'], '2026-12-16T22:00+08:00')
                with urlopen(self.url+f"/api/calendar?id={existing['id']}", timeout=4) as response:
                    calendar = response.read().decode()
                self.assertIn('DTSTART:20261218T070000Z', calendar)
                self.assertNotIn('DTSTART:20261219T070000Z', calendar)

    def test_local_interview_alternative_rework_preserves_calendar_and_reply_deadline(self):
        cases = (
            ('verb1', '面试时间：2026-12-19 15:00 HKT，或改为 2026-12-20 14:00 HKT，请二选一。', '', ('paste', 'eml')),
            ('verb2', '面试改期，请选择 2026-12-19 15:00 HKT 或改到 2026-12-20 14:00。', '', ('paste',)),
            ('adjacent', '面试时间：2026年12月19日15:00 香港时间 或 2026年12月19日16:00 香港时间。', '', ('paste', 'eml')),
            ('mixed', '面试时间：2026-12-19 07:00 UTC或2026-12-19 07:00 HKT。', '', ('paste', 'eml')),
            ('same', '面试时间：2026-12-19 07:00 UTC或2026-12-19 15:00 HKT。', '2026-12-19T15:00+08:00', ('paste', 'eml')),
            ('single', '面试时间：2026年12月19日15:00 香港时间。', '2026-12-19T15:00+08:00', ('paste', 'eml')),
            ('confirmed', '面试时间：原定2026年12月18日15:00 香港时间，现改为2026年12月19日15:00 香港时间。', '2026-12-19T15:00+08:00', ('paste', 'eml')),
        )
        shared = dict(company='Fictional Rework Lab', title='Analyst Intern')
        control = self.post('/api/application', dict(**shared, requisition='REWORK-CONTROL',
                        status='interview', interview_at='2026-12-21T10:00+08:00'))['application']
        for case, line, new_slot, modes in cases:
            for mode in modes:
                with self.subTest(case=case, mode=mode):
                    identity = dict(**shared, requisition=f'REWORK-{case}-{mode}')
                    before = self.post('/api/application', dict(**identity, status='interview',
                        submitted_at='2026-12-01', interview_at='2026-12-18T15:00+08:00',
                        interview_reply_by='2026-12-17'))['application']
                    text = line + '\nPlease reply by 2026-12-16 22:00 HKT.'
                    if mode == 'eml':
                        message = EmailMessage()
                        message['Subject'] = 'Interview rescheduled'
                        message['Date'] = 'Wed, 16 Dec 2026 18:00:00 +0800'
                        message.set_content(f"Company: {identity['company']}\nRole: {identity['title']}\n"
                                            f"Job ID: {identity['requisition']}\n" + text)
                        data = dict(eml_base64=b64encode(message.as_bytes()).decode())
                    else:
                        data = dict(**identity, text=text, received_at='2026-12-16T18:00+08:00')
                    preview = self.post('/api/notice/preview', data)
                    self.assertEqual(preview['match']['match_id'], before['id'])
                    self.assertEqual(preview['notice']['interview_at'], new_slot)
                    self.assertEqual('多个可能的面试时间' in preview['notice']['notes'], not new_slot)
                    applied = self.post('/api/notice/apply', dict(token=preview['token'], application_id=before['id']))
                    self.assertEqual(applied['application']['interview_at'], new_slot or before['interview_at'])
                    self.assertEqual(applied['application']['interview_reply_by'], '2026-12-16T22:00+08:00')
                    with urlopen(self.url+f"/api/calendar?id={before['id']}", timeout=4) as response:
                        calendar = response.read().decode()
                    self.assertIn('DTSTART:20261219T070000Z' if new_slot else 'DTSTART:20261218T070000Z', calendar)
                    self.assertIn('DTSTART:20261216T140000Z', calendar)
                    self.assertNotIn('DTSTART;VALUE=DATE:', calendar)
        self.assertEqual(next(a for a in self.get('/api/state')['applications'] if a['id'] == control['id']), control)

    def test_interview_inline_reply_timezone_cannot_shift_calendar_slot(self):
        identity = dict(company='Fictional Inline RSVP', title='Analyst Intern', requisition='INLINE-RSVP-1')
        app = self.post('/api/application', dict(identity, status='submitted',
                        submitted_at='2026-11-20T10:00+08:00'))['application']
        preview = self.post('/api/notice/preview', dict(identity, received_at='2026-11-29T10:00+08:00',
            text='Interview invitation. Date/Time: 2026-12-03 09:00, RSVP by 2026-12-02 10:00 UTC.'))
        self.assertEqual(preview['match']['match_id'], app['id'])
        expected = {'interview_at': '2026-12-03T09:00+08:00',
                    'interview_reply_by': '2026-12-02T18:00+08:00'}
        for field, value in expected.items():
            self.assertEqual(preview['notice'][field], value)
        before = next(a for a in self.get('/api/state')['applications'] if a['id'] == app['id'])
        self.assertFalse(before['interview_at'])
        confirmed = self.post('/api/notice/apply', dict(token=preview['token'], application_id=app['id']))
        for field, value in expected.items():
            self.assertEqual(confirmed['application'][field], value)
        current = next(a for a in self.get('/api/state')['applications'] if a['id'] == app['id'])
        self.assertEqual(current['date_precision']['interview_at'], 'estimated')
        self.assertEqual(current['date_precision']['interview_reply_by'], 'exact')
        with urlopen(self.url+f'/api/calendar?id={app["id"]}', timeout=4) as response:
            calendar = response.read().decode('utf-8')
        self.assertIn('DTSTART:20261203T010000Z', calendar)
        self.assertIn('DTSTART:20261202T100000Z', calendar)

    def test_eml_draft_cannot_be_imported_as_employer_receipt(self):
        company, title = 'Fictional Harbour Receipt Lab', 'Software Engineering Intern'
        a, b = [self.post('/api/application', dict(company=company, title=title,
                    requisition=req, status='submitted', submitted_at='2026-12-01T09:00+08:00'))['application']
                for req in ('HK-A17', 'HK-B18')]

        def make_eml(body, marker=None, sender='hiring@example.invalid'):
            msg = EmailMessage()
            msg['Subject'] = 'Application update'
            msg['From'] = sender
            msg['Date'] = 'Sat, 19 Dec 2026 10:08:00 +0000'
            if marker is not None:
                msg['X-Unsent'] = marker
            msg.set_content(f'Company: {company}\nRole: {title}\n{body}')
            return {'eml_base64': b64encode(msg.as_bytes()).decode()}

        def snapshot():
            state = self.get('/api/state')
            return (state['applications'], state['today'], state['notifications'],
                    self.store.history(a['id']), self.store.history(b['id']))

        before = snapshot()
        text = 'Your application for Software Engineering Intern was submitted. Thank you for applying.'
        for suspect in (make_eml(text), make_eml('Job ID: HK-A17\nJob ID: HK-B18\n'+text),
                        make_eml('Job ID: HK-B18\nI am applying for the internship. My CV is attached.',
                                 sender='candidate@example.invalid')):
            with self.subTest(suspect=suspect):
                preview = self.post('/api/notice/preview', suspect)
                self.assertIsNone(preview['match']['match_id'])
                self.assertTrue(preview['notice']['requires_review'])
        draft = self.post('/api/notice/preview', make_eml('Job ID: HK-B18\n'+text, marker='1'))
        self.assertIsNone(draft['match']['match_id'])
        self.assertTrue(draft['notice']['requires_review'])
        self.assertFalse(draft['notice']['has_explicit_status'])
        self.assertTrue(any('未发送' in warning for warning in draft['notice']['warnings']))
        self.assertEqual(snapshot(), before)
        for override in ({}, {'review_confirmed': True, 'status': 'waiting'}):
            error = self.post('/api/notice/apply', dict(token=draft['token'],
                              application_id=b['id'], overrides=override), expect=400)
            self.assertIn('未发送', error['error'])
        self.assertEqual(snapshot(), before)

        actual_receipt = make_eml('Job ID: HK-A17\n'+text, marker='0')
        received = self.post('/api/notice/preview', actual_receipt)
        self.assertEqual(received['match']['match_id'], a['id'])
        self.assertFalse(received['notice']['requires_review'])
        self.assertEqual(snapshot(), before)
        applied = self.post('/api/notice/apply', dict(token=received['token'], application_id=a['id']))
        self.assertTrue(applied['applied'])
        self.assertEqual(applied['application']['status'], 'waiting')
        after = snapshot()
        self.assertEqual((len(after[3]), len(after[4])), (1, 0))
        self.assertIn(b, after[0])
        repeated = self.post('/api/notice/preview', actual_receipt)
        result = self.post('/api/notice/apply', dict(token=repeated['token'], application_id=a['id']))
        self.assertTrue(result['duplicate'])
        self.assertEqual(snapshot(), after)

    def test_conditional_material_rejection_is_not_a_closed_application(self):
        company, title = 'Fictional Material Deadline Lab', 'Software Intern'
        variants = [
            'Your application will be unsuccessful if you do not submit your transcript by 2027-01-15 18:00 HKT.',
            'Your application will be unsuccessful unless you submit your transcript by 2027-01-15 18:00 HKT.',
            'You will not be shortlisted if you fail to upload your transcript by 2027-01-15 18:00 HKT.',
            'Your application was received. Your application may be unsuccessful if you do not submit your transcript by 2027-01-15 18:00 HKT.',
            'Your application will be unsuccessful\nif you do not submit your transcript by 2027-01-15 18:00 HKT.',
            'Your application will be unsuccessful if\nyou do not submit your transcript by 2027-01-15 18:00 HKT.',
            'Your application will be unsuccessful\nunless you submit your transcript by 2027-01-15 18:00 HKT.',
            'Your application will be unsuccessful if you do not submit your transcript\nby 2027-01-15 18:00 HKT.',
            'Your application will be unsuccessful<br>if you do not submit your transcript by 2027-01-15 18:00 HKT.',
        ]
        # Reproduce every possible single soft wrap in three original sentences,
        # as both actual text/plain and HTML br, retaining the entire condition.
        for sentence in variants[:3]:
            for index, ch in enumerate(sentence):
                if ch == ' ':
                    variants.extend(sentence[:index] + spacer + sentence[index+1:]
                                    for spacer in ('\n', '<br>'))
        for i, wording in enumerate(variants):
            with self.subTest(wording=wording):
                a, b = [self.post('/api/application', dict(company=company, title=title,
                         requisition=req, status='interview', submitted_at='2026-12-01',
                         interview_at='2099-01-20 15:00', interview_reply_by='2099-01-18'))['application']
                        for req in (f'MAT-{i}-A', f'MAT-{i}-B')]
                def eml(body, suffix):
                    msg = EmailMessage()
                    msg['Subject'] = 'Recruitment documents'
                    msg['From'] = 'hiring@example.invalid'
                    msg['Date'] = 'Tue, 22 Dec 2026 06:08:00 +0000'
                    msg['Message-ID'] = f'<materials-{i}-{suffix}@example.invalid>'
                    if '<br>' in body:
                        msg.set_content(f'<div>Company: {company}</div><div>Role: {title}</div>'
                                        f'<div>Job ID: {a["requisition"]}</div><p>{body}</p>', subtype='html')
                    else:
                        msg.set_content(f'Company: {company}\nRole: {title}\nJob ID: {a["requisition"]}\n{body}')
                    return {'eml_base64': b64encode(msg.as_bytes()).decode()}
                def snapshot():
                    state = self.get('/api/state')
                    return (state['applications'], state['today'], state['notifications'],
                            self.store.history(a['id']), self.store.history(b['id']))

                before = snapshot()
                data = eml(wording, 'warning')
                p = self.post('/api/notice/preview', data)
                self.assertEqual(snapshot(), before)
                n = p['notice']
                self.assertTrue(n['requires_review'])
                self.assertFalse(n['has_explicit_status'])
                self.assertNotEqual(n['status'], 'closed')
                self.assertFalse(n['deadline'])
                self.assertIsNone(p['match']['match_id'])
                self.assertTrue(any('条件性' in w for w in n['warnings']))
                self.assertTrue(any('2027-01-15 18:00 HKT' in e['quote'] and 'transcript' in e['quote'] for e in n['evidence']))
                self.post('/api/notice/apply', dict(token=p['token'], application_id=a['id']), expect=400)
                self.assertEqual(snapshot(), before)
                r = self.post('/api/notice/apply', dict(token=p['token'], application_id=a['id'],
                              overrides={'review_confirmed': True}))
                self.assertFalse(r['applied'])
                self.assertEqual(r['application'], a)
                after = snapshot()
                self.assertEqual(after[:3], before[:3])
                self.assertEqual((len(after[3]),len(after[4])),(1,0))
                self.assertIn('2027-01-15 18:00 HKT',after[3][0]['notes'])
                p = self.post('/api/notice/preview', data)
                self.assertTrue(self.post('/api/notice/apply', dict(token=p['token'], application_id=a['id'],
                    overrides={'review_confirmed': True}))['duplicate'])
                self.assertEqual(snapshot(), after)
                # A separate Store instance proves the original interview dates
                # and the evidence survive a fresh database read, not just preview.
                reopened = Store(Path(self.folder.name)/'app.sqlite3')
                self.assertIn('2027-01-15 18:00 HKT', reopened.history(a['id'])[0]['notes'])
                self.assertEqual([x for x in reopened.state()['applications'] if x['id'] in (a['id'], b['id'])],
                                 [x for x in after[0] if x['id'] in (a['id'], b['id'])])
                # A definitive past-tense rejection is not conditional just
                # because the next sentence offers a future application.
                p = self.post('/api/notice/preview', eml('Your application was unsuccessful. If you wish to apply again, contact us.', 'rejection'))
                self.assertEqual(p['notice']['status'], 'closed')
                self.assertFalse(p['notice']['requires_review'])
                self.assertEqual(p['match']['match_id'], a['id'])
                closed = self.post('/api/notice/apply', dict(token=p['token'], application_id=a['id']))
                self.assertEqual(closed['application']['status'], 'closed')
                self.assertIn(b, snapshot()[0])

    def test_pasted_wrapped_conditional_rejection_preserves_history_and_dates(self):
        sentence = 'Your application will be unsuccessful if you do not submit your transcript by 2027-01-15 18:00 HKT.'
        bodies = ['Your application will be unsuccessful\nif you do not submit your transcript\n'
                  'by 2027-01-15 18:00 HKT.']
        for gap in ('your transcript', 'by 2027', '15 18:00', '18:00 HKT'):
            bodies.append(sentence.replace(gap, gap.replace(' ', '\n', 1), 1))
        for index, body in enumerate(bodies):
            with self.subTest(body=body):
                company, title = f'Fictional Pasted Warning Lab {index}', 'Software Intern'
                a, b = [self.post('/api/application', dict(company=company, title=title,
                         requisition=req, status='interview', submitted_at='2026-12-01',
                         interview_at='2099-01-20 15:00', interview_reply_by='2099-01-18'))['application']
                        for req in (f'PASTE-{index}-A', f'PASTE-{index}-B')]
                text = f'Company: {company}\nRole: {title}\nJob ID: {a["requisition"]}\n{body}'
                before = self.get('/api/state')
                p = self.post('/api/notice/preview', dict(text=text, received_at='2026-12-22T12:00+08:00'))
                self.assertTrue(p['notice']['requires_review'])
                self.assertFalse(p['notice']['has_explicit_status'])
                self.assertFalse(p['notice']['deadline'])
                self.assertIsNone(p['match']['match_id'])
                self.assertTrue(any(sentence.rstrip('.') in e['quote'] for e in p['notice']['evidence']))
                self.post('/api/notice/apply', dict(token=p['token'], application_id=a['id']), expect=400)
                self.assertEqual(self.get('/api/state')['applications'], before['applications'])
                self.assertFalse(self.post('/api/notice/apply', dict(token=p['token'], application_id=a['id'],
                                   overrides={'review_confirmed': True}))['applied'])
                after = self.get('/api/state')
                for field in ('applications', 'today', 'notifications'):
                    self.assertEqual(after[field], before[field])
                reopened = Store(Path(self.folder.name)/'app.sqlite3')
                self.assertIn(sentence.rstrip('.'), reopened.history(a['id'])[0]['notes'])
                self.assertFalse(reopened.history(b['id']))
                again = self.post('/api/notice/preview', dict(text=text, received_at='2026-12-22T12:00+08:00'))
                self.assertTrue(self.post('/api/notice/apply', dict(token=again['token'], application_id=a['id'],
                                   overrides={'review_confirmed': True}))['duplicate'])
                self.assertEqual(len(reopened.history(a['id'])), 1)

    def test_pasted_conflicting_recruitment_numbers_require_review(self):
        for mode in ('manual-conflict', 'multiple-body', 'matching-control', 'assessment-conflict'):
            with self.subTest(mode=mode):
                company, title = 'Fictional Paste Identity ' + mode, 'Software Intern'
                a, b = [self.post('/api/application', dict(company=company, title=title,
                    requisition=req, status='interview', submitted_at='2026-12-01',
                    interview_at='2027-01-20 15:00', interview_reply_by='2027-01-18 14:00'))['application']
                    for req in ('PASTE-A', 'PASTE-B')]
                text = f'Company: {company}\nRole: {title}\nJob ID: PASTE-A\n'
                if mode in ('multiple-body', 'assessment-conflict'):
                    text += 'Job ID: PASTE-B\n'
                text += ('Online assessment invitation. Complete by 2027-01-15 18:00 HKT.'
                    if mode == 'assessment-conflict' else 'Your application was unsuccessful.')
                if mode == 'matching-control':
                    text += '\n> Job ID: PASTE-B'
                data = dict(text=text, received_at='2026-12-22T12:00+08:00')
                if mode in ('manual-conflict', 'matching-control'):
                    data['requisition'] = 'PASTE-B' if mode == 'manual-conflict' else 'ＰＡＳＴＥ－Ａ'
                def snapshot():
                    state = self.get('/api/state')
                    return tuple(state[k] for k in ('applications','today','notifications'))
                before = snapshot()
                p = self.post('/api/notice/preview', data)
                self.assertEqual(snapshot(), before)
                if mode == 'matching-control':
                    self.assertEqual(p['match']['match_id'], a['id'])
                    self.assertEqual(p['notice']['status'], 'closed')
                    self.assertEqual(self.post('/api/notice/apply', dict(token=p['token'], application_id=a['id']))['application']['status'], 'closed')
                    self.assertFalse(self.store.history(b['id']))
                    continue
                self.assertIsNone(p['match']['match_id'])
                self.assertTrue(p['notice']['requires_review'])
                self.assertFalse(p['notice']['has_explicit_status'])
                self.assertEqual(p['notice']['status'], 'waiting')
                self.assertFalse(p['notice']['interview_at'])
                self.assertIn('PASTE-A', str(p['notice']['evidence']))
                self.assertIn('PASTE-B', str(p['notice']['evidence']))
                self.post('/api/notice/apply', dict(token=p['token'], application_id=b['id']), expect=400)
                self.assertEqual(snapshot(), before)
                self.assertFalse(self.store.history(a['id']))
                self.assertFalse(self.store.history(b['id']))
                result = self.post('/api/notice/apply', dict(token=p['token'], application_id=a['id'], overrides={'review_confirmed': True}))
                self.assertFalse(result['applied'])
                self.assertEqual(snapshot(), before)
                self.assertEqual(len(self.store.history(a['id'])), 1)
                self.assertFalse(self.store.history(b['id']))
                self.assertIn('PASTE-B', self.store.history(a['id'])[0]['notes'])
                again = self.post('/api/notice/preview', data)
                self.assertTrue(self.post('/api/notice/apply', dict(token=again['token'], application_id=a['id'], overrides={'review_confirmed':True}))['duplicate'])
                self.assertEqual(len(self.store.history(a['id'])), 1)

    def test_pasted_unpunctuated_recruitment_numbers_require_review(self):
        for mode, first, second, manual, assessment in (
            ('manual-conflict', 'Job ID 12345', '', '67890', False),
            ('mixed-body', 'Job ID: 12345', 'Job ID 67890', '', False),
            ('multiple-body', 'Job ID 12345', 'Job ID 67890', '', False),
            ('repeated-body', '\n'.join(['Job ID 12345'] * 12), '', '67890', False),
            ('vacancy', 'Vacancy ID 12345', '', '67890', False),
            ('requisition', 'Requisition Number 12345', '', '67890', False),
            ('assessment-conflict', 'Job ID 12345', '', '67890', True),
            ('matching-control', 'Job ID 12345', '', '１２３４５', False),
            ('standalone-control', 'Job ID 12345', '', '', False),
        ):
            with self.subTest(mode=mode):
                company, title = 'Fictional Paste Identity ' + mode, 'Software Intern'
                a, b = [self.post('/api/application', dict(company=company, title=title,
                    requisition=req, status='interview', submitted_at='2026-12-01',
                    interview_at='2027-01-20 15:00', interview_reply_by='2027-01-18 14:00'))['application']
                    for req in ('12345', '67890')]
                text = f'Company: {company}\nRole: {title}\n{first}\n'
                if second:
                    text += second + '\n'
                text += ('Online assessment invitation. Complete by 2027-01-15 18:00 HKT.'
                    if assessment else 'Your application was unsuccessful.')
                if mode == 'matching-control':
                    text += '\n> Job ID 67890\nhttps://example.invalid/job/67890\nRecommended jobs\nJob ID 67890'
                data = dict(text=text, received_at='2026-12-22T12:00+08:00', requisition=manual)
                def snapshot():
                    state = self.get('/api/state')
                    return tuple(state[k] for k in ('applications','today','notifications'))
                before = snapshot()
                p = self.post('/api/notice/preview', data)
                self.assertEqual(snapshot(), before)
                if mode.endswith('-control'):
                    self.assertEqual(p['match']['match_id'], a['id'])
                    self.assertEqual(p['notice']['status'], 'closed')
                    self.assertEqual(self.post('/api/notice/apply', dict(token=p['token'], application_id=a['id']))['application']['status'], 'closed')
                    self.assertFalse(self.store.history(b['id']))
                    continue
                self.assertIsNone(p['match']['match_id'])
                self.assertTrue(p['notice']['requires_review'])
                self.assertFalse(p['notice']['has_explicit_status'])
                self.assertEqual(p['notice']['status'], 'waiting')
                self.assertFalse(p['notice']['interview_at'])
                self.assertFalse(p['notice']['deadline'])
                self.assertFalse(p['notice']['interview_reply_by'])
                self.assertIn('12345', str(p['notice']['evidence']))
                self.assertIn('67890', str(p['notice']['evidence']))
                self.post('/api/notice/apply', dict(token=p['token'], application_id=b['id']), expect=400)
                self.assertEqual(snapshot(), before)
                self.assertFalse(self.store.history(a['id']))
                self.assertFalse(self.store.history(b['id']))
                result = self.post('/api/notice/apply', dict(token=p['token'], application_id=a['id'], overrides={'review_confirmed': True}))
                self.assertFalse(result['applied'])
                self.assertEqual(snapshot(), before)
                self.assertEqual(len(self.store.history(a['id'])), 1)
                self.assertFalse(self.store.history(b['id']))
                self.assertIn('67890', self.store.history(a['id'])[0]['notes'])
                again = self.post('/api/notice/preview', data)
                self.assertTrue(self.post('/api/notice/apply', dict(token=again['token'], application_id=a['id'], overrides={'review_confirmed':True}))['duplicate'])
                self.assertEqual(len(self.store.history(a['id'])), 1)
                reopened = Store(Path(self.folder.name)/'app.sqlite3')
                self.assertEqual(len(reopened.history(a['id'])), 1)
                self.assertFalse(reopened.history(b['id']))

    def test_pasted_wrapped_and_punctuated_recruitment_fields(self):
        cases = [(f'{label!r}/{gap!r}/{end!r}', label + gap + '12345' + end, '', False)
                 for label in ('Job ID', 'Vacancy ID', 'Requisition Number')
                 for gap in (' ', '\t', '\n', ':\n')
                 for end in ('', '.', '。')]
        cases += [
            ('mixed body', 'Job ID: 12345\nJob ID\n67890', '', False),
            ('both split', 'Job ID\n12345\nJob ID\n67890', '', False),
            ('punctuated pair', 'Job ID: 12345.\nJob ID 67890。', '', False),
            ('assessment', 'Job ID\n12345', '67890', True),
            ('assessment dual', 'Job ID: 12345\nJob ID\n67890', '', True),
        ]
        for index, (mode, field, override, assessment) in enumerate(cases):
            with self.subTest(mode=mode):
                company, title = f'Fictional Wrapped Requisition {index}', 'Software Intern'
                a, b = [self.post('/api/application', dict(company=company, title=title,
                    requisition=req, status='interview', submitted_at='2026-12-01',
                    interview_at='2027-01-20 15:00', interview_reply_by='2027-01-18 14:00'))['application']
                    for req in ('12345', '67890')]
                outcome = ('Online assessment invitation. Complete by 2027-01-15 18:00 HKT.'
                           if assessment else 'Your application was unsuccessful.')
                data = dict(text=f'Company: {company}\nRole: {title}\n{field}\n{outcome}',
                            received_at='2026-12-22T12:00+08:00')
                def snapshot():
                    state = self.get('/api/state')
                    return tuple(state[k] for k in ('applications', 'today', 'notifications'))
                before = snapshot()
                if index < 36:
                    single = self.post('/api/notice/preview', data)
                    self.assertEqual(single['match']['match_id'], a['id'])
                    self.assertFalse(single['notice'].get('requires_review', False))
                    self.assertEqual(single['notice']['requisition'], '12345')
                    data['requisition'] = '67890'
                elif override:
                    data['requisition'] = override
                p = self.post('/api/notice/preview', data)
                self.assertEqual(snapshot(), before)
                self.assertIsNone(p['match']['match_id'])
                self.assertTrue(p['notice'].get('requires_review', False))
                self.assertFalse(p['notice']['has_explicit_status'])
                self.assertEqual(p['notice']['status'], 'waiting')
                for k in ('interview_at', 'interview_reply_by', 'deadline', 'next_action'):
                    self.assertFalse(p['notice'][k])
                ids = {e['value'] for e in p['notice']['evidence'] if e['field'] == 'requisition'}
                self.assertEqual(ids, {'12345', '67890'})
                self.post('/api/notice/apply', dict(token=p['token'], application_id=b['id']), expect=400)
                self.assertEqual(snapshot(), before)
                self.assertFalse(self.store.history(a['id']))
                self.assertFalse(self.store.history(b['id']))
                confirmed = self.post('/api/notice/apply', dict(token=p['token'], application_id=a['id'],
                    overrides={'review_confirmed': True}))
                self.assertFalse(confirmed['applied'])
                self.assertEqual(snapshot(), before)
                again = self.post('/api/notice/preview', data)
                self.assertTrue(self.post('/api/notice/apply', dict(token=again['token'], application_id=a['id'],
                    overrides={'review_confirmed': True}))['duplicate'])
                reopened = Store(Path(self.folder.name)/'app.sqlite3')
                self.assertEqual(len(reopened.history(a['id'])), 1)
                self.assertFalse(reopened.history(b['id']))
                self.assertEqual([x for x in reopened.state()['applications'] if x['id'] in (a['id'], b['id'])],
                                 [x for x in before[0] if x['id'] in (a['id'], b['id'])])

        # Do not combine a standalone label with unrelated digits in a new
        # paragraph, after a quote, or inside a redacted URL / recommendation.
        for idx, line in enumerate(('Job ID\n\n67890', 'Job ID:\n\n67890',
                     'Job ID\n> obsolete quoted line\n67890',
                     'Job ID:\n> obsolete quoted line\n67890',
                     'Job ID https://example.invalid/job/67890',
                     '> Job ID\n> 67890', 'Recommended jobs\nJob ID\n67890',
                     'Job ID\nUnrelated reference 67890')):
            with self.subTest(boundary=line):
                company = 'Fictional Requisition Boundary ' + str(idx)
                a, b = [self.post('/api/application', dict(company=company, title='Software Intern',
                         requisition=req, status='interview', submitted_at='2026-12-01'))['application']
                        for req in ('12345', '67890')]
                body = f'Company: {company}\nRole: Software Intern\nJob ID\n１２３４５。\nYour application was unsuccessful.\n{line}'
                p = self.post('/api/notice/preview', dict(text=body, requisition='１２３４５',
                    received_at='2026-12-22T12:00+08:00'))
                self.assertFalse(p['notice'].get('requires_review', False))
                self.assertEqual(p['match']['match_id'], a['id'])
                self.assertEqual(p['notice']['requisition'], '１２３４５')
                self.assertFalse(self.store.history(b['id']))
                solo = self.post('/api/notice/preview', dict(text=body, received_at='2026-12-22T12:00+08:00'))
                self.assertEqual(solo['match']['match_id'], a['id'])
                self.assertFalse(solo['notice'].get('requires_review', False))

        for gap in ('\n\n', ':\n\n', '\n> quoted history\n'):
            with self.subTest(no_adjacent_value=gap):
                company = 'Fictional Missing Value ' + repr(gap)
                a, b = [self.post('/api/application', dict(company=company, title='Software Intern',
                    requisition=req, status='interview', submitted_at='2026-12-01'))['application']
                    for req in ('12345', '67890')]
                body = f'Company: {company}\nRole: Software Intern\nJob ID{gap}67890\nYour application was unsuccessful.'
                p = self.post('/api/notice/preview', dict(text=body, received_at='2026-12-22T12:00+08:00'))
                self.assertFalse(p['notice']['requisition'])
                self.assertIsNone(p['match']['match_id'])
                self.assertFalse(self.store.history(a['id']))
                self.assertFalse(self.store.history(b['id']))

    def test_pasted_requisition_legacy_explicit_field_parity(self):
        # Compare the previous identity grammar with the actual pasted notice
        # entry point for valid, uninterrupted field layouts. Do not enshrine
        # historical cross-paragraph/quoted matches.
        from itertools import product
        from tracker import _identity, parse_notice
        labels = {'Requisition': ('ID', 'Number', 'No', 'No.'),
                  'Job': ('ID', 'Reference', 'No', 'No.'),
                  'Vacancy': ('ID', 'Number')}
        recognized = 0
        for prefix, suffixes in labels.items():
            for suffix, gap, delimiter, value in product(
                    suffixes, (' ', '\t', '\n'),
                    (' ', ': ', ':\n', ' # ', '\n', '\n:\n', '\n: ', '\n# '),
                    ('12345', 'AB-12345', 'PASTE-A')):
                field = prefix + gap + suffix + delimiter + value
                if _identity(field, '', '', '')['requisition'] != value:
                    continue
                recognized += 1
                with self.subTest(field=field):
                    p = parse_notice('Company: Synthetic\nRole: Intern\n' + field
                                     + '\nYour application was unsuccessful.')
                    self.assertEqual(p['requisition'], value)
                    self.assertFalse(p.get('requires_review', False))
        self.assertEqual(recognized, 596)

    def test_pasted_multiword_requisition_labels_preserve_matching_and_review(self):
        # A PDF/email copy can put a line break inside the label as well as
        # before its number. Test the same explicit field in each workflow.
        formats = [(prefix, suffix, gap)
                   for prefix, suffix in [
                       ('Requisition', 'Number'), ('Requisition', 'ID'),
                       ('Requisition', 'No'), ('Requisition', 'No.'),
                       ('Job', 'ID'), ('Vacancy', 'ID')]
                   for gap in (' ', ': ', ':\n', '# ')]
        formats += [(prefix, suffix, gap)
                    for prefix, suffix in [('Job', 'Reference'), ('Job', 'No.'),
                                           ('Vacancy', 'Number')]
                    for gap in (': ', ':\n', '# ')]
        formats += [('Requisition', 'Number', gap) for gap in ('\n: ', '\n:\n', '\n# ')]
        formats += [('Job', 'Reference', gap) for gap in ('\n: ', '\n:\n', '\n# ')]
        for index, (prefix, suffix, gap) in enumerate(formats):
            with self.subTest(label=prefix, suffix=suffix, gap=gap):
                company, title = f'Fictional Split Label {index}', 'Software Intern'
                def add(req):
                    return self.post('/api/application', dict(company=company, title=title,
                        requisition=req, status='interview', submitted_at='2026-12-01',
                        interview_at='2027-01-20 15:00', interview_reply_by='2027-01-18 14:00'))['application']
                def sample(field, outcome='Your application was unsuccessful.', **kwargs):
                    return dict(text=f'Company: {company}\nRole: {title}\n{field}\n{outcome}',
                                received_at='2026-12-22T12:00+08:00', **kwargs)
                def snapshot():
                    state = self.get('/api/state')
                    return tuple(state[k] for k in ('applications', 'today', 'notifications'))
                b = add('67890')
                field = f'{prefix}\n{suffix}{gap}12345'
                before = snapshot()
                solo = self.post('/api/notice/preview', sample(field))
                self.assertEqual(snapshot(), before)
                self.assertEqual(solo['notice']['requisition'], '12345')
                self.assertIsNone(solo['match']['match_id'])
                self.assertFalse(self.store.history(b['id']))
                a = add('12345')
                before = snapshot()
                good = self.post('/api/notice/preview', sample(field))
                self.assertEqual(good['notice']['requisition'], '12345')
                self.assertEqual(good['match']['match_id'], a['id'])
                self.assertFalse(good['notice'].get('requires_review', False))
                self.assertEqual(snapshot(), before)
                # Distinct actual notice bodies ensure each confirmed history
                # is checked independently even when the manual ID is omitted.
                for case, data in [
                    ('manual', sample(field, requisition='67890')),
                    ('dual', sample(f'Job ID: 12345\n{prefix}\n{suffix}{gap}67890')),
                    ('assessment', sample(field, 'Online assessment invitation. Complete by 2027-01-15 18:00 HKT.', requisition='67890')),
                ]:
                    with self.subTest(workflow=case):
                        p = self.post('/api/notice/preview', data)
                        self.assertEqual(snapshot(), before)
                        self.assertIsNone(p['match']['match_id'])
                        self.assertTrue(p['notice']['requires_review'])
                        self.assertFalse(p['notice']['has_explicit_status'])
                        self.assertEqual(p['notice']['status'], 'waiting')
                        for k in ('interview_at', 'interview_reply_by', 'deadline', 'next_action'):
                            self.assertFalse(p['notice'][k])
                        self.assertEqual({e['value'] for e in p['notice']['evidence'] if e['field'] == 'requisition'}, {'12345', '67890'})
                        history_count = len(self.store.history(a['id']))
                        self.post('/api/notice/apply', dict(token=p['token'], application_id=b['id']), expect=400)
                        self.assertEqual(snapshot(), before)
                        self.assertFalse(self.store.history(b['id']))
                        self.assertFalse(self.post('/api/notice/apply', dict(token=p['token'], application_id=a['id'],
                            overrides={'review_confirmed': True}))['applied'])
                        again = self.post('/api/notice/preview', data)
                        self.assertTrue(self.post('/api/notice/apply', dict(token=again['token'], application_id=a['id'],
                            overrides={'review_confirmed': True}))['duplicate'])
                        reopened = Store(Path(self.folder.name)/'app.sqlite3')
                        self.assertEqual(len(reopened.history(a['id'])), history_count + 1)
                        self.assertFalse(reopened.history(b['id']))
                        self.assertEqual(snapshot(), before)
                        self.assertEqual([x for x in reopened.state()['applications'] if x['id'] in (a['id'], b['id'])],
                                         [x for x in before[0] if x['id'] in (a['id'], b['id'])])

        # Do not assemble labels from separated/quoted/linked/recommended text.
        bad_fields = (
            'Requisition\n\nNumber: 67890',
            'Requisition\n> former label\nNumber: 67890',
            'Requisition\nNumber:\n\n67890',
            'Requisition\nNumber:\n> former ID\n67890',
            'Requisition\nNumber: https://example.invalid/67890',
            'Requisition\nNumber: token=67890',
            'Requisition\nRecommended jobs\nNumber: 67890',
            'Requisition\nUnrelated Number: 67890',
            'Requisition\nNumbering: 67890',
            'Job\n\nID: 67890',
            'Vacancy\n> former label\nID: 67890',
            'Requisition\nNumber\n\n: 67890',
            'Requisition\nNumber\n> old field\n# 67890',
            'Job\nID\n:\n\n67890',
        )
        for index, field in enumerate(bad_fields):
            with self.subTest(boundary=field):
                company = f'Fictional Split Label Boundary {index}'
                a, b = [self.post('/api/application', dict(company=company, title='Software Intern',
                    requisition=req, status='interview', submitted_at='2026-12-01'))['application']
                    for req in ('12345', '67890')]
                data = dict(text=f'Company: {company}\nRole: Software Intern\nJob ID: 12345\nYour application was unsuccessful.\n{field}',
                            received_at='2026-12-22T12:00+08:00')
                p = self.post('/api/notice/preview', data)
                self.assertEqual(p['notice']['requisition'], '12345')
                self.assertEqual(p['match']['match_id'], a['id'])
                self.assertFalse(p['notice'].get('requires_review', False))
                self.assertFalse(self.store.history(b['id']))

    def test_reimported_eml_cannot_be_assigned_to_a_second_application(self):
        for mode in ('other', 'create', 'history-only'):
            with self.subTest(mode=mode):
                company, title = 'Fictional Double Mail Lab ' + mode, 'Software Intern'
                a, b = [self.post('/api/application', dict(company=company, title=title,
                            requisition=req, status='submitted', submitted_at='2026-12-01T09:00+08:00'))['application']
                        for req in ('MAIL-A', 'MAIL-B')]

                if mode == 'history-only':
                    a = self.post('/api/application', dict(id=a['id'], status='interview',
                        interview_at='2027-01-07T14:00+08:00', interview_reply_by='2027-01-05T14:00+08:00'))['application']

                def eml(req):
                    msg = EmailMessage()
                    msg['Subject'] = 'Application received'
                    msg['From'] = 'hiring@example.invalid'
                    msg['Date'] = 'Tue, 22 Dec 2026 06:08:00 +0000'
                    msg['Message-ID'] = f'<{mode}-{req}@example.invalid>'
                    msg.set_content(f'Company: {company}\nRole: {title}\nJob ID: {req}\nYour application was received.')
                    return {'eml_base64': b64encode(msg.as_bytes()).decode()}

                def snapshot():
                    state = self.get('/api/state')
                    return (state['applications'], state['today'], state['notifications'],
                            self.store.history(a['id']), self.store.history(b['id']))

                data = eml('MAIL-A')
                preview = self.post('/api/notice/preview', data)
                self.assertEqual(preview['match']['match_id'], a['id'])
                parallel = self.post('/api/notice/preview', data)
                first = self.post('/api/notice/apply', dict(token=preview['token'], application_id=a['id']))
                self.assertEqual(first['applied'], mode != 'history-only')
                after = snapshot()
                self.assertEqual((len(after[3]), len(after[4])), (1, 0))
                self.assertIn(b, after[0])
                target = dict(application_id=b['id'], overrides={'review_confirmed': True, 'status': 'waiting'}) if mode != 'create' else dict(
                    create=True, overrides={'review_confirmed': True, 'status': 'waiting', 'requisition': 'MAIL-C'})
                again = parallel if mode == 'history-only' else self.post('/api/notice/preview', data)
                self.assertEqual(snapshot(), after)
                rejected = self.post('/api/notice/apply', dict(token=again['token'], **target), expect=400)
                self.assertIn('已关联', rejected['error'])
                self.assertEqual(snapshot(), after)
                again = self.post('/api/notice/preview', data)
                repeated = self.post('/api/notice/apply', dict(token=again['token'], application_id=a['id']))
                self.assertTrue(repeated['duplicate'])
                self.assertEqual(snapshot(), after)
                other = self.post('/api/notice/preview', eml('MAIL-B'))
                self.assertEqual(other['match']['match_id'], b['id'])
                self.assertTrue(self.post('/api/notice/apply', dict(token=other['token'], application_id=b['id']))['applied'])
                self.assertEqual((len(self.store.history(a['id'])), len(self.store.history(b['id']))), (1, 1))

    def test_independent_same_template_eml_receipts_do_not_conflict(self):
        # Local Windows acceptance: same subject, body and timestamp, distinct
        # Message-ID and From; no requisition in the original body.
        for mode in ('different-id', 'no-id-different-file', 'same-id-reexport'):
            with self.subTest(mode=mode):
                company, title = 'Fictional Independent Mail ' + mode, 'Software Intern'
                a, b = [self.post('/api/application', dict(company=company, title=title,
                            requisition=req, status='submitted', submitted_at='2026-12-01T09:00+08:00'))['application']
                        for req in ('MAIL-A', 'MAIL-B')]

                def eml(req, message_id, extra_header=False):
                    msg = EmailMessage()
                    msg['Subject'] = 'Application received'
                    msg['From'] = f'desk-{req}@example.invalid'
                    msg['Date'] = 'Tue, 22 Dec 2026 06:08:00 +0000'
                    if message_id:
                        msg['Message-ID'] = message_id
                    if extra_header:
                        msg['X-Exported'] = 'fictional second export'
                    msg.set_content(f'Company: {company}\nRole: {title}\nYour application was received.')
                    return {'eml_base64': b64encode(msg.as_bytes()).decode()}

                one_id = None if mode == 'no-id-different-file' else '<MAIL-A-22@example.invalid>'
                two_id = None if mode == 'no-id-different-file' else (
                    one_id if mode == 'same-id-reexport' else '<MAIL-B-22@example.invalid>')
                # IDs are unique across fictional cases except for the deliberate replay.
                if one_id:
                    one_id = one_id.replace('@', '-' + mode + '@')
                if two_id:
                    two_id = two_id.replace('@', '-' + mode + '@')
                first_data = eml('A', one_id)
                second_data = eml('A' if mode == 'same-id-reexport' else 'B', two_id,
                                  extra_header=mode == 'same-id-reexport')
                override = {'review_confirmed': True, 'status': 'waiting'}
                first = self.post('/api/notice/preview', first_data)
                self.assertIsNone(first['match']['match_id'])
                self.assertTrue(first['notice']['requires_review'])
                self.assertTrue(self.post('/api/notice/apply', dict(token=first['token'],
                    application_id=a['id'], overrides=override))['applied'])
                second = self.post('/api/notice/preview', second_data)
                if mode == 'same-id-reexport':
                    error = self.post('/api/notice/apply', dict(token=second['token'],
                        application_id=b['id'], overrides=override), expect=400)
                    self.assertIn('已关联', error['error'])
                    self.assertEqual(len(self.store.history(b['id'])), 0)
                else:
                    updated = self.post('/api/notice/apply', dict(token=second['token'],
                        application_id=b['id'], overrides=override))
                    self.assertTrue(updated['applied'])
                    self.assertNotEqual(first['notice']['fingerprint'], second['notice']['fingerprint'])
                    self.assertEqual(updated['application']['status'], 'waiting')
                    self.assertEqual(len(self.store.history(b['id'])), 1)

                after = self.get('/api/state')
                self.assertEqual(len(self.store.history(a['id'])), 1)
                for target in (dict(application_id=b['id']), dict(create=True)):
                    again = self.post('/api/notice/preview', first_data)
                    error = self.post('/api/notice/apply', dict(token=again['token'],
                        **target, overrides=dict(override, requisition='MAIL-C')), expect=400)
                    self.assertIn('已关联', error['error'])
                    self.assertEqual(self.get('/api/state'), after)
                again = self.post('/api/notice/preview', first_data)
                self.assertTrue(self.post('/api/notice/apply', dict(token=again['token'],
                    application_id=a['id'], overrides=override))['duplicate'])
                self.assertEqual(self.get('/api/state'), after)
                self.assertEqual(len(self.store.history(a['id'])), 1)

    def test_legacy_eml_fingerprints_preserve_same_target_and_block_other_target(self):
        from hashlib import sha256
        for legacy in ('dated-content', 'undated-content'):
            with self.subTest(legacy=legacy):
                company, title = 'Fictional Legacy ' + legacy, 'Software Intern'
                a, b = [self.post('/api/application', dict(company=company, title=title,
                            requisition=req, status='submitted', submitted_at='2026-12-01T09:00+08:00'))['application']
                        for req in ('LEG-A', 'LEG-B')]
                msg = EmailMessage()
                msg['Subject'] = 'Application received'
                msg['From'] = 'legacy-desk@example.invalid'
                msg['Message-ID'] = '<legacy-' + legacy + '@example.invalid>'
                msg['Date'] = 'Tue, 22 Dec 2026 06:08:00 +0000'
                msg.set_content(f'Company: {company}\nRole: {title}\nYour application was received.')
                data = {'eml_base64': b64encode(msg.as_bytes()).decode()}
                override = {'review_confirmed': True, 'status': 'waiting'}
                preview = self.post('/api/notice/preview', data)
                n = preview['notice']
                self.post('/api/notice/apply', dict(token=preview['token'], application_id=a['id'], overrides=override))
                # Emulate exactly both pre-identity history formats without schema change.
                old_fp = n['legacy_fingerprint']
                if legacy == 'dated-content':
                    old_fp = sha256(json.dumps([old_fp, n['received_at']]).encode()).hexdigest()
                with self.store.connect(True) as db:
                    db.execute('UPDATE history SET fingerprint=? WHERE application_id=?', (old_fp, a['id']))
                    db.execute('UPDATE applications SET last_notice_fingerprint=? WHERE id=?', (old_fp, a['id']))
                before = self.get('/api/state')
                again = self.post('/api/notice/preview', data)
                self.assertTrue(self.post('/api/notice/apply', dict(token=again['token'],
                    application_id=a['id'], overrides=override))['duplicate'])
                for target in (dict(application_id=b['id']), dict(create=True)):
                    again = self.post('/api/notice/preview', data)
                    error = self.post('/api/notice/apply', dict(token=again['token'],
                        **target, overrides=dict(override, requisition='LEG-C')), expect=400)
                    self.assertIn('旧版', error['error'])
                    self.assertEqual(self.get('/api/state'), before)
                self.assertEqual(len(self.store.history(a['id'])), 1)
                self.assertEqual(len(self.store.history(b['id'])), 0)

    def test_delivery_reports_only_record_confirmed_existing_history(self):
        company, title = 'Fictional Delivery Lab', 'Software Intern'
        a, b = [self.post('/api/application', dict(company=company, title=title,
                    requisition=req, status='interview', submitted_at='2026-12-01T09:00+08:00',
                    interview_at='2027-01-06T14:00+08:00',
                    interview_reply_by='2027-01-05T14:00+08:00'))['application']
                for req in ('HK-301', 'HK-302')]

        def delivery_mail(action, status, wording, report_type='delivery-status'):
            # Standard top-level report, not a guessed sender or subject.
            raw = ('From: system@example.invalid\r\nSubject: Delivery report\r\n'
                   'Date: Sat, 19 Dec 2026 10:08:00 +0000\r\nMIME-Version: 1.0\r\n'
                   f'Content-Type: multipart/report; report-type={report_type}; boundary="dsn"\r\n\r\n'
                   '--dsn\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n'
                   f'Company: {company}\r\nRole: {title}\r\nJob ID: HK-301\r\n{wording}\r\n'
                   f'--dsn\r\nContent-Type: message/{report_type}\r\n\r\n'
                   'Reporting-MTA: dns; example.invalid\r\n\r\n'
                   'Final-Recipient: rfc822; hiring@example.invalid\r\n'
                   f'Action: {action}\r\nStatus: {status}\r\n\r\n'
                   '--dsn--\r\n')
            return {'eml_base64': b64encode(raw.encode()).decode()}

        def snapshot():
            state = self.get('/api/state')
            return (state['applications'], state['today'], state['notifications'],
                    self.store.history(a['id']), self.store.history(b['id']))

        initial = snapshot()
        cases = [
            ('failed', '5.1.1', 'Delivery was unsuccessful.', 'delivery-status'),
            ('delayed', '4.2.0', 'Delivery delayed. Interview invitation. Date/Time: 2027-01-08 10:00 HKT.', 'delivery-status'),
            ('delivered', '2.0.0', 'Your application was received.', 'delivery-status'),
            ('failed', '5.1.1', 'Assessment ID: SYNTH-1\r\nYour assessment has been completed.', 'global-delivery-status'),
        ]
        for i, (action, code, wording, report_type) in enumerate(cases):
            with self.subTest(action=action, report_type=report_type):
                data = delivery_mail(action, code, wording, report_type)
                before = snapshot()
                preview = self.post('/api/notice/preview', data)
                self.assertTrue(preview['notice'].get('delivery_report'))
                self.assertTrue(preview['notice']['requires_review'])
                self.assertFalse(preview['notice']['has_explicit_status'])
                self.assertIsNone(preview['match']['match_id'])
                self.assertEqual(preview['notice']['requisition'], 'HK-301')
                self.assertFalse(preview['notice']['interview_at'])
                self.assertFalse(preview['notice']['deadline'])
                self.assertFalse(preview['notice']['next_action'])
                self.assertFalse(preview['notice']['assessment_completion'])
                self.assertFalse(preview['notice']['assessment_relative'])
                self.assertFalse(preview['notice']['assessment_id'])
                self.assertTrue(any('投递状态报告' in w for w in preview['notice']['warnings']))
                self.assertFalse(any(e['field'] == 'status' for e in preview['notice']['evidence']))
                self.assertEqual(snapshot(), before)
                for overrides in ({}, {'review_confirmed': True, 'status': 'closed'},
                                  {'review_confirmed': True, 'interview_at': '2027-01-08 10:00'}):
                    self.post('/api/notice/apply', dict(token=preview['token'], application_id=a['id'],
                              overrides=overrides), expect=400)
                self.post('/api/notice/apply', dict(token=preview['token'], create=True,
                          overrides={'review_confirmed': True, 'status': 'waiting'}), expect=400)
                self.assertEqual(snapshot(), before)
                result = self.post('/api/notice/apply', dict(token=preview['token'], application_id=a['id'],
                                   overrides={'review_confirmed': True}))
                self.assertFalse(result['applied'])
                self.assertEqual(result['application'], a)
                after = snapshot()
                self.assertEqual(after[:3], initial[:3])
                self.assertEqual((len(after[3]), len(after[4])), (i+1, 0))
                self.assertTrue(all('投递状态报告' in h['notes'] and not h['applied'] for h in after[3]))
                duplicate = self.post('/api/notice/preview', data)
                recorded = self.post('/api/notice/apply', dict(token=duplicate['token'], application_id=a['id'],
                                     overrides={'review_confirmed': True}))
                self.assertTrue(recorded['duplicate'])
                self.assertEqual(snapshot(), after)

        # A real employer rejection remains an ordinary status notification,
        # even if an earlier report is attached as another message.
        rejection = EmailMessage()
        rejection['From'] = 'hiring@example.invalid'
        rejection['Subject'] = 'Application update'
        rejection['Date'] = 'Sun, 20 Dec 2026 10:08:00 +0000'
        rejection.set_content(f'Company: {company}\nRole: {title}\nJob ID: HK-301\nYour application was unsuccessful.')
        from email import policy
        from email.parser import BytesParser
        from base64 import b64decode
        rejection.add_attachment(BytesParser(policy=policy.default).parsebytes(
            b64decode(delivery_mail(*cases[0])['eml_base64'])))
        real = self.post('/api/notice/preview', {'eml_base64': b64encode(rejection.as_bytes()).decode()})
        self.assertFalse(real['notice'].get('delivery_report'))
        self.assertEqual(real['match']['match_id'], a['id'])
        self.assertEqual(real['notice']['status'], 'closed')
        applied = self.post('/api/notice/apply', dict(token=real['token'], application_id=a['id']))
        self.assertTrue(applied['applied'])
        self.assertEqual(applied['application']['status'], 'closed')
        self.assertIn(b, snapshot()[0])
        self.assertEqual((len(snapshot()[3]), len(snapshot()[4])), (len(cases)+1, 0))

    def test_plain_text_delivery_failure_preserves_interview_and_todos(self):
        company, title = 'Fictional Birch Lab', 'Software Intern'
        a, b = [self.post('/api/application', dict(company=company, title=title,
                requisition=req, status='interview', submitted_at='2026-12-01T09:00+08:00',
                interview_at='2027-01-06T14:00+08:00',
                interview_reply_by='2027-01-05T14:00+08:00'))['application']
                for req in ('HK-301', 'HK-302')]
        def mail(subject, body, sender='mailer-daemon@example.invalid', draft=False):
            msg = EmailMessage()
            msg['From'] = sender
            msg['Subject'] = subject
            msg['Date'] = 'Tue, 22 Dec 2026 06:08:00 +0000'
            if draft:
                msg['X-Unsent'] = '1'
            msg.set_content(body + f'\nCompany: {company}\nRole: {title}\nJob ID: HK-301')
            return {'eml_base64': b64encode(msg.as_bytes()).decode()}

        def snapshot():
            state = self.get('/api/state')
            return (state['applications'], state['today'], state['notifications'],
                    self.store.history(a['id']), self.store.history(b['id']))

        subject = 'Delivery Status Notification (Failure)'
        diagnostic = ('Final-Recipient: rfc822; hiring@example.invalid\n'
                      'Action: failed\nStatus: 5.1.1')
        initial = snapshot()
        cases = [
            mail(subject, 'Delivery was unsuccessful.\n' + diagnostic),
            mail('Mail delivery failed', 'Delivery was unsuccessful.\n' + diagnostic,
                 sender='postmaster@example.invalid'),
        ]
        for i, data in enumerate(cases):
            before = snapshot()
            preview = self.post('/api/notice/preview', data)
            n = preview['notice']
            self.assertTrue(n.get('delivery_report'), n)
            self.assertTrue(n['requires_review'])
            self.assertIsNone(preview['match']['match_id'])
            self.assertFalse(n['has_explicit_status'])
            self.assertEqual(n['requisition'], 'HK-301')
            self.assertFalse(n['interview_at'] or n['interview_reply_by'] or n['next_action'])
            self.assertTrue(any(e['field'] == '投递状态报告' and 'Action: failed' in e['quote']
                                for e in n['evidence']))
            self.assertEqual(snapshot(), before)
            for payload in (dict(application_id=a['id']), dict(application_id=a['id'],
                    overrides={'review_confirmed': True, 'status': 'closed'}),
                    dict(create=True, overrides={'review_confirmed': True, 'status': 'waiting'})):
                self.post('/api/notice/apply', dict(token=preview['token'], **payload), expect=400)
            self.assertEqual(snapshot(), before)
            result = self.post('/api/notice/apply', dict(token=preview['token'], application_id=a['id'],
                               overrides={'review_confirmed': True}))
            self.assertFalse(result['applied'])
            self.assertEqual(result['application'], a)
            after = snapshot()
            self.assertEqual(after[:3], initial[:3])
            self.assertEqual((len(after[3]), len(after[4])), (i+1, 0))
            duplicate = self.post('/api/notice/preview', data)
            result = self.post('/api/notice/apply', dict(token=duplicate['token'], application_id=a['id'],
                               overrides={'review_confirmed': True}))
            self.assertTrue(result['duplicate'])
            self.assertEqual(snapshot(), after)

        # The sender, generic status words, or a quoted previous delivery report
        # must not be treated as proof that a genuine hiring decision is a bounce.
        for data in (mail(subject, 'Your application was unsuccessful.'),
                     mail('Application update', 'Your application was unsuccessful.\n'
                          + '\n'.join('> ' + line for line in diagnostic.splitlines())),
                     mail('Application update', 'Your application was unsuccessful.\nStatus: 5.1.1')):
            n = self.post('/api/notice/preview', data)['notice']
            self.assertFalse(n.get('delivery_report'))
            self.assertEqual(n['status'], 'closed')
        draft = self.post('/api/notice/preview', mail(subject, 'Delivery was unsuccessful.\n' + diagnostic, draft=True))
        self.assertTrue(draft['notice']['unsent'])
        self.post('/api/notice/apply', dict(token=draft['token'], application_id=a['id'],
                  overrides={'review_confirmed': True}), expect=400)
        self.assertEqual(snapshot()[:3], initial[:3])
        self.assertEqual(len(snapshot()[3]), len(cases))
        self.assertEqual(snapshot()[4], [])

    def test_eml_preview_preserves_estimate(self):
        prior=self.post('/api/application',dict(company='Example Hire',title='Analyst Intern',submitted_at='2026-11-01T10:00+08:00'))['application']
        msg=EmailMessage()
        msg['Subject']='Assessment Reminder'
        msg['From']='hiring@example.com'
        msg['Date']='Wed, 18 Nov 2026 06:08:00 +0000'
        msg.set_content('Assessment ID: ESTIMATE-1\nPlease complete the online assessment within the next 48 hours.')
        preview=self.post('/api/notice/preview',dict(eml_base64=b64encode(msg.as_bytes()).decode(),company='Example Hire',title='Analyst Intern'))
        record=self.post('/api/notice/apply',dict(token=preview['token'],application_id=prior['id'],overrides={'same_assessment_confirmed':True}))['application']
        self.assertEqual(record['status'],'assessment')
        self.assertEqual(record['deadline'],'2026-11-20T14:08+08:00')
        self.assertEqual(record['date_precision']['deadline'],'estimated')

    def test_discovery_checks_notifications_and_conversion(self):
        src=self.post('/api/source',dict(company='Offline Example',provider='demo',board='api-demo'))['source']
        id=src['id']
        one=self.post('/api/source/check',{'id':id})['results'][0]
        self.assertEqual((one['baseline'],one['jobs'],one['new']),(True,2,0))
        after=self.post('/api/source/check',{'id':id})['results'][0]
        self.assertEqual((after['new'],after['closed']),(1,1))
        back=self.post('/api/source/check',{'id':id})['results'][0]
        self.assertEqual(back['reopened'],1)
        state=self.get('/api/state')
        alerts=[x for x in state['notifications'] if x['title'].endswith('Offline Example')]
        self.assertEqual(len(alerts),2)
        self.post('/api/notifications/read',{'id':alerts[0]['id']})
        self.assertEqual(next(x for x in self.get('/api/state')['notifications'] if x['id']==alerts[0]['id'])['read'],1)
        job=next(x for x in state['jobs'] if x['company']=='Offline Example' and x['location']=='Hong Kong')
        self.assertEqual(job['region'],'hong_kong')
        self.assertTrue(job['eligibility'])
        applied=self.post('/api/job/save',{'id':job['id']})['application']
        self.assertEqual((applied['status'],applied['requisition']),('saved','AGENT-03'))
        self.post('/api/source/delete',{'id':id})
        self.assertIn(applied['id'],[x['id'] for x in self.get('/api/state')['applications']])

    def test_source_pause_endpoint_skips_checks_and_preserves_existing_jobs(self):
        created=self.post('/api/source',dict(company='Fictional Pause API',provider='demo',board='pause-api'))['source']
        source=next(s for s in self.get('/api/state')['sources'] if s['id']==created['id'])
        ref=dict(id=source['id'],expected_instance=source['source_instance'])
        self.assertTrue(self.post('/api/source/check',ref)['results'][0]['baseline'])
        self.post('/api/source/enabled',dict(ref,enabled='false'),expect=400)
        self.post('/api/source/enabled',dict(ref,enabled=False,expected_instance='old'),expect=400)
        self.post('/api/source/enabled',dict(ref,enabled=False))
        paused=self.get('/api/state')
        self.assertTrue(self.post('/api/source/check',ref)['results'][0]['paused'])
        unchanged=self.get('/api/state')
        self.assertEqual([j for j in unchanged['jobs'] if j['board_id']==source['id']],
                         [j for j in paused['jobs'] if j['board_id']==source['id']])
        self.post('/api/source/enabled',dict(ref,enabled=True))
        self.assertEqual(self.post('/api/source/check',ref)['results'][0]['new'],1)

    def test_profile_and_manual_job(self):
        self.post('/api/company',{'name':'Campus Example','career_url':'https://example.com/jobs'})
        job=self.post('/api/job',dict(company='Campus Example',title='Graduate Engineer',location='深圳',
                    url='https://example.com/jobs/77',eligibility='2027 届',start='明年夏季'))['job']
        self.assertEqual(job['career_type'],'graduate')
        self.assertEqual(job['eligibility'],'2027 届')
        def save(data,**kwargs):
            return self.post('/api/profile',dict(data,profile_revision=self.get('/api/state')['profile_revision']),**kwargs)
        profile=save({'full_name':'示例用户','email':'sample@example.com','answers':{'Why':'Test'},'ignored_key':'hidden'})['profile']
        self.assertNotIn('ignored_key',profile)
        self.assertEqual(self.get('/api/state')['profile']['full_name'],'示例用户')
        details={'target_position':'测试开发','education':[{'school':'示例大学','end':'2027-06','unknown':'ignored'},{}]}
        saved=save({'full_name':'示例用户','resume_details':details})['profile']['resume_details']
        self.assertEqual(saved['education'],[{'school':'示例大学','end':'2027-06'}])
        save({'full_name':'旧页面保存'})
        self.assertEqual(self.get('/api/state')['profile']['resume_details'],saved)
        details['family_relations']=[{'name':'演示家人','relation':'演示关系'}]
        expanded=save({'resume_fields_version':1,'resume_details':details})['profile']['resume_details']
        self.assertEqual(expanded['family_relations'],[{'name':'演示家人','relation':'演示关系'}])
        stale=save({'resume_details':{'education':[]}},expect=400)
        self.assertIn('刷新页面',stale['error'])
        self.assertEqual(self.get('/api/state')['profile']['resume_details'],expanded)

    def test_profile_revision_serializes_two_writers(self):
        from concurrent.futures import ThreadPoolExecutor
        revision=self.get('/api/state')['profile_revision']
        start=threading.Barrier(2)
        def write(name):
            start.wait(timeout=4)
            data={'full_name':name,'profile_revision':revision,'resume_fields_version':1}
            req=Request(self.url+'/api/profile',json.dumps(data).encode(),headers={'Content-Type':'application/json'})
            try:
                with urlopen(req,timeout=4) as response:return response.status,name
            except HTTPError as error:return error.code,name
        with ThreadPoolExecutor(2) as pool:
            winner,loser=sorted(pool.map(write,['演示甲','演示乙']))
        self.assertEqual((winner[0],loser[0]),(200,409))
        self.post('/api/profile',{'full_name':'旧标签页'},expect=409)
        latest=self.get('/api/state')
        self.assertEqual((latest['profile_revision'],latest['profile']['full_name']),(revision+1,winner[1]))

    def test_manual_job_reuses_old_tracking_url_identity(self):
        data=dict(company='Migration Example',title='Engineer Intern',location='Hong Kong',career_type='intern',
                  url='https://example.com/jobs/88?utm_source=social&jobId=88')
        original=self.post('/api/job',data)['job']
        with self.store.connect(True) as db:
            db.execute('UPDATE jobs SET source_id=? WHERE id=?',('manual:legacy-hash',original['id']))
        again=self.post('/api/job',{**data,'url':'https://example.com/jobs/88?jobId=88'})['job']
        self.assertEqual(again['id'],original['id'])
        self.assertNotEqual(again['source_id'],'manual:legacy-hash')
        other=self.post('/api/job',{**data,'url':'https://example.com/jobs/88?jobId=99'})['job']
        self.assertNotEqual(other['id'],again['id'])

    def test_cross_origin_dns_rebinding_and_raw_posts_denied(self):
        for headers,code in [({'Host':'evil.test','Content-Type':'application/json'},403),
                              ({'Origin':'https://evil.test','Content-Type':'application/json'},403),
                              ({'Content-Type':'text/plain'},415)]:
            conn=HTTPConnection('127.0.0.1',self.server.server_port,timeout=3)
            conn.request('POST','/api/profile','{}',headers)
            r=conn.getresponse(); r.read()
            self.assertEqual(r.status,code)
            conn.close()
        with self.assertRaises(HTTPError):
            urlopen(self.url+'/../workbench.py',timeout=3)

    def test_relative_date_uncertainty_in_today(self):
        t=datetime(2026,11,19,12,tzinfo=HK)
        rows=[dict(id=1,status='waiting'),dict(id=2,status='assessment',deadline=(t+timedelta(hours=25)).isoformat(),date_precision={'deadline':'estimated'})]
        tasks=prioritize(rows,t)
        self.assertEqual([x['id'] for x in tasks],[2])
        self.assertIn('推算',tasks[0]['reason'])

    def test_bad_file_and_ocr_failure_stay_local(self):
        self.post('/api/notice/preview',{'eml_base64':'###'},expect=400)
        self.post('/api/ocr',{'image_base64':b64encode(b'plain text').decode()},expect=400)
        with patch('server.shutil.which',return_value=None),patch.dict('os.environ',{},clear=True):
            with self.assertRaisesRegex(InputError,'未找到'):
                recognize_image({'image_base64':b64encode(b'\x89PNG\r\n\x1a\n').decode()})

    def test_csv_exports_actual_submission_time_not_last_update(self):
        import csv
        from io import StringIO
        values={'CSV-EXACT':'2026-11-01T10:00+08:00','CSV-DATE':'2026-11-02','CSV-UNKNOWN':''}
        for req, when in values.items():
            saved=self.post('/api/application',dict(company='Fictional CSV Timeline',title='Intern',requisition=req,
                status='submitted',submitted_at=when))['application']
            self.post('/api/application',dict(id=saved['id'],status='waiting',next_action='Updated later'))
        with urlopen(self.url+'/api/export',timeout=3) as response:
            reader=csv.DictReader(StringIO(response.read().decode('utf-8-sig')))
            self.assertIn('submitted_at',reader.fieldnames)
            rows={r['requisition']:r for r in reader if r['company']=='Fictional CSV Timeline'}
        self.assertEqual({req:r['submitted_at'] for req,r in rows.items()},values)
        self.assertTrue(all(r['status']=='waiting' and r['updated_at'] for r in rows.values()))
        self.assertNotEqual(rows['CSV-EXACT']['updated_at'],rows['CSV-EXACT']['submitted_at'])

    def test_filtered_csv_matches_search_and_status_without_truncation(self):
        import csv
        from io import StringIO
        from urllib.parse import urlencode
        prefix='Fictional Filtered CSV Lab'
        for index in range(151):
            self.post('/api/application',dict(company=prefix,title='Data Intern',location='Hong Kong',
                requisition=f'FILTER-{index:03}',status='interview',career_type='intern',resume_label='English Resume V3'))
        self.post('/api/application',dict(company=prefix,title='Data Intern',location='Hong Kong',requisition='FILTER-WAIT',status='waiting'))
        self.post('/api/application',dict(company='Fictional Other',title='Data Intern',location='Hong Kong',requisition='FILTER-OTHER',status='interview'))
        self.post('/api/application',dict(company=prefix,title='Graduate role',location='Hong Kong',requisition='FILTER-GRAD',status='interview',career_type='graduate'))
        def download(**params):
            with urlopen(self.url+'/api/export?'+urlencode(params),timeout=4) as response:
                return response.headers['Content-Disposition'], list(csv.DictReader(StringIO(response.read().decode('utf-8-sig'))))
        name, rows=download(q='ＣＳＶ　ＦＩＬＴＥＲＥＤ  Hong',status='interview')
        self.assertIn('applications-filtered.csv',name)
        self.assertEqual(len(rows),152)
        self.assertTrue(all(r['company']==prefix and r['status']=='interview' for r in rows))
        self.assertEqual(len(download(q='Filtered CSV',status='waiting')[1]),1)
        name, interns=download(q='Filtered CSV',status='interview',career_type='intern')
        self.assertIn('applications-filtered.csv',name)
        self.assertEqual(len(interns),151)
        self.assertEqual(len(download(q='Filtered CSV Ｖ３ Hong',status='interview',career_type='intern')[1]),151)
        self.assertEqual(download(q='Filtered CSV V3',status='waiting')[1],[])
        self.assertEqual(download(q='Filtered CSV V3',career_type='graduate')[1],[])
        self.assertTrue(all(r['career_type']=='intern' for r in interns))
        self.assertEqual([r['requisition'] for r in download(q='Filtered CSV',career_type='graduate')[1]],['FILTER-GRAD'])
        self.assertEqual(download(q='Filtered CSV',status='waiting',career_type='intern')[1],[])
        self.assertEqual([r['requisition'] for r in download(q='Filtered CSV',career_type='other')[1]],['FILTER-WAIT'])
        with self.assertRaises(HTTPError) as type_error:
            download(career_type='unsupported')
        self.assertEqual(type_error.exception.code,400)
        self.assertEqual(download(q='Filtered CSV NoMatch',status='interview')[1],[])
        self.assertGreaterEqual(len(download()[1]),153)
        with self.assertRaises(HTTPError) as error:
            download(status='unsupported')
        self.assertEqual(error.exception.code,400)

    def test_submission_date_filter_consistent_across_csv_and_calendar(self):
        import csv
        from io import StringIO
        from urllib.parse import urlencode
        fixtures = [
            ('DATE-BEFORE', '2026-12-09T15:59Z', 'intern', {}),
            ('DATE-HKT', '2026-12-09T16:00Z', 'intern', {}),
            ('DATE-END', '2026-12-11', 'intern', {}),
            ('DATE-AFTER', '2026-12-12T00:00+08:00', 'intern', {}),
            ('DATE-EMPTY', '', 'intern', {}),
            ('DATE-EST', '2026-12-10', 'intern', {'submitted_at': 'estimated'}),
            ('DATE-GRAD', '2026-12-11', 'graduate', {}),
        ]
        with self.store.connect(True) as db:
            for req, when, career_type, precision in fixtures:
                Store._save_application(db, dict(company='Fictional Date Lab', title='Analyst',
                    requisition=req, career_type=career_type, status='interview', submitted_at=when,
                    interview_at='2027-01-15T10:00+08:00', date_precision=precision))
        before = self.get('/api/state')['applications']

        def download(path, **params):
            with urlopen(self.url+path+'?'+urlencode(params), timeout=4) as response:
                return response.headers['Content-Disposition'], response.read().decode('utf-8-sig')

        def csv_ids(**params):
            name, body = download('/api/export', **params)
            self.assertIn('applications-filtered.csv', name)
            return {r['requisition'] for r in csv.DictReader(StringIO(body))}

        params = dict(q='Date Lab', career_type='intern', status='interview',
                      submitted_from='2026-12-10', submitted_to='2026-12-11')
        self.assertEqual(csv_ids(**params), {'DATE-HKT', 'DATE-END'})
        _, calendar = download('/api/calendar/filtered', **params)
        self.assertEqual(calendar.count('BEGIN:VEVENT'), 2)
        self.assertIn('DATE-HKT', calendar)
        self.assertIn('DATE-END', calendar)
        self.assertEqual(csv_ids(q='Date Lab', submitted_from='2026-12-12'), {'DATE-AFTER'})
        self.assertEqual(csv_ids(q='Date Lab', submitted_to='2026-12-09'), {'DATE-BEFORE'})
        for bad in ({'submitted_from':'2026-02-30'}, {'submitted_to':'2026-12-1'},
                    {'submitted_from':'2026-12-11','submitted_to':'2026-12-10'}):
            with self.assertRaises(HTTPError) as err:
                csv_ids(**bad)
            self.assertEqual(err.exception.code, 400)
        self.assertEqual(self.get('/api/state')['applications'], before)

    def test_csv_escapes_formula_like_content(self):
        self.post('/api/application',dict(company='CSV Example',title='=1+1',requisition='CSV-1'))
        with urlopen(self.url+'/api/export',timeout=3) as r:
            body=r.read().decode('utf-8-sig')
            self.assertIn("CSV Example,'=1+1,",body)

    def test_mime_html_decision_preview_confirmation_isolates_roles(self):
        from test_mail_evidence import mail, html, CLOSED, COMPANY
        a=self.post('/api/application',dict(submitted_at='2026-11-01T10:00+08:00',company=COMPANY,title='Data Intern',requisition='FA-1001',status='submitted'))['application']
        b=self.post('/api/application',dict(submitted_at='2026-11-01T10:00+08:00',company=COMPANY,title='Systems Graduate',requisition='FB-2002',status='interview',interview_at='2026-12-02T14:00+08:00'))['application']
        before=self.get('/api/state')['applications']
        message=mail('Please do not reply.',html(CLOSED))
        preview=self.post('/api/notice/preview',dict(eml_base64=b64encode(message.as_bytes()).decode()))
        self.assertEqual(preview['match']['match_id'],a['id'])
        self.assertEqual(preview['notice']['status'],'closed')
        self.assertEqual(self.get('/api/state')['applications'],before)
        self.post('/api/notice/apply',dict(token=preview['token'],application_id=b['id']),expect=400)
        self.assertEqual(self.get('/api/state')['applications'],before)
        updated=self.post('/api/notice/apply',dict(token=preview['token'],application_id=a['id']))
        self.assertEqual(updated['application']['status'],'closed')
        current=self.get('/api/state')['applications']
        self.assertEqual(next(x for x in current if x['id']==b['id']),b)
        self.assertEqual(self.get('/api/history?id='+str(b['id'])),[])
        self.assertIn('HTML 正文',self.get('/api/history?id='+str(a['id']))[0]['notes'])

    def test_mime_conflict_api_requires_review_and_keeps_no_change_default(self):
        from test_mail_evidence import mail, html, CLOSED, INTERVIEW, COMPANY
        a=self.post('/api/application',dict(company='Conflict '+COMPANY,title='Data Intern',requisition='FC-3003',status='interview',interview_at='2026-12-03T14:00+08:00'))['application']
        plain=CLOSED.replace(COMPANY,'Conflict '+COMPANY).replace('FA-1001','FC-3003')
        rich=INTERVIEW.replace(COMPANY,'Conflict '+COMPANY).replace('FA-1001','FC-3003')
        preview=self.post('/api/notice/preview',dict(eml_base64=b64encode(mail(plain,html(rich)).as_bytes()).decode()))
        self.assertTrue(preview['notice']['requires_review'])
        self.assertFalse(preview['notice']['has_explicit_status'])
        self.assertIsNone(preview['match']['match_id'])
        self.post('/api/notice/apply',dict(token=preview['token'],application_id=a['id']),expect=400)
        result=self.post('/api/notice/apply',dict(token=preview['token'],application_id=a['id'],overrides={'review_confirmed':True}))
        self.assertFalse(result['applied']);self.assertEqual(result['application'],a)
        self.assertEqual(self.get('/api/history?id='+str(a['id']))[0]['applied'],0)

    def test_pasted_role_title_and_requisition_conflict_requires_review(self):
        cases = (
            ('reject-dual', 'Your application was unsuccessful.', True, False),
            ('reject-solo', 'Your application was unsuccessful.', False, False),
            ('interview', 'Interview invitation. Date/Time: 2027-01-25 10:00 HKT.', True, False),
            ('assessment', 'Online assessment invitation. Complete by 2027-01-15 18:00 HKT.', True, False),
            ('matching', 'Your application was unsuccessful.', True, True),
            ('id-only', 'Your application was unsuccessful.', True, True),
        )
        for mode, body, dual, consistent in cases:
            with self.subTest(mode=mode):
                company = 'Fictional Role Identity ' + mode
                def add(title, req):
                    return self.post('/api/application', dict(company=company,title=title,
                        requisition=req,status='interview',submitted_at='2026-12-01',
                        interview_at='2027-01-20 15:00',interview_reply_by='2027-01-18 14:00'))['application']
                a = add('Data Intern','ROLE-A') if dual else None
                b = add('Software Intern','ROLE-B')
                title = 'ＳＯＦＴＷＡＲＥ Intern' if mode == 'matching' else 'Data Intern'
                text = f'Company: {company}\n' + (f'Role: {title}\n' if mode != 'id-only' else '')
                data = dict(text=text+'Job ID: ROLE-B\n'+body, received_at='2026-12-22T12:00+08:00')
                def snapshot():
                    state=self.get('/api/state')
                    return tuple(state[k] for k in ('applications','today','notifications'))
                before=snapshot()
                preview=self.post('/api/notice/preview',data)
                self.assertEqual(snapshot(),before)
                n=preview['notice']
                if consistent:
                    self.assertEqual(preview['match']['match_id'],b['id'])
                    self.assertFalse(n.get('requires_review'))
                    self.assertEqual(self.post('/api/notice/apply',dict(token=preview['token'],application_id=b['id']))['application']['status'],'closed')
                    self.assertFalse(self.store.history(a['id']))
                    continue
                self.assertIsNone(preview['match']['match_id'])
                self.assertTrue(preview['match']['ambiguous'])
                self.assertTrue(n['requires_review'])
                self.assertFalse(n['has_explicit_status'])
                self.assertEqual(n['status'],'waiting')
                for key in ('deadline','interview_at','interview_reply_by','next_action'):
                    self.assertFalse(n[key])
                self.assertIn('岗位名称冲突',str(n['warnings']))
                self.assertIn('Data Intern',str(n['evidence']))
                self.assertIn('ROLE-B',str(n['evidence']))
                self.post('/api/notice/apply',dict(token=preview['token'],application_id=b['id']),expect=400)
                self.assertEqual(snapshot(),before)
                self.assertFalse(self.store.history(b['id']))
                target=a or b
                result=self.post('/api/notice/apply',dict(token=preview['token'],application_id=target['id'],overrides={'review_confirmed':True}))
                self.assertFalse(result['applied'])
                self.assertEqual(snapshot(),before)
                reopened=Store(Path(self.folder.name)/'app.sqlite3')
                self.assertEqual(len(reopened.history(target['id'])),1)
                if a:
                    self.assertFalse(reopened.history(b['id']))
                again=self.post('/api/notice/preview',data)
                self.assertTrue(self.post('/api/notice/apply',dict(token=again['token'],application_id=target['id'],overrides={'review_confirmed':True}))['duplicate'])
                self.assertEqual(snapshot(),before)
                self.assertEqual(len(reopened.history(target['id'])),1)

    def test_mime_unknown_role_under_known_employer_cannot_default_status(self):
        from test_mail_evidence import mail
        company='Fictional Unknown Role Employer'
        a=self.post('/api/application',dict(company=company,title='Software Engineer Intern',requisition='FU-1001',status='interview'))['application']
        message=mail('Company: '+company+'\nRole: SWE intern\nYour application was unsuccessful.')
        preview=self.post('/api/notice/preview',dict(eml_base64=b64encode(message.as_bytes()).decode()))
        self.assertTrue(preview['notice']['requires_review'])
        self.assertFalse(preview['notice']['has_explicit_status'])
        self.assertIsNone(preview['match']['match_id'])
        self.post('/api/notice/apply',dict(token=preview['token'],application_id=a['id']),expect=400)

# A dedicated fictional database prevents the matrix from growing the shared
# API fixture and slowing unrelated state-read regression cases.
class PastedRoleEvidenceAPI(unittest.TestCase):
    setUpClass = classmethod(API.setUpClass.__func__)
    tearDownClass = classmethod(API.tearDownClass.__func__)
    get = API.get
    post = API.post

    def test_pasted_all_current_role_titles_must_agree(self):
        labels = ('Role', 'Job Title', 'Position', '岗位名称')
        messages = ('Your application was unsuccessful.',
                    'Interview invitation. Date/Time: 2027-01-25 10:00 HKT.',
                    'Online assessment invitation. Complete by 2027-01-15 18:00 HKT.')
        cases = [(label, message, mode) for label in labels for message in messages
                 for mode in ('manual', 'matching-first', 'contradictory-first')]
        cases += [('Role', messages[0], mode) for mode in
                  ('same-duplicate', 'fullwidth', 'quoted', 'recommended', 'id-only', 'manual-only')]
        for index, (label, message, mode) in enumerate(cases):
            with self.subTest(label=label, message=message, mode=mode):
                company = f'Fictional All Role Identity {index}'
                def add(title, req):
                    return self.post('/api/application', dict(company=company, title=title,
                        requisition=req,status='interview',submitted_at='2026-12-01',
                        interview_at='2027-01-20 15:00',interview_reply_by='2027-01-18 14:00'))['application']
                a = add('Data Intern','ROLE-A') if mode == 'manual' else None
                b = add('Software Intern','ROLE-B')
                matching, different = f'{label}: Software Intern', f'{label}: Data Intern'
                rows = {'manual':[different], 'matching-first':[matching,different],
                        'contradictory-first':[different,matching], 'same-duplicate':[matching,matching],
                        'fullwidth':[matching,f'{label}: ＳＯＦＴＷＡＲＥ Intern'],
                        'quoted':[matching], 'recommended':[matching],
                        'id-only':[], 'manual-only':[]}[mode]
                text = '\n'.join([f'Company: {company}', *rows, 'Job ID: ROLE-B', message])
                if mode == 'quoted':
                    text += '\n> Role: Data Intern'
                if mode == 'recommended':
                    text += '\nRecommended jobs\nRole: Data Intern'
                data = dict(text=text,received_at='2026-12-22T12:00+08:00')
                if mode in ('manual','manual-only','fullwidth'):
                    data['title'] = 'ＳＯＦＴＷＡＲＥ Intern' if mode == 'fullwidth' else 'Software Intern'
                def snapshot():
                    state = self.get('/api/state')
                    return tuple(state[k] for k in ('applications','today','notifications'))
                before = snapshot()
                preview=self.post('/api/notice/preview',data)
                self.assertEqual(snapshot(),before)
                n=preview['notice']
                if mode not in ('manual','matching-first','contradictory-first'):
                    self.assertEqual(preview['match']['match_id'],b['id'])
                    self.assertFalse(n.get('requires_review'))
                    self.assertEqual(self.post('/api/notice/apply',dict(token=preview['token'],application_id=b['id']))['application']['status'],'closed')
                    continue
                self.assertIsNone(preview['match']['match_id'])
                self.assertTrue(preview['match']['ambiguous'])
                self.assertTrue(n.get('requires_review'))
                self.assertFalse(n['has_explicit_status'])
                self.assertEqual(n['status'],'waiting')
                for key in ('deadline','interview_at','interview_reply_by','next_action'):
                    self.assertFalse(n[key])
                self.assertIn('岗位名称冲突',str(n['warnings']))
                self.assertIn('Data Intern',str(n['evidence']))
                self.assertIn('Software Intern',str(n['evidence']))
                self.assertIn('ROLE-B',str(n['evidence']))
                self.post('/api/notice/apply',dict(token=preview['token'],application_id=b['id']),expect=400)
                self.assertEqual(snapshot(),before)
                self.assertFalse(self.store.history(b['id']))
                target=a or b
                confirmed=self.post('/api/notice/apply',dict(token=preview['token'],application_id=target['id'],
                    overrides={'review_confirmed':True}))
                self.assertFalse(confirmed['applied'])
                self.assertEqual(snapshot(),before)
                reopened=Store(Path(self.folder.name)/'app.sqlite3')
                self.assertEqual(len(reopened.history(target['id'])),1)
                if a:
                    self.assertFalse(reopened.history(b['id']))
                again=self.post('/api/notice/preview',data)
                self.assertTrue(self.post('/api/notice/apply',dict(token=again['token'],application_id=target['id'],
                    overrides={'review_confirmed':True}))['duplicate'])
                self.assertEqual(snapshot(),before)
                self.assertEqual(len(reopened.history(target['id'])),1)


    def test_wrapped_and_linked_role_conflicts(self):
        labels = ('Role', 'Job Title', 'Position', '岗位名称')
        messages = ('Your application was unsuccessful.',
                    'Interview invitation. Date/Time: 2027-01-25 10:00 HKT.',
                    'Online assessment invitation. Complete by 2027-01-15 18:00 HKT.')
        formats = ('{label}:\n{title}', '{label}\n: {title}',
                   '{label}: {title} https://example.invalid/job?token=hidden')
        def add(company, title, req):
            return self.post('/api/application', dict(company=company,title=title,
                requisition=req,status='interview',submitted_at='2026-12-01',
                interview_at='2027-01-20 15:00',interview_reply_by='2027-01-18 14:00'))['application']
        dual = 'Fictional Wrapped Role Dual'
        solo = 'Fictional Wrapped Role Solo'
        a = add(dual, 'Data Intern', 'ROLE-A')
        b = add(dual, 'Software Intern', 'ROLE-B')
        c = add(solo, 'Software Intern', 'ROLE-B')
        def snapshot():
            state = self.get('/api/state')
            return tuple(state[k] for k in ('applications','today','notifications'))
        before = snapshot()
        # Actual preview endpoint, all 72 reported combinations plus reversed
        # order. Database remains constant across the matrix.
        for fmt in formats:
            for label in labels:
                for message in messages:
                    for mode in ('manual', 'matching-first', 'contradictory-first'):
                        with self.subTest(fmt=fmt,label=label,message=message,mode=mode):
                            different = fmt.format(label=label,title='Data Intern')
                            matching = f'{label}: Software Intern'
                            company = dual if mode == 'manual' else solo
                            rows = {'manual':[different], 'matching-first':[matching,different],
                                    'contradictory-first':[different,matching]}[mode]
                            d = dict(text='\n'.join([f'Company: {company}', *rows,
                                'Job ID: ROLE-B', message]),received_at='2026-12-22T12:00+08:00')
                            if mode == 'manual':
                                d['title'] = 'Software Intern'
                            preview = self.post('/api/notice/preview',d)
                            n = preview['notice']
                            self.assertIsNone(preview['match']['match_id'])
                            self.assertTrue(preview['match']['ambiguous'])
                            self.assertTrue(n.get('requires_review'))
                            self.assertFalse(n['has_explicit_status'])
                            self.assertEqual(n['status'],'waiting')
                            self.assertTrue(all(not n[k] for k in ('deadline','interview_at','interview_reply_by','next_action')))
                            self.assertIn('岗位名称冲突',str(n['warnings']))
                            titles = {e['value'] for e in n['evidence'] if e['field']=='title'}
                            self.assertTrue({'Data Intern','Software Intern'} <= titles)
                            self.assertNotIn('example.invalid/job',str(n['evidence']))
                            self.assertIn('ROLE-B',str(n['evidence']))
        self.assertEqual(snapshot(),before)
        # Replay both actual default-confirmation failures, then manually
        # confirm unchanged and re-import for exactly one history event.
        for company, row, target, data in (
            (dual, b, a, dict(title='Software Intern')),
            (solo, c, c, dict()),
        ):
            with self.subTest(company=company):
                prefix = 'Role: Software Intern\n' if company == solo else ''
                data.update(text=f'Company: {company}\n{prefix}Role:\nData Intern\nJob ID: ROLE-B\n{messages[0]}',
                    received_at='2026-12-22T12:00+08:00')
                p = self.post('/api/notice/preview',data)
                self.post('/api/notice/apply',dict(token=p['token'],application_id=row['id']),expect=400)
                self.assertEqual(snapshot(),before)
                self.assertFalse(self.store.history(row['id']))
                res = self.post('/api/notice/apply',dict(token=p['token'],application_id=target['id'],
                    overrides={'review_confirmed':True}))
                self.assertFalse(res['applied'])
                p = self.post('/api/notice/preview',data)
                self.assertTrue(self.post('/api/notice/apply',dict(token=p['token'],application_id=target['id'],
                    overrides={'review_confirmed':True}))['duplicate'])
                self.assertEqual(snapshot(),before)
                reopened = Store(Path(self.folder.name)/'app.sqlite3')
                self.assertEqual(len(reopened.history(target['id'])),1)
                if row['id'] != target['id']:
                    self.assertFalse(reopened.history(row['id']))

    def test_wrapped_job_name_with_assessment_words_cannot_close_another_role(self):
        company = 'Fictional Wrapped Job Lab'
        app = self.post('/api/application', dict(company=company, title='Software Intern',
            requisition='ROLE-B', status='interview', submitted_at='2026-12-01',
            interview_at='2027-01-20 15:00', interview_reply_by='2027-01-18 14:00'))['application']
        before = self.get('/api/state')
        for title in ('物联网测试实习生', '互联网测试工程师', '在线测评产品经理',
                      'Online Assessment Developer', 'Coding Test Engineer'):
            for manual in ('', 'Software Intern'):
                with self.subTest(title=title, manual=manual):
                    data = dict(text=f'Company: {company}\n岗位名称：\n{title}\nJob ID: ROLE-B\n'
                                'Your application was unsuccessful.',
                                title=manual, received_at='2026-12-22T12:00+08:00')
                    p = self.post('/api/notice/preview', data)
                    self.assertIsNone(p['match']['match_id'])
                    self.assertTrue(p['notice']['requires_review'])
                    self.assertEqual(p['notice']['status'], 'waiting')
                    self.assertIn(title, str(p['notice']))
                    self.post('/api/notice/apply', dict(token=p['token'], application_id=app['id']), expect=400)
        self.assertFalse(self.store.history(app['id']))
        self.assertEqual(self.get('/api/state'), before)

    def test_wrapped_role_selection_and_scope_controls(self):
        from tracker import parse_notice
        cases = (
            ('Role:\nSoftware Intern', '', 'Software Intern'),
            ('Role\n: Software Intern', '', 'Software Intern'),
            ('Job Title: Software Intern https://example.invalid/job', '', 'Software Intern'),
            ('Role: Software Intern\nRole:\nＳＯＦＴＷＡＲＥ Intern', 'Software Intern','Software Intern'),
            ('Role: Software Intern\nRole:\n\nData Intern', 'Software Intern','Software Intern'),
            ('Role: Software Intern\nRole:\n> Old quote\nData Intern', 'Software Intern','Software Intern'),
            ('Role: Software Intern\nRole:\nJob ID: ROLE-B', 'Software Intern','Software Intern'),
            ('Role: Software Intern\nRole: https://example.invalid/Data-Intern', 'Software Intern','Software Intern'),
            ('Role: Software Intern\nRecommended jobs\nRole:\nData Intern', 'Software Intern','Software Intern'),
            ('Role: Software Intern\n> Role:\n> Data Intern', 'Software Intern','Software Intern'),
            ('Role:\nYour application was unsuccessful.', 'Software Intern','Software Intern'),
            ('Job\nTitle: Software Intern', '', 'Software Intern'),
            ('Role: https://example.invalid/Data-Intern', '', ''),
            ('Role:\n\nData Intern', '', ''),
            ('Role:\n> Old quote\nData Intern', '', ''),
            ('Role:\nJob ID: ROLE-B', '', ''),
            ('Role:\nYour application was unsuccessful.', '', ''),
            ('Role:\nOnline assessment invitation.', '', ''),
            ('Role:\nYour online assessment is tomorrow.', '', ''),
            ('Role:\n在线测评', '', ''),
            ('Role:\n请在周五前完成网测。', '', ''),
            ('Role:\n物联网测试实习生', '', '物联网测试实习生'),
            ('Recommended jobs\nRole: Data Intern', '', ''),
            ('Your application for the position of Software Intern was unsuccessful.', '', 'Software Intern'),

        )
        for body, manual, expected in cases:
            with self.subTest(body=body):
                n = parse_notice('Company: Fictional Scope\n'+body+'\nJob ID: ROLE-B\nYour application was unsuccessful.',
                    '2026-12-22T12:00+08:00', title=manual)
                self.assertEqual(n['title'],expected)
                self.assertFalse(n.get('requires_review'))
                self.assertEqual(n['status'],'closed')


    def test_wrapped_role_cannot_bypass_explicit_assessment_review(self):
        from tracker import parse_notice
        prefix = 'Company: Fictional Assessment\nJob ID: ROLE-B\nAssessment ID: TEST-1\n'
        for body in ('Online assessment. Complete within 3 days.',
                     'Your online assessment has been successfully completed.'):
            for field in ('Role:\nData Intern','Role\n: Data Intern',
                          'Role: Data Intern https://example.invalid/job'):
                with self.subTest(body=body,field=field):
                    n = parse_notice(prefix+field+'\n'+body,'2026-12-22T12:00+08:00',title='Software Intern')
                    self.assertTrue(n.get('requires_review'))
                    self.assertFalse(n['has_explicit_status'])
                    self.assertFalse(n['assessment_relative'])
                    self.assertFalse(n['assessment_completion'])
                    self.assertFalse(n['deadline'])
                    self.assertIn('岗位名称冲突',str(n['warnings']))
                    self.assertTrue({'Data Intern','Software Intern'} <= {e['value'] for e in n['evidence'] if e['field']=='title'})
        n = parse_notice(prefix+'Role: Software Intern https://example.invalid/job\nOnline assessment. Complete within 3 days.',
            '2026-12-22T12:00+08:00')
        self.assertFalse(n.get('requires_review'))
        self.assertEqual(n['title'],'Software Intern')
        self.assertEqual(n['assessment_id'],'TEST-1')
        self.assertTrue(n['assessment_relative'])


if __name__=='__main__':
    unittest.main()
