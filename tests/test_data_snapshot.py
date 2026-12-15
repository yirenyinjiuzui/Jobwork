from contextlib import closing
from pathlib import Path
import hashlib,shutil,sqlite3,subprocess,sys,tempfile,unittest
from data_snapshot import snapshot
from workbench import Store

class SnapshotTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory(prefix='备份 [测试] ');self.addCleanup(self.tmp.cleanup)
  self.root=Path(self.tmp.name);self.src=self.root/'原始 [数据].sqlite3';self.dst=self.root/'备份 [新].sqlite3';self.store=Store(self.src)
 def test_active_wal_committed_and_uncommitted_restore(self):
  with closing(sqlite3.connect(self.src)) as writer:
   writer.execute('PRAGMA wal_autocheckpoint=0');writer.execute('PRAGMA wal_checkpoint(TRUNCATE)')
   saved=self.store.save_application(dict(company='Fictional Harbor',title='Intern',status='submitted'))
   shutil.copyfile(self.src,self.root/'main-only.sqlite3')
   with closing(sqlite3.connect(self.root/'main-only.sqlite3')) as copy:self.assertEqual(copy.execute('SELECT count(*) FROM applications').fetchone()[0],0)
   writer.execute("INSERT INTO settings VALUES ('uncommitted','synthetic')")
   schema=writer.execute('SELECT type,name,sql FROM sqlite_master ORDER BY type,name').fetchall()
   result=snapshot(self.src,self.dst);self.assertEqual(result['counts']['applications'],1)
   restored=self.root/'还原 [新].sqlite3';snapshot(self.dst,restored)
   with closing(sqlite3.connect(restored)) as db:
    self.assertEqual(db.execute("SELECT count(*) FROM settings WHERE key='uncommitted'").fetchone()[0],0)
    self.assertEqual(schema,db.execute('SELECT type,name,sql FROM sqlite_master ORDER BY type,name').fetchall())
    self.assertEqual(db.execute('PRAGMA journal_mode').fetchone()[0],'delete')
   self.assertEqual(Store(restored).applications()[0]['id'],saved['id']);writer.rollback()
  self.assertEqual(result['sha256'],hashlib.sha256(self.dst.read_bytes()).hexdigest());self.assertFalse(Path(str(self.dst)+'-wal').exists())
 def test_source_missing_never_creates_source_or_target(self):
  missing=self.root/'missing.sqlite3'
  with self.assertRaises(FileNotFoundError):snapshot(missing,self.dst)
  self.assertFalse(missing.exists());self.assertFalse(self.dst.exists())
 def test_existing_destination_and_source_refused(self):
  self.dst.write_bytes(b'KEEP')
  with self.assertRaises(FileExistsError):snapshot(self.src,self.dst)
  self.assertEqual(self.dst.read_bytes(),b'KEEP')
  with self.assertRaises(FileExistsError):snapshot(self.src,self.src)
 def test_existing_sidecar_refused(self):
  side=Path(str(self.dst)+'-wal');side.write_bytes(b'KEEP')
  with self.assertRaises(FileExistsError):snapshot(self.src,self.dst)
  self.assertEqual(side.read_bytes(),b'KEEP');self.assertFalse(self.dst.exists())
 def test_invalid_or_unrelated_source_cleans_only_new_destination(self):
  for content in (b'not a database',b''):
   bad=self.root/'bad';bad.write_bytes(content)
   with self.assertRaises((sqlite3.Error,ValueError)):snapshot(bad,self.dst)
   self.assertFalse(self.dst.exists());self.assertEqual(bad.read_bytes(),content)
 def test_parent_missing_fails(self):
  with self.assertRaises(ValueError):snapshot(self.src,self.root/'missing'/'new.db')
  self.assertFalse((self.root/'missing').exists())
 def test_cli_success_failure_and_interactive(self):
  script=Path(__file__).resolve().parents[1]/'launch.py'
  def run(*args,input=None):return subprocess.run([sys.executable,'-B',str(script),'--data-tools',*args],input=input,text=True,capture_output=True)
  result=run('backup',str(self.src),str(self.dst));self.assertEqual(result.returncode,0,result.stderr)
  self.assertIn('integrity_check=ok',result.stdout);self.assertIn('SHA256:',result.stdout)
  self.assertNotEqual(run('restore',str(self.src),str(self.dst)).returncode,0)
  new=self.root/'interactive.sqlite3';result=run(input=f'2\n{self.dst}\n{new}\n');self.assertEqual(result.returncode,0,result.stderr);self.assertTrue(new.exists())
 def test_verify_existing_backup_without_restore_or_source_changes(self):
  script=Path(__file__).resolve().parents[1]/'launch.py'
  self.store.save_application(dict(company='Fictional Verify',title='Intern'))
  snapshot(self.src,self.dst)
  original=self.dst.read_bytes()
  def run(*args,input=None):return subprocess.run([sys.executable,'-B',str(script),'--data-tools',*args],input=input,text=True,capture_output=True)
  result=run('verify',str(self.dst));self.assertEqual(result.returncode,0,result.stderr)
  self.assertIn('VERIFIED',result.stdout);self.assertIn('Applications: 1',result.stdout)
  self.assertIn(hashlib.sha256(original).hexdigest(),result.stdout)
  interactive=run(input=f'3\n{self.dst}\n');self.assertEqual(interactive.returncode,0,interactive.stderr)
  self.assertIn('VERIFIED',interactive.stdout)
  self.assertEqual(original,self.dst.read_bytes())
  self.assertFalse(Path(str(self.dst)+'-wal').exists())
  bad=self.root/'bad.sqlite3';bad.write_bytes(b'not a database')
  self.assertNotEqual(run('verify',str(bad)).returncode,0)
  self.assertEqual(bad.read_bytes(),b'not a database')
  self.assertNotEqual(run('verify',str(self.dst),str(self.root/'unexpected.db')).returncode,0)
  self.assertFalse((self.root/'unexpected.db').exists())
  unrelated=self.root/'unrelated.sqlite3'
  with closing(sqlite3.connect(unrelated)) as db:db.execute('CREATE TABLE unrelated (x TEXT)')
  self.assertNotEqual(run('verify',str(unrelated)).returncode,0)
  # A copied WAL-mode main file is not sufficient evidence of a standalone backup.
  wal_only=self.root/'wal-mode.sqlite3'
  with closing(sqlite3.connect(wal_only)) as db:
   db.execute('PRAGMA journal_mode=WAL')
   db.execute('CREATE TABLE example (x TEXT)')
  self.assertNotEqual(run('verify',str(wal_only)).returncode,0)
  side=Path(str(self.dst)+'-wal');side.write_bytes(b'KEEP')
  self.assertNotEqual(run('verify',str(self.dst)).returncode,0)
  self.assertEqual(side.read_bytes(),b'KEEP')
  self.assertEqual(original,self.dst.read_bytes())

 def test_verify_expected_checksum_distinguishes_two_valid_backups_with_same_counts(self):
  script=Path(__file__).resolve().parents[1]/'launch.py'
  self.store.save_application(dict(company='Fictional Snapshot A',title='Intern'))
  expected=snapshot(self.src,self.dst)['sha256']
  other_source=Store(self.root/'other source.sqlite3')
  other_source.save_application(dict(company='Fictional Snapshot B',title='Intern'))
  other=self.root/'备份 [另一份].sqlite3'
  other_hash=snapshot(self.root/'other source.sqlite3',other)['sha256']
  self.assertNotEqual(other_hash,expected)
  def run(*args,input=None):return subprocess.run([sys.executable,'-B',str(script),'--data-tools',*args],input=input,text=True,capture_output=True)
  before={p.name:p.read_bytes() for p in (self.dst,other)}
  valid=run('verify',str(self.dst),'--expected-sha256',expected.upper())
  self.assertEqual(valid.returncode,0,valid.stderr);self.assertIn('SHA256 matches',valid.stdout)
  self.assertEqual(run('verify',str(other)).returncode,0,'the other backup is structurally valid')
  wrong=run('verify',str(other),'--expected-sha256',expected)
  self.assertNotEqual(wrong.returncode,0);self.assertIn('SHA256 does not match',wrong.stderr);self.assertNotIn('VERIFIED',wrong.stdout)
  self.assertIn(other_hash,wrong.stderr)
  interactive=run(input=f'4\n{self.dst}\n{expected}\n')
  self.assertEqual(interactive.returncode,0,interactive.stderr);self.assertIn('SHA256 matches',interactive.stdout)
  self.assertNotEqual(run(input=f'4\n{self.dst}\n\n').returncode,0)
  self.assertIn('64 hexadecimal',run('verify',str(self.dst),'--expected-sha256','x'*64).stderr)
  invalid=self.root/'corrupt.sqlite3';invalid.write_bytes(b'invalid sqlite')
  self.assertNotEqual(run('verify',str(invalid),'--expected-sha256',hashlib.sha256(invalid.read_bytes()).hexdigest()).returncode,0)
  unintended=self.root/'never create.sqlite3'
  self.assertNotEqual(run('backup',str(self.dst),str(unintended),'--expected-sha256',expected).returncode,0)
  self.assertFalse(unintended.exists())
  for path in (self.dst,other):
   self.assertEqual(path.read_bytes(),before[path.name])
   self.assertFalse(any(Path(str(path)+suffix).exists() for suffix in ('-wal','-shm','-journal')))

 def test_existing_backup_unchanged_after_restore(self):
  snapshot(self.src,self.dst);before=self.dst.read_bytes();snapshot(self.dst,self.root/'restore.sqlite3');self.assertEqual(before,self.dst.read_bytes())


 def test_restore_with_expected_checksum_selects_exact_backup(self):
  self.store.save_application(dict(company='Fictional Snapshot A',title='Intern'))
  expected=snapshot(self.src,self.dst)['sha256']
  source_b=self.root/'source B.sqlite3'
  Store(source_b).save_application(dict(company='Fictional Snapshot B',title='Intern'))
  backup_b=self.root/'备份 [乙].sqlite3'
  snapshot(source_b,backup_b)
  original={p:p.read_bytes() for p in (self.dst,backup_b)}
  script=Path(__file__).resolve().parents[1]/'launch.py'
  def run(*args,input=None):
   return subprocess.run([sys.executable,'-B',str(script),'--data-tools',*args],input=input,text=True,capture_output=True)
  target=self.root/'还原 [新].sqlite3'
  wrong=run('restore',str(backup_b),str(target),'--expected-sha256',expected)
  self.assertNotEqual(wrong.returncode,0)
  self.assertIn('SHA256 does not match',wrong.stderr)
  self.assertNotIn('SUCCESS',wrong.stdout)
  self.assertFalse([p for p in self.root.iterdir() if p.name.startswith(target.name)])
  for invalid in ('','g'*64):
   self.assertIn('64 hexadecimal',run('restore',str(self.dst),str(target),'--expected-sha256',invalid).stderr)
   self.assertFalse(target.exists())
  correct=run('restore',str(self.dst),str(target),'--expected-sha256',expected.upper())
  self.assertEqual(correct.returncode,0,correct.stderr)
  self.assertIn('SUCCESS',correct.stdout)
  self.assertIn('Source backup SHA256 matches',correct.stdout)
  self.assertEqual(Store(target).applications()[0]['company'],'Fictional Snapshot A')
  target_bytes=target.read_bytes()
  self.assertNotEqual(run('restore',str(self.dst),str(target),'--expected-sha256',expected).returncode,0)
  self.assertEqual(target.read_bytes(),target_bytes)
  interactive=self.root/'还原 [菜单].sqlite3'
  result=run(input=f'5\n{self.dst}\n{interactive}\n{expected}\n')
  self.assertEqual(result.returncode,0,result.stderr)
  self.assertEqual(Store(interactive).applications()[0]['company'],'Fictional Snapshot A')
  for path,before in original.items():
   self.assertEqual(path.read_bytes(),before)
   self.assertEqual([p for p in self.root.iterdir() if p.name.startswith(path.name)],[path])

 def test_restore_uses_same_bytes_that_were_checked(self):
  from unittest.mock import patch
  from data_snapshot import restore_verified
  self.store.save_application(dict(company='Fictional verified',title='Intern'))
  expected=snapshot(self.src,self.dst)['sha256']
  other=self.root/'other.sqlite3'
  Store(other).save_application(dict(company='Fictional replacement',title='Intern'))
  target=self.root/'restored.sqlite3'
  def restore_after_external_replacement(verified_copy,destination):
   other.replace(self.dst)
   return snapshot(verified_copy,destination)
  with patch('data_snapshot.snapshot',side_effect=restore_after_external_replacement):
   restore_verified(self.dst,target,expected)
  self.assertEqual(Store(target).applications()[0]['company'],'Fictional verified')
  self.assertEqual(Store(self.dst).applications()[0]['company'],'Fictional replacement')

if __name__=="__main__":unittest.main()
