from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json,threading,unittest
from discovery import manual_job,DiscoveryError,fetch_jobs
from workbench import Store

class VerificationTests(unittest.TestCase):
 def setUp(self):
  self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.s=Store(Path(self.tmp.name)/'isolated.sqlite3')
  self.src=self.s.save_source(dict(provider='greenhouse',board='fictionalsource',company='Fictional Source'))
  self.a=manual_job(dict(company='Fictional Source',title='Data Intern',requisition='A-1',url='https://example.invalid/jobs/A'));self.a['source_id']='greenhouse:fictionalsource:A'
  self.b={**self.a,'source_id':'greenhouse:fictionalsource:B','requisition':'B-2','url':'https://example.invalid/jobs/B'}
 def check(self,rows):
  with patch('discovery.fetch_jobs',return_value=rows):return self.s.check_sources(self.src['id'])[0]
 def jobs(self):return self.s.state()['jobs']
 def test_saved_active_job_earlier_deadline_notifies_once_without_editing_ledger(self):
  for old,equal,earlier,shown in (
   ('2027-02-12T20:00+08:00','2027-02-12T12:00+00:00','2027-02-10T11:00+00:00','2027-02-10 19:00 HKT'),
   ('2027-02-12','2027-02-12','2027-02-10','2027-02-10'),
  ):
   with self.subTest(earlier=earlier):
    self.s=Store(Path(self.tmp.name)/('timed.sqlite3' if 'T' in old else 'day.sqlite3'))
    self.src=self.s.save_source(dict(provider='greenhouse',board='fictionalsource',company='Fictional Source'))
    a={**self.a,'deadline':old}
    b={**self.b,'deadline':old}
    self.assertTrue(self.check([a,b])['baseline'])
    jobs0={j['requisition']:j for j in self.jobs()}
    app=self.s.save_job_as_application(jobs0['A-1']['id'])
    other=self.s.save_job_as_application(jobs0['B-2']['id'])
    self.check([{**a,'deadline':equal},b])
    self.assertEqual(self.s.state()['notifications'],[])
    change=self.check([{**a,'deadline':earlier},b])
    self.assertEqual((change['new'],change['reopened'],change['closed']),(0,0,0))
    notes=self.s.state()['notifications']
    self.assertEqual(len(notes),1)
    self.assertIn('截止提前',notes[0]['title'])
    self.assertIn('A-1',notes[0]['body'])
    self.assertIn(shown,notes[0]['body'])
    self.assertEqual(notes[0]['url'],a['url'])
    self.s=Store(self.s.file)
    self.check([{**a,'deadline':earlier},b]);self.check([b]);self.check([{**a,'deadline':earlier},b])
    self.assertEqual(self.s.state()['notifications'],notes)
    self.assertCountEqual(self.s.applications(),[app,other])
    jobs={j['requisition']:j for j in self.jobs()}
    self.assertEqual([(jobs[k]['id'],jobs[k]['active']) for k in jobs0],
                     [(jobs0[k]['id'],jobs0[k]['active']) for k in jobs0])
    self.assertEqual((jobs['A-1']['deadline'],jobs['B-2']['deadline']),(earlier,old))

 def test_deadline_review_ignores_unlinked_advanced_missing_and_mixed_precision(self):
  old='2027-02-12'
  a={**self.a,'deadline':old}
  b={**self.b,'deadline':old}
  self.check([a,b])
  jobs={j['requisition']:j for j in self.jobs()}
  app=self.s.save_job_as_application(jobs['A-1']['id'])
  self.check([{**a,'deadline':'2027-02-10T14:00+08:00'},{**b,'deadline':'2027-02-10'}])
  self.check([{**a,'deadline':''},b])
  self.check([{**a,'deadline':'2027-02-10'},b])
  self.assertEqual(self.s.state()['notifications'],[])
  self.assertEqual(self.s.applications(),[app])
  self.s.save_application({**app,'status':'submitted'})
  self.check([{**a,'deadline':'2027-02-09'},b])
  self.assertEqual(self.s.state()['notifications'],[])

 def test_earlier_source_deadline_after_an_omission_still_notifies_once(self):
  old='2027-02-12'
  early='2027-02-10'
  a={**self.a,'deadline':old}
  b={**self.b,'deadline':old}
  self.check([a,b])
  apps=[self.s.save_job_as_application(j['id']) for j in self.jobs()]
  self.check([{**a,'deadline':''},b])
  self.s=Store(self.s.file)
  self.check([{**a,'deadline':''},b])
  jobs={j['requisition']:j for j in self.jobs()}
  self.assertEqual([jobs[k]['deadline'] for k in ('A-1','B-2')],['',old])
  self.assertEqual(self.s.state()['notifications'],[])
  self.check([{**a,'deadline':early},b])
  notes=self.s.state()['notifications']
  self.assertEqual(len(notes),1)
  self.assertIn('截止提前',notes[0]['title'])
  self.assertIn(f'A-1 · {old} → {early}',notes[0]['body'])
  self.assertEqual(notes[0]['url'],a['url'])
  self.check([{**a,'deadline':''},b])
  self.check([{**a,'deadline':early},b])
  self.assertEqual(self.s.state()['notifications'],notes)
  self.assertCountEqual(self.s.applications(),apps)

 def test_closed_role_does_not_carry_an_omitted_deadline_past_reopening(self):
  a={**self.a,'deadline':'2027-02-12'}
  self.check([a])
  app=self.s.save_job_as_application(self.jobs()[0]['id'])
  gap={**a,'deadline':''}
  self.check([gap])
  self.check([])
  job=self.jobs()[0]
  self.s.confirm_job_closed(dict(id=job['id'],token=job['source_verification']['close_token'],
     reviewed=True,evidence_url=job['url'],reason='Synthetic closed page'))
  self.assertEqual(self.check([gap])['reopened'],1)
  self.check([{**a,'deadline':'2027-02-10'}])
  self.assertEqual([n['title'] for n in self.s.state()['notifications']],['岗位重新开放 · Fictional Source'])
  self.assertEqual(self.s.applications(),[app])

 def test_an_earlier_ledger_deadline_and_a_reopened_role_do_not_send_deadline_alerts(self):
  a={**self.a,'deadline':'2027-02-12'}
  self.check([a])
  job=self.jobs()[0]
  app=self.s.save_job_as_application(job['id'])
  app=self.s.save_application({**app,'deadline':'2027-02-08'})
  a={**a,'deadline':'2027-02-10'}
  self.check([a])
  self.assertEqual(self.s.state()['notifications'],[])
  # Even when the ledger is later again, a confirmed reopening sends only
  # the existing reopening notification (not two notifications).
  app=self.s.save_application({**app,'deadline':'2027-02-12'})
  self.check([])
  job=self.jobs()[0]
  self.s.confirm_job_closed(dict(id=job['id'],token=job['source_verification']['close_token'],
     reviewed=True,evidence_url=job['url'],reason='Synthetic closed page'))
  self.assertEqual(self.check([{**a,'deadline':'2027-02-09'}])['reopened'],1)
  self.assertEqual([n['title'] for n in self.s.state()['notifications']],['岗位重新开放 · Fictional Source'])
  self.assertEqual(self.s.applications(),[app])

 def test_pause_persists_without_losing_baseline_or_creating_reminders(self):
  self.check([self.a])
  original=self.jobs()[0]; app=self.s.save_job_as_application(original['id'])
  src=self.s.state()['sources'][0]; token=src['source_instance']
  self.s.set_source_enabled(src['id'],False,token)
  self.s=Store(self.s.file)
  self.assertEqual(self.s.state()['sources'][0]['enabled'],0)
  self.assertTrue(self.s.state()['sources'][0]['initialized'])
  with patch('discovery.fetch_jobs') as fetch:
   self.assertEqual(self.s.check_sources(include_demo=False),[])
   self.assertTrue(self.s.check_sources(src['id'])[0]['paused'])
   fetch.assert_not_called()
  self.assertEqual(self.jobs()[0]['id'],original['id'])
  self.assertTrue(self.jobs()[0]['active'])
  self.assertEqual(self.s.applications(),[app])
  self.s.set_source_enabled(src['id'],True,token)
  result=self.check([self.a,self.b])
  self.assertEqual((result['baseline'],result['new']),(False,1))
  self.assertEqual(self.check([self.a,self.b])['new'],0)
  self.assertEqual(len(self.s.state()['notifications']),1)

 def test_pause_discards_inflight_result_even_after_resume(self):
  self.check([self.a])
  src=self.s.state()['sources'][0]; token=src['source_instance']
  entered=threading.Event(); release=threading.Event(); results=[]
  def fetch(_):
   entered.set()
   if not release.wait(4): raise TimeoutError('Fictional test release timed out')
   return [self.a,self.b]
  with patch('discovery.fetch_jobs',side_effect=fetch):
   worker=threading.Thread(target=lambda:results.extend(self.s.check_sources(src['id'])))
   worker.start()
   try:
    self.assertTrue(entered.wait(3))
    self.s.set_source_enabled(src['id'],False,token)
    self.s.set_source_enabled(src['id'],True,token)
   finally:
    release.set(); worker.join(4)
  self.assertFalse(worker.is_alive())
  self.assertTrue(results[0]['skipped'])
  self.assertEqual(len(self.jobs()),1)
  self.assertEqual(self.s.state()['notifications'],[])
  self.assertEqual(self.check([self.a,self.b])['new'],1)

 def test_empty_anomaly_keeps_last_state_and_application(self):
  self.check([self.a]);job=self.jobs()[0];app=self.s.save_job_as_application(job['id']);r=self.check([])
  self.assertEqual(r['closed'],0);self.assertEqual(r['unverified'],1);self.assertTrue(self.jobs()[0]['active']);self.assertTrue(self.jobs()[0]['source_verification']['uncertain'])
  self.assertEqual(self.s.applications()[0],app);self.assertEqual(self.s.state()['notifications'],[])
  r=self.check([self.a]);self.assertEqual(r['reopened'],0);self.assertFalse(self.jobs()[0]['source_verification']['uncertain'])
 def test_partial_snapshot_distinguishes_returned_from_absent_jobs(self):
  self.check([self.a,self.b]);self.check([self.a])
  jobs={j['requisition']:j for j in self.jobs()}
  self.assertFalse(jobs['A-1']['source_verification']['uncertain'])
  self.assertIn('本次接口返回',jobs['A-1']['source_verification']['message'])
  self.assertTrue(jobs['B-2']['source_verification']['uncertain'])
  self.assertTrue(jobs['B-2']['active'])
  self.assertIn('暂不可核实',self.s.state()['sources'][0]['last_error'])
  with patch('discovery.fetch_jobs',side_effect=TimeoutError('synthetic offline')):
   self.s.check_sources(self.src['id'])
  self.assertTrue(all(j['source_verification']['uncertain'] for j in self.jobs()))
  self.check([self.a,self.b])
  self.assertTrue(all(not j['source_verification']['uncertain'] for j in self.jobs()))
  self.assertEqual(self.s.state()['notifications'],[])
 def test_confirmed_closure_is_not_claimed_as_returned_by_later_snapshot(self):
  self.check([self.a,self.b]);self.check([self.a])
  b=next(j for j in self.jobs() if j['requisition']=='B-2')
  self.s.confirm_job_closed(dict(id=b['id'],token=b['source_verification']['close_token'],reviewed=True,evidence_url=b['url'],reason='Synthetic original page confirms closure'))
  self.check([self.a])
  jobs={j['requisition']:j for j in self.jobs()}
  self.assertFalse(jobs['A-1']['source_verification']['uncertain'])
  self.assertFalse(jobs['B-2']['active'])
  self.assertNotIn('本次接口返回',jobs['B-2']['source_verification']['message'])
  self.assertTrue(jobs['B-2']['source_verification']['closure_evidence'])
  self.assertEqual(self.check([self.a,self.b])['reopened'],1)
  self.assertFalse(next(j for j in self.jobs() if j['requisition']=='B-2')['source_verification']['uncertain'])
 def test_first_empty_is_unknown_not_confirmed_no_hiring(self):
  self.check([]);self.assertFalse(self.s.state()['sources'][0]['initialized']);self.assertIn('暂不可核实',self.s.state()['sources'][0]['last_error'])
  self.assertTrue(self.check([self.a])['baseline'])
 def test_timeout_request_and_parse_failure_preserve_jobs(self):
  self.check([self.a]);original=self.jobs()[0]['id']
  for error in [TimeoutError('synthetic timeout'),DiscoveryError('synthetic HTTP 500'),DiscoveryError('invalid JSON')]:
   with patch('discovery.fetch_jobs',side_effect=error):r=self.s.check_sources(self.src['id'])[0]
   self.assertIn('error',r);self.assertTrue(self.jobs()[0]['active']);self.assertEqual(self.jobs()[0]['id'],original);self.assertTrue(self.jobs()[0]['source_verification']['uncertain'])
  self.check([self.a]);self.assertFalse(self.jobs()[0]['source_verification']['uncertain'])
 def test_old_snapshot_absence_cannot_close_newer_job(self):
  self.check([self.a]);self.check([self.a,self.b]);r=self.check([self.a])
  self.assertEqual(r['closed'],0);self.assertEqual(len(self.jobs()),2);self.assertTrue(all(j['active'] for j in self.jobs()))
 def test_explicit_original_page_evidence_closes_only_reviewed_job(self):
  self.check([self.a,self.b]);self.check([]);a=next(j for j in self.jobs() if j['requisition']=='A-1')
  args=dict(id=a['id'],token=a['source_verification']['close_token'],reviewed=True,evidence_url=a['url'],reason='Synthetic original page explicitly says closed')
  with self.assertRaises(ValueError):self.s.confirm_job_closed({**args,'reviewed':False})
  with self.assertRaises(ValueError):self.s.confirm_job_closed({**args,'evidence_url':'https://other.invalid/'})
  self.s.confirm_job_closed(args);jobs=self.jobs();self.assertFalse(next(j for j in jobs if j['id']==a['id'])['active']);self.assertTrue(next(j for j in jobs if j['id']!=a['id'])['active'])
  self.assertEqual(self.check([self.a,self.b])['reopened'],1)
  with self.s.connect() as db:self.assertEqual(db.execute("SELECT count(*) FROM settings WHERE key LIKE 'source_evidence:%'").fetchone()[0],1)
 def test_stale_confirmation_rejected_after_new_attempt(self):
  self.check([self.a]);self.check([]);a=self.jobs()[0];token=a['source_verification']['close_token']
  with patch('discovery.fetch_jobs',side_effect=TimeoutError('offline')):self.s.check_sources(self.src['id'])
  self.assertFalse(self.jobs()[0]['source_verification']['close_token'])
  with self.assertRaisesRegex(ValueError,'过期'):self.s.confirm_job_closed(dict(id=a['id'],token=token,reviewed=True,evidence_url=a['url'],reason='closed'))
 def test_late_request_cannot_overwrite_newer_snapshot(self):
  self.check([self.a]);entered=threading.Event();release=threading.Event();results=[]
  def fetch(_):
   if threading.current_thread().name=='old-snapshot':entered.set();release.wait(4);return []
   return [self.a,self.b]
  with patch('discovery.fetch_jobs',side_effect=fetch):
   worker=threading.Thread(name='old-snapshot',target=lambda:results.extend(self.s.check_sources(self.src['id'])));worker.start();self.assertTrue(entered.wait(3))
   self.s.check_sources(self.src['id']);release.set();worker.join(4);self.assertFalse(worker.is_alive())
  self.assertTrue(results[0]['skipped']);self.assertNotIn('error',results[0]);self.assertIn('较旧请求',results[0]['reason']);self.assertTrue(all(j['active'] for j in self.jobs()));self.assertTrue(all(not j['source_verification']['uncertain'] for j in self.jobs()))
 def test_aged_record_is_unverified_without_changing_status(self):
  self.check([self.a])
  with self.s.connect(True) as db:
   row=db.execute('SELECT value FROM settings WHERE key=?',('source_review:'+str(self.src['id']),)).fetchone();info=json.loads(row[0]);info['seen_at'][self.a['source_id']]='2020-01-01T00:00:00+00:00';db.execute('UPDATE settings SET value=? WHERE key=?',(json.dumps(info),'source_review:'+str(self.src['id'])))
  self.assertTrue(self.jobs()[0]['active']);self.assertTrue(self.jobs()[0]['source_verification']['uncertain'])
 def test_deleted_source_response_cannot_populate_reused_source_id(self):
  self.check([self.a])
  app=self.s.save_job_as_application(self.jobs()[0]['id'])
  entered=threading.Event();release=threading.Event();results=[]
  def fetch(_):
   entered.set();release.wait(4);return [self.a,self.b]
  with patch('discovery.fetch_jobs',side_effect=fetch):
   worker=threading.Thread(target=lambda:results.extend(self.s.check_sources(self.src['id'])))
   worker.start()
   try:
    self.assertTrue(entered.wait(3))
    self.s.delete_source(self.src['id'])
    replacement=self.s.save_source(dict(provider='greenhouse',board='newfictionalsource',company='New Fictional Source'))
    self.assertEqual(replacement['id'],self.src['id'])
   finally:
    release.set();worker.join(4)
  self.assertFalse(worker.is_alive())
  self.assertEqual(self.jobs(),[])
  self.assertFalse(self.s.state()['sources'][0]['initialized'])
  self.assertEqual(self.s.applications()[0],app)
  self.assertEqual(self.s.state()['notifications'],[])
  with self.s.connect() as db:
   for prefix in ('source_check:','source_review:'):
    self.assertIsNone(db.execute('SELECT value FROM settings WHERE key=?',(prefix+str(replacement['id']),)).fetchone())
 def test_new_source_clears_orphaned_legacy_poll_state(self):
  self.check([self.a])
  # Simulate a source removed using the earlier implementation.
  with self.s.connect(True) as db:
   db.execute('DELETE FROM sources WHERE id=?',(self.src['id'],))
  replacement=self.s.save_source(dict(provider='greenhouse',board='replacement',company='Replacement'))
  self.assertEqual(replacement['id'],self.src['id'])
  with self.s.connect() as db:
   for prefix in ('source_check:','source_review:'):
    self.assertIsNone(db.execute('SELECT value FROM settings WHERE key=?',(prefix+str(replacement['id']),)).fetchone())
  self.assertEqual(self.jobs(),[])
  self.assertFalse(self.s.state()['sources'][0]['initialized'])
 def test_batch_poll_skips_source_replaced_before_request_starts(self):
  previous=self.s.save_source(dict(provider='greenhouse',board='oldsecond',company='Old Second'))
  entered=threading.Event();release=threading.Event();calls=[];results=[]
  def fetch(source):
   calls.append(source['board'])
   if source['id']==self.src['id']:
    entered.set();release.wait(4)
   return []
  with patch('discovery.fetch_jobs',side_effect=fetch):
   worker=threading.Thread(target=lambda:results.extend(self.s.check_sources()))
   worker.start()
   try:
    self.assertTrue(entered.wait(3))
    self.s.delete_source(previous['id'])
    replacement=self.s.save_source(dict(provider='greenhouse',board='newsecond',company='New Second'))
    self.assertEqual(replacement['id'],previous['id'])
   finally:
    release.set();worker.join(4)
  self.assertFalse(worker.is_alive())
  self.assertEqual(calls,[self.src['board']])
  self.assertTrue(results[-1]['skipped']);self.assertNotIn('error',results[-1]);self.assertIn('旧请求已跳过',results[-1]['reason'])
  self.assertEqual(self.s.state()['sources'][-1]['last_checked'],'')
 def test_batch_same_board_recreation_needs_own_baseline(self):
  previous=self.s.save_source(dict(provider='greenhouse',board='sameboard',company='Old Second'))
  entered=threading.Event();release=threading.Event();calls=[];results=[]
  def fetch(source):
   calls.append(source['board'])
   if source['id']==self.src['id']:
    entered.set();release.wait(4);return [self.a]
   return [{**self.a,'source_id':'greenhouse:sameboard:D','company':source['company'],'title':'D role','requisition':'D-001'}]
  with patch('discovery.fetch_jobs',side_effect=fetch):
   worker=threading.Thread(target=lambda:results.extend(self.s.check_sources()))
   worker.start()
   try:
    self.assertTrue(entered.wait(3))
    self.s.delete_source(previous['id'])
    replacement=self.s.save_source(dict(provider='greenhouse',board='sameboard',company='New Second'))
    self.assertEqual(replacement['id'],previous['id'])
   finally:
    release.set();worker.join(4)
   self.assertFalse(worker.is_alive())
   self.assertEqual(calls,[self.src['board']])
   self.assertTrue(results[-1]['skipped'])
   self.assertNotIn('error',results[-1])
   fresh=next(x for x in self.s.state()['sources'] if x['id']==replacement['id'])
   self.assertEqual(fresh['last_checked'],'')
   self.assertFalse(fresh['initialized'])
   self.assertFalse([j for j in self.jobs() if j['board_id']==replacement['id']])
   baseline=self.s.check_sources(replacement['id'])[0]
   self.assertTrue(baseline['baseline'])
   self.assertEqual(baseline['new'],0)
   self.assertEqual(next(j for j in self.jobs() if j['requisition']=='D-001')['company'],'New Second')
 def test_rename_keeps_baseline_and_current_display_name(self):
  self.check([self.a])
  app=self.s.save_job_as_application(self.jobs()[0]['id'])
  renamed=self.s.save_source({**self.src,'company':'Renamed Source'})
  self.assertTrue(renamed['initialized'])
  self.assertEqual(self.jobs()[0]['company'],'Renamed Source')
  entered=threading.Event();release=threading.Event();results=[]
  def fetch(_):
   entered.set();release.wait(4);return [self.a,self.b]
  with patch('discovery.fetch_jobs',side_effect=fetch):
   worker=threading.Thread(target=lambda:results.extend(self.s.check_sources(self.src['id'])))
   worker.start()
   try:
    self.assertTrue(entered.wait(3))
    self.s.save_source({**self.src,'company':'Latest Display'})
   finally:
    release.set();worker.join(4)
  self.assertFalse(worker.is_alive())
  self.assertFalse(results[0]['baseline'])
  self.assertEqual(results[0]['new'],1)
  self.assertTrue(all(j['company']=='Latest Display' for j in self.jobs()))
  self.assertTrue(all('Latest Display' in x['title'] for x in self.s.state()['notifications']))
  self.assertEqual(self.s.applications()[0],app)
 def test_stale_failure_is_skipped_and_does_not_mark_replacement(self):
  entered=threading.Event();release=threading.Event();results=[]
  def fail(_):
   entered.set();release.wait(4);raise DiscoveryError('old request HTTP failure')
  with patch('discovery.fetch_jobs',side_effect=fail):
   worker=threading.Thread(target=lambda:results.extend(self.s.check_sources(self.src['id'])))
   worker.start()
   try:
    self.assertTrue(entered.wait(3))
    self.s.delete_source(self.src['id'])
    fresh=self.s.save_source({**self.src,'id':None,'company':'Replacement'})
    self.assertEqual(fresh['id'],self.src['id'])
   finally:
    release.set();worker.join(4)
  self.assertFalse(worker.is_alive())
  self.assertTrue(results[0]['skipped'])
  self.assertNotIn('error',results[0])
  self.assertEqual(self.s.state()['sources'][0]['last_error'],'')
  self.assertEqual(self.s.state()['sources'][0]['last_checked'],'')

 def test_migration_and_rename_keep_existing_instance_and_baseline(self):
  self.check([self.a])
  with self.s.connect(True) as db:
   db.execute("DELETE FROM settings WHERE key LIKE 'source_instance:%'")
  filename=self.s.file
  migrated=Store(filename)
  def instance():
   with migrated.connect() as db:
    return db.execute('SELECT value FROM settings WHERE key=?',(f"source_instance:{self.src['id']}",)).fetchone()[0]
  token=instance()
  self.assertTrue(token)
  self.assertTrue(migrated.state()['sources'][0]['initialized'])
  migrated.save_source({**self.src,'company':'New Display'})
  self.assertEqual(instance(),token)
  self.assertEqual(Store(filename).state()['sources'][0]['company'],'New Display')
  self.assertEqual(instance(),token)
  migrated.delete_source(self.src['id'])
  recreated=migrated.save_source({**self.src,'id':None})
  self.assertEqual(recreated['id'],self.src['id'])
  self.assertNotEqual(instance(),token)
  self.assertFalse(recreated['initialized'])
 def test_automatic_batch_excludes_demo_and_protects_recreated_source(self):
  demo=self.s.save_source(dict(provider='demo',board='sample',company='Demo'))
  previous=self.s.save_source(dict(provider='greenhouse',board='second',company='Old Second'))
  entered=threading.Event();release=threading.Event();calls=[];results=[]
  def fetch(source):
   calls.append(source['id'])
   if source['id']==self.src['id']:
    entered.set();release.wait(4)
   return [self.a]
  with patch('discovery.fetch_jobs',side_effect=fetch):
   worker=threading.Thread(target=lambda:results.extend(self.s.check_sources(include_demo=False)))
   worker.start()
   try:
    self.assertTrue(entered.wait(3))
    self.s.delete_source(previous['id'])
    fresh=self.s.save_source({**previous,'id':None})
    self.assertEqual(fresh['id'],previous['id'])
   finally:
    release.set();worker.join(4)
  self.assertFalse(worker.is_alive())
  self.assertEqual(calls,[self.src['id']])
  self.assertEqual([r['id'] for r in results],[self.src['id'],fresh['id']])
  self.assertTrue(results[-1]['skipped'])
  self.assertTrue(all(s['last_checked']=='' for s in self.s.state()['sources'] if s['id'] in (demo['id'],fresh['id'])))
 def test_deleted_source_without_replacement_returns_a_skip(self):
  entered=threading.Event();release=threading.Event();results=[]
  def fetch(_):
   entered.set();release.wait(4);return [self.a]
  with patch('discovery.fetch_jobs',side_effect=fetch):
   worker=threading.Thread(target=lambda:results.extend(self.s.check_sources(self.src['id'])))
   worker.start()
   try:
    self.assertTrue(entered.wait(3))
    self.s.delete_source(self.src['id'])
   finally:
    release.set();worker.join(4)
  self.assertFalse(worker.is_alive())
  self.assertEqual(len(results),1)
  self.assertTrue(results[0]['skipped'])
  self.assertNotIn('error',results[0])
  self.assertEqual(self.jobs(),[])

 def test_inflight_same_board_recreation_keeps_prior_application(self):
  self.check([self.a]);app=self.s.save_job_as_application(self.jobs()[0]['id'])
  entered=threading.Event();release=threading.Event();results=[]
  def fetch(_):
   entered.set();release.wait(4);return [self.a,self.b]
  with patch('discovery.fetch_jobs',side_effect=fetch):
   worker=threading.Thread(target=lambda:results.extend(self.s.check_sources(self.src['id'])))
   worker.start()
   try:
    self.assertTrue(entered.wait(3))
    self.s.delete_source(self.src['id'])
    replacement=self.s.save_source({**self.src,'id':None,'company':'Replacement'})
    self.assertEqual(replacement['id'],self.src['id'])
   finally:
    release.set();worker.join(4)
  self.assertFalse(worker.is_alive())
  self.assertTrue(results[0]['skipped'])
  self.assertNotIn('error',results[0])
  self.assertEqual(self.jobs(),[])
  self.assertFalse(self.s.state()['sources'][0]['initialized'])
  self.assertEqual(self.s.applications()[0],app)
  self.assertEqual(self.s.state()['notifications'],[])
 def test_active_blank_failure_is_still_reported_as_failure(self):
  with patch('discovery.fetch_jobs',side_effect=TimeoutError()):result=self.s.check_sources()[0]
  self.assertTrue(result['error'])
  self.assertNotIn('skipped',result)
  self.assertEqual(self.s.state()['sources'][0]['last_error'],result['error'])
