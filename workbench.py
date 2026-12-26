"""Local SQLite storage and workflow logic for 求职工作台."""
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
import json
import re
import secrets
import sqlite3
import unicodedata
from urllib.parse import urlsplit
from pathlib import Path

HK = timezone(timedelta(hours=8), 'HKT')
STATUS = ('saved', 'submitted', 'waiting', 'assessment', 'interview', 'offer', 'closed')
TYPES = ('intern', 'graduate', 'other')
PROFILE = ('full_name','preferred_name','email','phone','city','school','degree','major',
           'graduation','available_from','linkedin','github','portfolio','project_summary','resume_zh','resume_en','answers')
RESUME_SCHEMA = json.loads((Path(__file__).resolve().parent / 'web' / 'resume-fields.json').read_text(encoding='utf-8'))
RESUME_EXTRA_TEXT = [field for _, fields in RESUME_SCHEMA['sections'] for field in fields]
RESUME_TEXT = [[key] for key in ('political_status', 'student_origin', 'candidate_status', 'target_position',
                                'target_industry', 'target_city', 'transfer_preference')]
RESUME_TEXT += [['skills', '', 'textarea'], ['self_evaluation', '', 'textarea'], *RESUME_EXTRA_TEXT]
RESUME_RECORDS = {key: primary + extra for key, _, _, primary, extra in RESUME_SCHEMA['records']}
NEW_RESUME_GROUPS = ('family_relations', 'patents', 'publications')
APP_FIELDS = ('company','title','requisition','location','career_type','status','deadline',
              'interview_at','interview_reply_by','next_action','source_url','resume_label','submitted_at','follow_up_on','last_notice_at','last_notice_fingerprint')

def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')

def normalized(v):
    return ' '.join(unicodedata.normalize('NFKC',str(v or '')).casefold().split())

def _matches_legacy_job(job, app):
    from discovery import _canonical_manual_url
    if (not job['url'] or not app['source_url'] or
        normalized(app['company'])!=normalized(job['company']) or
        normalized(app['requisition'])!=normalized(job['requisition']) or
        _canonical_manual_url(app['source_url'])!=_canonical_manual_url(job['url'])):
        return False
    if job['requisition']:
        return True
    return normalized(app['title'])==normalized(job['title']) and normalized(app['location'])==normalized(job['location'])

def date_value(v):
    s = str(v or '').strip()
    if not s:
        return ''
    if len(s)==10:
        return datetime.strptime(s,'%Y-%m-%d').date().isoformat()
    d = datetime.fromisoformat(s.replace('Z','+00:00'))
    return (d if d.tzinfo else d.replace(tzinfo=HK)).isoformat(timespec='minutes')

def safe_url(v):
    s = str(v or '').strip()
    if not s:
        return ''
    u = urlsplit(s)
    if u.scheme not in ('http','https') or not u.hostname or u.username or u.password or any(ord(c)<=32 for c in s) or '\\' in s:
        raise ValueError('链接必须是有效的 HTTP(S) 地址')
    return s[:2200]

def short(v,n=255):
    return str(v or '').strip()[:n]

def clean_resume_details(details):
    if not isinstance(details, dict):
        raise ValueError('简历资料须为对象')

    def clean_fields(record, fields):
        return {key: short(record[key], 2800 if spec[-1:] == ['textarea'] else 400)
                for key, *spec in fields if isinstance(record.get(key), str) and record[key].strip()}

    result = clean_fields(details, RESUME_TEXT)
    for key, fields in RESUME_RECORDS.items():
        records = details.get(key, [])
        if not isinstance(records, list) or len(records) > 20 or not all(isinstance(row, dict) for row in records):
            raise ValueError('每类简历经历最多保存 20 条有效记录')
        result[key] = [row for record in records if (row := clean_fields(record, fields))]
    return result

def has_expanded_resume(details):
    if any(key in details for key, *_ in RESUME_EXTRA_TEXT) or any(details.get(key) for key in NEW_RESUME_GROUPS):
        return True
    return any(key in row for group, _, _, _, extra in RESUME_SCHEMA['records']
               for row in details.get(group, []) for key, *_ in extra)

def at(v):
    if not v:
        return None
    try:
        v = str(v)
        if len(v)==10:
            # A date-only deadline covers the entire Hong Kong calendar day.
            return datetime.fromisoformat(v).replace(tzinfo=HK,hour=23,minute=59,second=59,microsecond=999999)
        d = datetime.fromisoformat(v.replace('Z','+00:00'))
        return d if d.tzinfo else d.replace(tzinfo=HK)
    except ValueError:
        return None

SCHEMA = """
CREATE TABLE IF NOT EXISTS applications (
 id INTEGER PRIMARY KEY, company TEXT NOT NULL, title TEXT NOT NULL, requisition TEXT NOT NULL,
 identity TEXT UNIQUE NOT NULL, location TEXT NOT NULL, career_type TEXT NOT NULL, status TEXT NOT NULL,
 deadline TEXT NOT NULL, interview_at TEXT NOT NULL, interview_reply_by TEXT NOT NULL DEFAULT '', next_action TEXT NOT NULL, source_url TEXT NOT NULL, resume_label TEXT NOT NULL DEFAULT '', submitted_at TEXT NOT NULL DEFAULT '', follow_up_on TEXT NOT NULL DEFAULT '',
 last_notice_at TEXT NOT NULL, last_notice_fingerprint TEXT NOT NULL, date_precision TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS history (
 id INTEGER PRIMARY KEY, application_id INTEGER NOT NULL REFERENCES applications(id),
 fingerprint TEXT NOT NULL, created_at TEXT NOT NULL, received_at TEXT NOT NULL, status TEXT NOT NULL,
 source_url TEXT NOT NULL, notes TEXT NOT NULL, applied INTEGER NOT NULL, sent_precision TEXT NOT NULL DEFAULT 'legacy', UNIQUE(application_id,fingerprint));
CREATE TABLE IF NOT EXISTS companies (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL, name_key TEXT UNIQUE NOT NULL, website TEXT NOT NULL, career_url TEXT NOT NULL, notes TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sources (
 id INTEGER PRIMARY KEY, provider TEXT NOT NULL, board TEXT NOT NULL, company TEXT NOT NULL,
 last_checked TEXT NOT NULL DEFAULT '', last_error TEXT NOT NULL DEFAULT '', initialized INTEGER NOT NULL DEFAULT 0,
 enabled INTEGER NOT NULL DEFAULT 1, UNIQUE(provider,board));
CREATE TABLE IF NOT EXISTS jobs (
 id INTEGER PRIMARY KEY, board_id INTEGER REFERENCES sources(id) ON DELETE CASCADE, source_id TEXT NOT NULL,
 company TEXT NOT NULL, title TEXT NOT NULL, requisition TEXT NOT NULL, location TEXT NOT NULL, career_type TEXT NOT NULL,
 url TEXT NOT NULL, deadline TEXT NOT NULL, eligibility TEXT NOT NULL DEFAULT '', start TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '', region TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1, UNIQUE(board_id,source_id));
CREATE TABLE IF NOT EXISTS notifications (
 id INTEGER PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL, url TEXT NOT NULL, created_at TEXT NOT NULL, read INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

class ProfileConflict(ValueError):
    pass


class Store:
    def __init__(self, filename):
        self.file = str(Path(filename).resolve())
        Path(self.file).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript(SCHEMA)
            db.execute('BEGIN IMMEDIATE')
            if not any(row[1]=='resume_label' for row in db.execute('PRAGMA table_info(applications)')):
                db.execute("ALTER TABLE applications ADD COLUMN resume_label TEXT NOT NULL DEFAULT ''")
            if not any(row[1]=='submitted_at' for row in db.execute('PRAGMA table_info(applications)')):
                db.execute("ALTER TABLE applications ADD COLUMN submitted_at TEXT NOT NULL DEFAULT ''")
            if not any(row[1]=='follow_up_on' for row in db.execute('PRAGMA table_info(applications)')):
                db.execute("ALTER TABLE applications ADD COLUMN follow_up_on TEXT NOT NULL DEFAULT ''")
            if not any(row[1]=='interview_reply_by' for row in db.execute('PRAGMA table_info(applications)')):
                db.execute("ALTER TABLE applications ADD COLUMN interview_reply_by TEXT NOT NULL DEFAULT ''")
                self._recover_interview_replies(db)
            if not any(row[1]=='sent_precision' for row in db.execute('PRAGMA table_info(history)')):
                db.execute("ALTER TABLE history ADD COLUMN sent_precision TEXT NOT NULL DEFAULT 'legacy'")
            db.execute("INSERT OR IGNORE INTO settings(key,value) VALUES ('calendar_id',?)",(secrets.token_hex(16),))
            self._migrate_job_links(db)
            # Backfill durable instance tokens on existing databases without
            # changing their schema or adding triggers (the snapshot tool rejects
            # triggers). All supported source inserts allocate a fresh token.
            db.execute("""INSERT OR IGNORE INTO settings(key,value)
                SELECT 'source_instance:' || id,lower(hex(randomblob(16))) FROM sources""")

    @staticmethod
    def _recover_interview_replies(db):
        from tracker import _date_candidates, _mail_scope, _utc
        rows=db.execute("""SELECT a.id,a.deadline,a.date_precision,h.notes,h.received_at
            FROM applications a JOIN history h ON h.application_id=a.id AND h.fingerprint=a.last_notice_fingerprint
            WHERE a.status='interview' AND a.deadline!='' AND h.status='interview' AND h.applied=1""").fetchall()
        for row in rows:
            summary,*evidence=row['notes'].split('；证据 ')
            if '截止 '+row['deadline'] not in summary.split('；'):
                continue
            # Old history contains bounded quotations. Restore only a reply date
            # corroborated by the recorded deadline and the original wording.
            replies={}
            for item in evidence:
                label,_,quote=item.partition('：')
                if not label.endswith((' / text',' / status')):
                    continue
                dates,precision,_=_date_candidates(_mail_scope(quote),'interview',_utc(row['received_at']))
                if dates['interview_reply_by']:
                    replies[dates['interview_reply_by']]=precision['interview_reply_by']
            if set(replies)=={row['deadline']}:
                precision=json.loads(row['date_precision'])
                precision['interview_reply_by']=replies[row['deadline']]
                db.execute('UPDATE applications SET interview_reply_by=?,date_precision=? WHERE id=?',
                           (row['deadline'],json.dumps(precision,ensure_ascii=False),row['id']))

    @staticmethod
    def _migrate_job_links(db):
        # Row numbers in old links may already refer to a different board's job.
        links=db.execute("SELECT key,value FROM settings WHERE key GLOB 'job_application:[0-9]*'").fetchall()
        for key, app_id in links:
            job=db.execute('SELECT * FROM jobs WHERE id=?',(key.split(':')[1],)).fetchone()
            app=db.execute('SELECT * FROM applications WHERE id=?',(app_id,)).fetchone()
            new_key='legacy:'+key
            if job and app and _matches_legacy_job(job,app):
                new_key='job_application:'+job['source_id']
            db.execute('UPDATE settings SET key=? WHERE key=?',(new_key,key))

    @contextmanager
    def connect(self, write=False):
        con = sqlite3.connect(self.file, timeout=12)
        con.row_factory = sqlite3.Row
        try:
            con.execute('PRAGMA foreign_keys=ON')
            if write:
                con.execute('BEGIN IMMEDIATE')
            yield con
            con.commit()
        except BaseException:
            con.rollback()
            raise
        finally:
            con.close()

    @staticmethod
    def rows(db, sql, args=()):
        return [Store.unpack(r) for r in db.execute(sql,args)]

    @staticmethod
    def unpack(row):
        r=dict(row)
        if 'region' in r and 'description' in r:
            from location_review import assess_location
            r['location_review']=assess_location(r)
        if 'date_precision' in r:
            r['date_precision']=json.loads(r['date_precision'])
        return r

    @staticmethod
    def record(db, table, id):
        if table not in ('applications','companies','sources','jobs'):
            raise ValueError('无效的数据类型')
        res=db.execute(f'SELECT * FROM {table} WHERE id=?',(int(id),)).fetchone()
        if not res:
            raise ValueError('找不到该记录')
        return Store.unpack(res)

    def applications(self):
        with self.connect() as db:
            return self.rows(db,'SELECT * FROM applications ORDER BY updated_at DESC,id DESC')

    @staticmethod
    def _save_application(db, data):
        id=data.get('id')
        old=Store.record(db,'applications',id) if id else {}
        vals={f:short(data.get(f,old.get(f,'')),2200 if f=='source_url' else (1500 if f=='next_action' else 255)) for f in APP_FIELDS}
        if not vals['company'] or not vals['title']:
            raise ValueError('公司和岗位名称必填')
        vals['status']=vals['status'] or 'saved'
        vals['career_type']=vals['career_type'] or 'other'
        if vals['status'] not in STATUS or vals['career_type'] not in TYPES:
            raise ValueError('无效的投递状态或岗位类型')
        for f in ('deadline','interview_at','interview_reply_by','submitted_at','last_notice_at'):
            vals[f]=((at(vals[f]).isoformat(timespec='seconds') if at(vals[f]) else '') if f=='last_notice_at' else date_value(vals[f]))
        if vals['follow_up_on']:
            vals['follow_up_on']=datetime.strptime(vals['follow_up_on'],'%Y-%m-%d').date().isoformat()
        precision=data.get('date_precision',old.get('date_precision',{}))
        if data.get('_manual'):
            precision=dict(precision)
            if 'submitted_at' in data:
                if vals['submitted_at']:
                    precision['submitted_at']='date' if len(vals['submitted_at'])==10 else 'exact'
                else:
                    precision.pop('submitted_at',None)
            for f in ('deadline','interview_at','interview_reply_by'):
                if f in data and vals[f]!=old.get(f,''):
                    if vals[f]:
                        precision[f]='date' if len(vals[f])==10 else 'exact'
                    else:
                        precision.pop(f,None)
        if old.get('status')=='interview' and vals['status']!='interview':
            vals['interview_reply_by']=''
            precision=dict(precision)
            precision.pop('interview_reply_by',None)
        vals['date_precision']=json.dumps(precision,ensure_ascii=False)
        vals['source_url']=safe_url(vals['source_url'])
        discriminator=('req:'+normalized(vals['requisition'])) if vals['requisition'] else ('title:'+normalized(vals['title'])+'|'+normalized(vals['location']))
        vals['identity']=(old['identity'] if old.get('identity','').startswith('job:') else
                          data.get('_job_identity') or normalized(vals['company'])+'|'+discriminator)
        vals['updated_at']=now()
        fields=list(vals)
        if not id:
            conflict=db.execute('SELECT id FROM applications WHERE identity=?',(vals['identity'],)).fetchone()
            if conflict:
                raise ValueError('此岗位已经在台账里，请更新原记录')
            vals['created_at']=now()
            fields=list(vals)
            id=db.execute(f"INSERT INTO applications ({','.join(fields)}) VALUES ({','.join('?' for _ in fields)})",tuple(vals.values())).lastrowid
        else:
            db.execute(f"UPDATE applications SET {','.join(f+'=?' for f in fields)} WHERE id=?",(*vals.values(),int(id)))
        return Store.record(db,'applications',id)

    def save_application(self,data):
        # Notice ordering metadata is reserved for the importer.
        clean={k:v for k,v in data.items() if k in (*APP_FIELDS[:-2],'id')}
        with self.connect(True) as db:
            if 'expected_fields' in data:
                expected=data['expected_fields']
                if not clean.get('id') or not isinstance(expected,dict) or any(
                        k not in APP_FIELDS[:-2] or not isinstance(v,str) for k,v in expected.items()):
                    raise ValueError('无效的投递编辑基线，请重新打开该记录。')
                current=self.record(db,'applications',clean['id'])
                changed=clean.keys()-{'id'}
                required=changed
                if 'status' in changed:required|={'interview_reply_by'}
                if 'interview_reply_by' in changed:required|={'status'}
                if not current or not required.issubset(expected) or any(current[k]!=v for k,v in expected.items()):
                    raise ValueError('这条投递的相关字段已在别处更新，未覆盖新内容。草稿仍在当前页，请另开一页对照最新记录后再编辑。')
                if not changed:
                    return current
            return self._save_application(db,{**clean,'_manual':True})

    def save_company(self,data):
        vals=[short(data.get('name')),safe_url(data.get('website')),safe_url(data.get('career_url')),short(data.get('notes'),1500)]
        if not vals[0]:
            raise ValueError('公司名称必填')
        with self.connect(True) as db:
            if data.get('id'):
                id=self.record(db,'companies',data['id'])['id']
                db.execute('UPDATE companies SET name=?,website=?,career_url=?,notes=?,name_key=? WHERE id=?',(*vals,normalized(vals[0]),id))
            else:
                db.execute('INSERT INTO companies(name,website,career_url,notes,name_key) VALUES (?,?,?,?,?) ON CONFLICT(name_key) DO UPDATE SET name=excluded.name,website=excluded.website,career_url=excluded.career_url,notes=excluded.notes',(*vals,normalized(vals[0])))
                id=db.execute('SELECT id FROM companies WHERE name_key=?',(normalized(vals[0]),)).fetchone()[0]
            return self.record(db,'companies',id)

    def save_source(self,data):
        from discovery import validate_source
        vals=validate_source(data)
        with self.connect(True) as db:
            if data.get('id'):
                self._require_source_instance(db,data['id'],data.get('expected_instance'))
                old=self.record(db,'sources',data['id'])
                id=old['id']
                if (old['provider'],old['board']) != (vals['provider'],vals['board']):
                    raise ValueError('更换招聘源地址时请先添加新源，再删除旧源')
                db.execute('UPDATE sources SET company=? WHERE id=?',(vals['company'],id))
                # Source display labels also apply to its catalogue jobs. Existing
                # application records/history stay independent and unchanged.
                db.execute('UPDATE jobs SET company=? WHERE board_id=?',(vals['company'],id))
            else:
                id=db.execute('INSERT INTO sources(provider,board,company) VALUES (?,?,?)',
                    (vals['provider'],vals['board'],vals['company'])).lastrowid
                # Older versions could leave these keys after deleting a source.
                self._initialize_source_instance(db,id)
            return self.record(db,'sources',id)

    @classmethod
    def _initialize_source_instance(cls,db,id):
        cls._clear_source_poll_state(db,id)
        db.execute('INSERT INTO settings(key,value) VALUES (?,?)',
                   (f'source_instance:{id}',secrets.token_hex(16)))

    @staticmethod
    def _clear_source_poll_state(db,id):
        db.execute('DELETE FROM settings WHERE key IN (?,?,?,?)',
                   (f'demo_phase_{id}',f'source_check:{id}',f'source_review:{id}',f'source_instance:{id}'))

    @classmethod
    def _require_source_instance(cls,db,id,expected):
        if expected is not None and not db.execute(cls._SOURCE_SNAPSHOT+' WHERE s.id=? AND i.value=?',
                (int(id),expected)).fetchone():
            raise ValueError('招聘来源已删除或重建，未写入。请刷新后编辑当前来源。')

    def set_source_enabled(self,id,enabled,expected_instance):
        if type(enabled) is not bool or not isinstance(expected_instance,str) or not expected_instance:
            raise ValueError('请刷新后选择暂停或恢复当前来源')
        with self.connect(True) as db:
            self._require_source_instance(db,id,expected_instance)
            src=self.record(db,'sources',id)
            if bool(src['enabled'])!=enabled:
                db.execute('UPDATE sources SET enabled=? WHERE id=?',(int(enabled),src['id']))
                # A response started before pausing must not commit after a resume.
                if not enabled:
                    db.execute('DELETE FROM settings WHERE key=?',(f"source_check:{src['id']}",))
            return self.record(db,'sources',id)

    def delete_source(self,id,expected_instance=None):
        with self.connect(True) as db:
            self._require_source_instance(db,id,expected_instance)
            self.record(db,'sources',id)
            db.execute('DELETE FROM sources WHERE id=?',(int(id),))
            # SQLite can reuse the deleted source's numeric ID. Invalidate any
            # outstanding poll and its review snapshot in the same transaction.
            self._clear_source_poll_state(db,id)

    @staticmethod
    def put_job(db, item, board_id=None):
        fields=('source_id','company','title','requisition','location','career_type','url','deadline','eligibility','start','description','region','active')
        vals=[short(item.get(f),2200 if f=='url' else 5000 if f=='description' else 1000 if f in ('eligibility','start') else 255) for f in fields[:-1]]
        vals[6]=safe_url(vals[6]); vals[7]=date_value(vals[7])
        vals.append(int(bool(item.get('active',True))))
        if board_id is None:
            exists=db.execute('SELECT id FROM jobs WHERE board_id IS NULL AND source_id=?',(vals[0],)).fetchone()
        else:
            exists=db.execute('SELECT id FROM jobs WHERE board_id=? AND source_id=?',(int(board_id),vals[0])).fetchone()
        if exists:
            id=exists[0]
            db.execute('UPDATE jobs SET '+','.join(f+'=?' for f in fields)+' WHERE id=?',(*vals,id))
        else:
            id=db.execute('INSERT INTO jobs(board_id,'+','.join(fields)+') VALUES ('+','.join('?' for _ in range(len(fields)+1))+')',(board_id,*vals)).lastrowid
        return Store.record(db,'jobs',id)

    def save_job(self,data):
        from discovery import manual_job
        job=manual_job({**data,'deadline':date_value(data.get('deadline'))})
        with self.connect(True) as db:
            # Reuse a v1.0 row whose ID still includes an old marketing URL.
            # Do not delete or guess between historical duplicates.
            exists=db.execute('SELECT 1 FROM jobs WHERE board_id IS NULL AND source_id=?',(job['source_id'],)).fetchone()
            if not exists:
                matches=[]
                for row in self.rows(db,'SELECT * FROM jobs WHERE board_id IS NULL'):
                    if normalized(row['company'])!=normalized(job['company']):
                        continue
                    if manual_job(row)['source_id']==job['source_id']:
                        matches.append(row)
                if len(matches)==1:
                    old=matches[0]
                    db.execute('UPDATE jobs SET source_id=? WHERE id=?',(job['source_id'],old['id']))
                    db.execute('UPDATE settings SET key=? WHERE key=?',('job_application:'+job['source_id'],'job_application:'+old['source_id']))
                elif len(matches)>1:
                    raise ValueError('找到多条旧版收藏，请在列表检查原记录；未创建重复岗位')
            return self.put_job(db,job)

    def save_job_as_application(self,id):
        with self.connect(True) as db:
            job=self.record(db,'jobs',id)
            key='job_application:'+job['source_id']
            linked=db.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone()
            if linked:
                return self.record(db,'applications',linked[0])
            # Only reuse an unambiguously identical legacy page + company + ID.
            # Similar titles or a requisition alone are never a linkage.
            matches=[]
            if job['url']:
                for row in self.rows(db,'SELECT * FROM applications'):
                    if (not row['identity'].startswith('job:') and _matches_legacy_job(job,row) and
                        not db.execute("SELECT 1 FROM settings WHERE key LIKE 'job_application:%' AND value=?",(str(row['id']),)).fetchone()):
                        matches.append(row)
            if len(matches)>1:
                raise ValueError('同一页面对应多条旧投递记录，请先复核；未关联或覆盖')
            if matches:
                app=matches[0]
            else:
                d={k:job[k] for k in ('company','title','requisition','location','career_type','deadline')}
                d.update(source_url=job['url'],status='saved',_job_identity='job:'+job['source_id'])
                app=self._save_application(db,d)
            db.execute('INSERT INTO settings(key,value) VALUES (?,?)',(key,str(app['id'])))
            return app

    _SOURCE_SNAPSHOT = """SELECT s.*,i.value AS source_instance
        FROM sources s JOIN settings i ON i.key='source_instance:' || s.id"""

    @classmethod
    def _current_source_instance(cls,db,src):
        row=db.execute(cls._SOURCE_SNAPSHOT+' WHERE s.id=? AND i.value=?',
                       (src['id'],src['source_instance'])).fetchone()
        if not row or (row['provider'],row['board'])!=(src['provider'],src['board']):
            return None
        return row

    @classmethod
    def _pending_source(cls,db,src,token):
        row=cls._current_source_instance(db,src)
        stored=db.execute('SELECT value FROM settings WHERE key=?',('source_check:'+str(src['id']),)).fetchone()
        return row if row and stored and stored[0]==token else None

    @staticmethod
    def _notify_earlier_saved_deadline(db, previous, item):
        old, new = previous['deadline'], item['deadline']
        if not previous['active'] or not item['active'] or old == new or (len(old)==10)!=(len(new)==10):
            return
        old_at, new_at = at(old), at(new)
        if not old_at or not new_at or new_at >= old_at:
            return
        saved = db.execute("""SELECT a.deadline FROM settings s JOIN applications a ON a.id=s.value
                              WHERE s.key=? AND a.status='saved'""",
                           ('job_application:'+item['source_id'],)).fetchone()
        if not saved or (len(saved['deadline'])==10)!=(len(new)==10):
            return
        saved_at = at(saved['deadline'])
        if not saved_at or new_at >= saved_at:
            return

        def display(value, parsed):
            if len(value)==10:
                return value
            try:
                local = parsed.astimezone(HK).replace(tzinfo=None)
            except OverflowError:
                return value
            precision = 'auto' if local.second or local.microsecond else 'minutes'
            return local.isoformat(sep=' ', timespec=precision)+' HKT'

        title = f'岗位截止提前 · {item["company"]}'
        role = item['title'] + (f' · {item["requisition"]}' if item.get('requisition') else '')
        body = f'{role} · {display(old, old_at)} → {display(new, new_at)}。请核对台账，未改动原记录。'
        db.execute('INSERT INTO notifications(title,body,url,created_at) VALUES (?,?,?,?)',
                   (title,body,safe_url(item.get('url')),now()))

    def check_sources(self, id=None, *, include_demo=True, expected_instance=None):
        from discovery import fetch_jobs, detect_changes, DiscoveryError
        with self.connect() as db:
            if id is not None:
                where, params=' WHERE s.id=?', (int(id),)
                if expected_instance is not None:
                    where+=' AND i.value=?'
                    params+=(expected_instance,)
                sources=self.rows(db,self._SOURCE_SNAPSHOT+where,params)
                if not sources:
                    if expected_instance is not None:
                        raise ValueError('招聘来源已删除或重建，未检查。请刷新后再检查当前来源。')
                    raise ValueError('找不到该招聘来源')
            else:
                where=' WHERE s.enabled=1'+("" if include_demo else " AND s.provider!='demo'")
                sources=self.rows(db,self._SOURCE_SNAPSHOT+where+' ORDER BY s.id')
        results=[]
        replaced='招聘源已删除或重建，旧请求已跳过'
        discarded='较旧请求结果已丢弃，未覆盖较新的来源状态'
        for src in sources:
            request_token=secrets.token_hex(16)
            with self.connect(True) as db:
                current=self._current_source_instance(db,src)
                if not current:
                    results.append({'id':src['id'],'skipped':True,'reason':replaced})
                    continue
                if not current['enabled']:
                    results.append({'id':src['id'],'skipped':True,'paused':True,'reason':'来源已暂停，未检查'})
                    continue
                # A rename does not change the source lifetime or its baseline.
                src=dict(current)
                db.execute('INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                    ('source_check:'+str(src['id']),request_token))
            try:
                if src['provider']=='demo':
                    from discovery import demo_jobs
                    with self.connect() as db:
                        flag=db.execute('SELECT value FROM settings WHERE key=?',(f"demo_phase_{src['id']}",)).fetchone()
                    phase=int(flag[0]) if flag else 0
                    jobs=demo_jobs(src, phase=min(phase,2))
                else:
                    jobs=fetch_jobs(src)
            except (DiscoveryError,OSError,ValueError) as e:
                error=short(e,400) or '招聘源检查失败，未返回具体原因'
                with self.connect(True) as db:
                    if not self._pending_source(db,src,request_token):
                        results.append({'id':src['id'],'skipped':True,'reason':discarded})
                        continue
                    db.execute('UPDATE sources SET last_checked=?,last_error=? WHERE id=?',(now(),error,src['id']))
                results.append({'id':src['id'],'error':error})
                continue
            with self.connect(True) as db:
                stale=self._pending_source(db,src,request_token)
                if not stale:
                    results.append({'id':src['id'],'skipped':True,'reason':discarded})
                    continue
                # A valid response must use the *current* label, even if the
                # source was renamed while its network request was in flight.
                jobs=[{**item,'company':stale['company']} for item in jobs]
                old=self.rows(db,'SELECT * FROM jobs WHERE board_id=?',(src['id'],))
                changes=detect_changes(old,jobs,initialized=bool(stale['initialized']))
                missing=[]
                warning=''
                info=None
                deadline_gaps={}
                if src['provider']!='demo':
                    missing=[j['id'] for j in changes['closed']]
                    # Absence (including empty/old snapshots) is not closure evidence.
                    absent={j['source_id'] for j in changes['closed']}
                    changes['jobs']=[j for j in changes['jobs'] if j['source_id'] not in absent]
                    changes['closed']=[]
                    if missing or not jobs:
                        warning='本次暂不可核实：接口未返回部分岗位或返回空列表；保留最后状态，未判定关闭或未开招。'
                    info_row=db.execute('SELECT value FROM settings WHERE key=?',('source_review:'+str(src['id']),)).fetchone()
                    info=json.loads(info_row[0]) if info_row else {}
                    seen=info.get('seen_at',{})
                    for j in jobs:seen[j['source_id']]=now()
                    info.update(token=request_token,missing=missing,seen_at=seen,observed_at=now(),
                                returned=[j['source_id'] for j in jobs])
                    deadline_gaps=info.setdefault('deadline_gaps',{})
                previous_by_id={item['source_id']:item for item in old} if not changes['baseline'] else {}
                for item in changes['jobs']:
                    key=item['source_id']
                    previous=previous_by_id.get(key)
                    if info is not None:
                        # Keep omitted dates out of the displayed snapshot, but
                        # don't lose the comparison point for an open role.
                        if not previous or not previous['active']:
                            deadline_gaps.pop(key,None)
                        elif item['deadline']:
                            last=deadline_gaps.pop(key,'')
                            if last and not previous['deadline']:
                                previous={**previous,'deadline':last}
                        elif previous['deadline']:
                            deadline_gaps[key]=previous['deadline']
                    if previous:
                        self._notify_earlier_saved_deadline(db,previous,item)
                    self.put_job(db,item,src['id'])
                if info is not None:
                    db.execute('INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                        ('source_review:'+str(src['id']),json.dumps(info,ensure_ascii=False)))
                for kind,label in (('new','新岗位'),('reopened','岗位重新开放')):
                    for item in changes[kind]:
                        db.execute('INSERT INTO notifications(title,body,url,created_at) VALUES (?,?,?,?)',
                             (f'{label} · {item["company"]}', f'{item["title"]} · {item.get("location") or "地点未标注"}',
                              safe_url(item.get('url')),now()))
                db.execute('UPDATE sources SET initialized=?,last_checked=?,last_error=? WHERE id=?',(int(bool(stale['initialized'] or jobs or src['provider']=='demo')),now(),warning,src['id']))
                if src['provider']=='demo':
                    db.execute('INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(f"demo_phase_{src['id']}",str(min(phase+1,2))))
            results.append({'id':src['id'],'jobs':len(jobs),'new':len(changes['new']),'reopened':len(changes['reopened']),
                            'closed':len(changes['closed']),'unverified':len(missing) or int(bool(warning)),'baseline':changes['baseline'] and bool(jobs)})
        return results

    def confirm_job_closed(self,data):
        if data.get('reviewed') is not True:
            raise ValueError('请先核对原职位页的明确关闭证据')
        with self.connect(True) as db:
            job=self.record(db,'jobs',data['id'])
            board=job['board_id']
            current=db.execute('SELECT value FROM settings WHERE key=?',('source_check:'+str(board),)).fetchone()
            pending=db.execute('SELECT value FROM settings WHERE key=?',('source_review:'+str(board),)).fetchone()
            info=json.loads(pending[0]) if pending else {}
            if not current or current[0]!=data.get('token') or info.get('token')!=data.get('token') or job['id'] not in info.get('missing',[]):
                raise ValueError('来源已变化或复核已过期，请重新检查，未关闭岗位')
            evidence=safe_url(data.get('evidence_url'))
            reason=short(data.get('reason'),500)
            if not evidence or evidence!=job['url'] or not reason:
                raise ValueError('需原职位页链接及明确关闭原因，不能以接口缺席代替证据')
            db.execute('UPDATE jobs SET active=0 WHERE id=?',(job['id'],))
            info['missing'].remove(job['id'])
            info.get('deadline_gaps',{}).pop(job['source_id'],None)
            info.setdefault('closed_at',{})[job['source_id']]=now()
            proof={'job_id':job['id'],'source_id':job['source_id'],'url':evidence,'reason':reason,'confirmed_at':now()}
            info.setdefault('closure_evidence',{})[str(job['id'])]=proof
            db.execute('UPDATE settings SET value=? WHERE key=?',(json.dumps(info,ensure_ascii=False),'source_review:'+str(board)))
            db.execute('INSERT INTO settings(key,value) VALUES (?,?)',('source_evidence:'+secrets.token_hex(16),json.dumps(proof,ensure_ascii=False)))
            return {'job':self.record(db,'jobs',job['id']),'evidence':proof}

    @staticmethod
    def profile_snapshot(db):
        values=dict(db.execute("SELECT key,value FROM settings WHERE key IN ('profile','profile_revision')"))
        return {'profile':json.loads(values.get('profile','{}')),
                'profile_revision':int(values.get('profile_revision',0))}

    def set_profile(self,data):
        profile={k:short(data.get(k),5000 if k=='project_summary' else 500) for k in PROFILE if k!='answers'}
        answers=data.get('answers') or {}
        if not isinstance(answers,dict):
            raise ValueError('常见问题答案必须是对象')
        profile['answers']={short(k,180):short(v,3500) for k,v in list(answers.items())[:40] if short(k,180)}
        with self.connect(True) as db:
            snapshot=self.profile_snapshot(db)
            revision=snapshot['profile_revision']
            if type(data.get('profile_revision')) is not int or data['profile_revision']!=revision:
                raise ProfileConflict('当前页未读取最新资料。请保留本页草稿，另开资料页核对后保存。')
            previous=snapshot['profile']
            if 'resume_details' in data:
                if data.get('resume_fields_version') != 1 and has_expanded_resume(previous.get('resume_details', {})):
                    raise ValueError('资料页已更新，请刷新页面后再保存。')
                profile['resume_details'] = clean_resume_details(data['resume_details'])
            elif 'resume_details' in previous:
                profile['resume_details'] = previous['resume_details']
            db.execute("INSERT INTO settings(key,value) VALUES ('profile',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(json.dumps(profile,ensure_ascii=False),))
            db.execute("INSERT INTO settings(key,value) VALUES ('profile_revision',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(str(revision+1),))
        return {'profile':profile,'profile_revision':revision+1}

    def mark_read(self,id=None,*,through_id=None):
        if (id is None)==(through_id is None):
            raise ValueError('请刷新工作台，再选择要标为已读的提醒。')
        target=id if through_id is None else through_id
        if type(target) is not int or not 0<target<=2**53-1:
            raise ValueError('提醒编号无效，请刷新后再试。')
        with self.connect(True) as db:
            if through_id is not None:
                # The rendered dashboard snapshot must not consume later checks.
                db.execute('UPDATE notifications SET read=1 WHERE read=0 AND id<=?',(target,))
            else:
                db.execute('UPDATE notifications SET read=1 WHERE id=?',(target,))

    @staticmethod
    def _calendar_application(db, app):
        import assessment_tasks
        if app['status']=='assessment':
            tasks=list(assessment_tasks.load(db,app).values())
            if tasks:
                app['assessment_tasks']=tasks
        return app

    def calendar_rows(self):
        with self.connect() as db:
            return [self._calendar_application(db,app) for app in self.rows(db,'SELECT * FROM applications ORDER BY id')], db.execute("SELECT value FROM settings WHERE key='calendar_id'").fetchone()[0]

    def calendar_row(self,id):
        with self.connect() as db:
            return self._calendar_application(db,self.record(db,'applications',id)), db.execute("SELECT value FROM settings WHERE key='calendar_id'").fetchone()[0]

    def history(self,id):
        with self.connect() as db:
            return self.rows(db,'SELECT * FROM history WHERE application_id=? ORDER BY created_at DESC,id DESC',(int(id),))

    def recent_history(self):
        # A bounded index of confirmed notice imports, not a complete status
        # audit. Do not return raw notice notes, links or fingerprints.
        with self.connect() as db:
            rows=self.rows(db, """SELECT h.id,h.application_id,h.created_at,h.received_at,
                h.status,h.applied,h.sent_precision,a.company,a.title,a.requisition
                FROM history h JOIN applications a ON a.id=h.application_id
                ORDER BY h.created_at DESC,h.id DESC LIMIT 51""")
            return {'events':rows[:50],'has_more':len(rows)>50}

    def import_notice(self, notice, id=None, create=False, overrides=None):
        from tracker import apply_notice, match_application, application_chronology, retained_interview_reply_deadline, _utc, _UNSENT_MAIL_WARNING
        if notice.get('unsent'):
            raise ValueError(_UNSENT_MAIL_WARNING)
        import assessment_tasks as tasks_api
        overrides=overrides or {}
        if notice.get('delivery_report') and (
                id is None or create or set(overrides) - {'review_confirmed'}):
            raise ValueError('投递状态报告只能明确关联已有岗位并留存历史，不可新建或变更投递。')
        clear_reply=overrides.get('clear_interview_reply') is True
        explicit_target=id is not None and not create
        if notice.get('requires_review') and overrides.get('review_confirmed') is not True:
            raise ValueError('邮件证据不明确或冲突，请先勾选已复核并选择对应岗位；不会默认覆盖。')
        with self.connect(True) as db:
            if '_preview_apps' in notice:
                current={str(a['id']):a for a in self.rows(db,'SELECT * FROM applications')}
                if current!=notice['_preview_apps']:
                    raise ValueError('预览后投递记录已变化，请重新预览并确认；未写入。')
            if id is None and not create:
                match=match_application(notice,self.rows(db,'SELECT * FROM applications'))
                id=match.get('match_id')
            old=self.record(db,'applications',id) if id is not None else None
            if old is None and not create:
                raise ValueError('请先选定要更新的投递记录，或明确选择新建')
            if notice.get('is_eml') and old:
                suggested=match_application(notice,self.rows(db,'SELECT * FROM applications'))
                if (suggested.get('ambiguous') or suggested.get('match_id') not in (None,old['id'])) and overrides.get('review_confirmed') is not True:
                    raise ValueError('所选岗位与邮件建议关联不一致，请明确复核后再写入。')
            if notice.get('is_eml') and old and application_chronology(notice,old)!='ok' and overrides.get('review_confirmed') is not True:
                raise ValueError('邮件发送时间与实际投递时间冲突或不明确，请重新预览并明确复核。')
            assessment_key='assessment:'+str(old['id']) if old else ''
            prior_assessment=db.execute('SELECT value FROM settings WHERE key=?',(assessment_key,)).fetchone() if old else None
            tasks=tasks_api.load(db,old)
            task_key=tasks_api.key(notice.get('assessment_id'))
            task=tasks.get(task_key)
            receipt=notice.get('assessment_completion')
            task_event=bool(task_key and (receipt or notice.get('status')=='assessment'))
            relative=notice.get('assessment_relative')
            assessment_ok=bool(notice.get('assessment_id') and notice.get('received_at') and notice.get('sent_precision')=='exact' and
                (task or not tasks and not prior_assessment and (not old or old['status'] in ('saved','submitted','waiting'))))
            if relative and assessment_ok and overrides.get('same_assessment_confirmed') is not True:
                raise ValueError('请明确确认邮件来源、发送时间及同一测评编号后，再更新相对截止估计。')
            base=dict(notice)
            if receipt:
                if not old:
                    raise ValueError('请为测评完成回执选择已有投递记录。')
                if not task or not _utc(task.get('notice_at')) or not notice.get('received_at') or notice.get('sent_precision')!='exact' or notice.get('requires_review') or match_application(notice,self.rows(db,'SELECT * FROM applications')).get('match_id')!=old['id']:
                    if overrides.get('review_confirmed') is not True:
                        raise ValueError('完成回执无法唯一确认原测评，请复核；不会清除其他待办。')
                    base['review_only']=True
                elif overrides.get('assessment_completion_confirmed') is not True:
                    raise ValueError('请明确确认此回执只完成测评 '+notice['assessment_id']+'。')
            if receipt and task and _utc(task.get('notice_at')) and _utc(notice.get('received_at')) and _utc(notice['received_at'])<=_utc(task['notice_at']):
                base['review_only']=True
            if task_event and task and task.get('completed'):
                base['review_only']=True
            if task_event and task and _utc(task.get('notice_at')) and (not _utc(notice.get('received_at')) or _utc(notice['received_at'])<_utc(task['notice_at'])):
                base['review_only']=True

            if relative and not assessment_ok:
                if overrides.get('review_confirmed') is not True:
                    raise ValueError('无法确认同一测评或发送时间，请复核；不能自动更新截止估计。')
                if not old:
                    raise ValueError('缺少测评身份，先手动建立待核实记录；不从本通知创建截止估计。')
                base['review_only']=True
                base['warnings']=list(base.get('warnings',[]))+['测评身份/发送时间未确认，仅记录历史，不改截止时间。']

            safe={k:v for k,v in overrides.items() if k in APP_FIELDS[:-2] and k not in ('resume_label','submitted_at','follow_up_on')}
            if clear_reply and (not explicit_target or '_preview_apps' not in notice
                    or {'status','interview_at','interview_reply_by'} & safe.keys()
                    or not retained_interview_reply_deadline(notice,old)):
                raise ValueError('当前预览不能清除旧面试回复期限，请重新预览，或在投递详情中手动编辑。')
            if 'status' in safe and safe['status'] not in STATUS:
                raise ValueError('请选择有效的流程状态。')
            base.update(safe)
            if notice.get('requires_review') and 'status' not in safe:
                if not old:
                    raise ValueError('需复核的邮件新建记录时必须明确选择状态。')
                base['review_only']=True
            if 'status' in safe:
                base['has_explicit_status']=True
            prior=None
            if old:
                prior=db.execute('SELECT id FROM history WHERE application_id=? AND fingerprint=?',(id,notice['fingerprint'])).fetchone()
                if not prior and notice.get('eml_legacy_fingerprint'):
                    prior=db.execute('SELECT id FROM history WHERE application_id=? AND fingerprint=?',
                        (id,notice['eml_legacy_fingerprint'])).fetchone()
                if not prior and notice.get('legacy_fingerprint'):
                    prior=db.execute('SELECT id FROM history WHERE application_id=? AND fingerprint=? AND received_at=?',
                        (id,notice['legacy_fingerprint'],notice.get('received_at',''))).fetchone()
            if prior:
                return {'application':old,'duplicate':True,'applied':False,'warnings':['同一通知已记录']}
            # An exact previously imported EML must not be reassigned or
            # create another application through the review controls. Keep the
            # check in the write transaction: preview snapshots alone don't
            # detect history-only imports that leave application rows unchanged.
            if notice.get('is_eml') and notice.get('fingerprint'):
                linked=db.execute('SELECT application_id FROM history WHERE fingerprint=? LIMIT 1',
                    (notice['fingerprint'],)).fetchone()
                if linked:
                    raise ValueError('同一封邮件已关联已有投递，请查看原岗位的通知历史；不能重复关联或新建。')
                # A pre-upgrade content hash records no original Message-ID.
                # A match may be either the same message or an independent
                # template receipt; do not claim certainty or silently write.
                dated_legacy=notice.get('eml_legacy_fingerprint')
                undated_legacy=notice.get('legacy_fingerprint')
                if dated_legacy and db.execute(
                        'SELECT id FROM history WHERE fingerprint=? OR (fingerprint=? AND received_at=?) LIMIT 1',
                        (dated_legacy,undated_legacy,notice.get('received_at',''))).fetchone():
                    raise ValueError('旧版通知历史缺少原邮件标识，可能已关联已有投递；请核对原岗位的通知历史，暂不能重复关联或新建。')
            compare_old=old
            if task_event and old and not base.get('review_only'):
                compare_old={**old,'last_notice_at':task.get('notice_at','') if task else ''}
                if receipt and old['status'] in ('interview','offer','closed'):
                    compare_old['status']='assessment'
            merged=apply_notice(base,compare_old)
            applied=bool(merged.get('update_applied',True))
            if not old:
                merged={**merged,**safe}
                applied=True
            elif applied:
                # The user can explicitly correct rank-independent fields.
                merged.update(safe)
                if clear_reply:
                    merged['interview_reply_by']=''
                    merged['date_precision'].pop('interview_reply_by',None)
            if applied and task_event and not base.get('review_only'):
                # A repeat invitation/reminder with no new deadline is not
                # evidence that the existing task's deadline was cancelled.
                # An explicit user edit remains authoritative.
                undated_repeat=bool(task and not receipt and not base.get('deadline') and 'deadline' not in safe)
                retain_task_deadline=bool(task and (receipt or undated_repeat))
                task={'id':notice['assessment_id'],'completed':bool(receipt),
                    'deadline':task.get('deadline','') if retain_task_deadline else base.get('deadline',''),
                    'precision':task.get('precision','unknown') if retain_task_deadline else base.get('date_precision',{}).get('deadline','unknown'),
                    'notice_at':notice.get('received_at','')}
                tasks[task_key]=task
                if not old or old['status'] in ('saved','submitted','waiting','assessment'):
                    pending=[t for t in tasks.values() if not t['completed']]
                    # Compare deadlines using the same end-of-day convention as the
                    # dashboard; date-only notices must not hide an exact cutoff
                    # on that date. Preserve the original raw value and precision.
                    dated=sorted((t for t in pending if at(t['deadline'])),
                                 key=lambda t:(at(t['deadline']),len(t['deadline'])==10))
                    merged['status']='assessment' if pending else 'waiting'
                    # No task deadline changed in an undated repeat. In
                    # assessment status preserve the current aggregate too,
                    # including a manually corrected or cleared deadline.
                    if not (undated_repeat and old and old['status']=='assessment'):
                        merged['deadline']=dated[0]['deadline'] if dated else ''
                        merged.setdefault('date_precision',{}).pop('deadline',None)
                        if dated:merged['date_precision']['deadline']=dated[0]['precision']
                    merged['next_action']='待完成测评：'+', '.join(t['id'] for t in pending) if pending else '测评已完成，等待招聘方结果'
                if receipt and old and old['status'] in ('interview','offer','closed'):
                    for field in ('status','deadline','interview_at','interview_reply_by','next_action','date_precision'):
                        merged[field]=old[field]
                if old and _utc(old.get('last_notice_at')) and (not _utc(merged.get('last_notice_at')) or _utc(merged['last_notice_at'])<_utc(old['last_notice_at'])):
                    merged['last_notice_at']=old['last_notice_at']
            if applied:
                for f in ('deadline','interview_at','interview_reply_by'):
                    if f in safe and safe[f]!=notice.get(f):
                        if safe[f]:
                            merged.setdefault('date_precision',{})[f]='date' if len(str(safe[f]))==10 else 'exact'
                        else:
                            merged.setdefault('date_precision',{}).pop(f,None)
                row=self._save_application(db,merged)
                if task_event and not base.get('review_only'):
                    tasks_api.save(db,row['id'],tasks)
                if notice.get('assessment_id') and base.get('status')=='assessment' and (not relative or assessment_ok):
                    db.execute('INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                        ('assessment:'+str(row['id']),notice['assessment_id']))
            else:
                row=old
            warnings=list(dict.fromkeys((notice.get('warnings') or [])+(merged.get('warnings') or [])))
            history_status=base.get('status') if base.get('has_explicit_status') and not base.get('review_only') else ''
            label='识别状态：'+str(history_status or '待核实')
            interview_fields=(('interview_at','面试'),('interview_reply_by','面试回复期限'))
            # Keep notice evidence distinct from values the user confirmed.
            times='；'.join(f'{name} {notice[k]}' for k,name in interview_fields if notice.get(k))
            if base.get('deadline'):
                times='；'.join(filter(None,(f"截止 {base['deadline']}",times)))
            edits=[]
            if applied:
                for k,name in interview_fields:
                    if k not in safe or date_value(notice.get(k) or '')==row[k]:
                        continue
                    edits.append(f'复核时手动改为{name} {row[k]}' if row[k] else f'复核时手动清空{name}')
            evidence=['证据 '+e['source']+' / '+e['field']+'：'+e['quote'] for e in notice.get('evidence',[])][:12]
            change='复核时手动清除了旧面试回复期限：'+old['interview_reply_by'] if applied and clear_reply else ''
            msg=('；'.join(x for x in (label,times,*edits,change,*warnings,*evidence) if x))[:6000]
            sent_precision=base.get('sent_precision')
            if not base.get('received_at') or sent_precision not in ('date','exact'):
                sent_precision='unknown'
            db.execute('INSERT INTO history(application_id,fingerprint,created_at,received_at,status,source_url,notes,applied,sent_precision) VALUES (?,?,?,?,?,?,?,?,?)',
                (row['id'],notice['fingerprint'],now(),short(base.get('received_at')),short(history_status),safe_url(base.get('source_url')),msg,int(applied),sent_precision))
            return {'application':row,'duplicate':False,'applied':applied,'warnings':warnings}

    def state(self):
        with self.connect() as db:
            apps=self.rows(db,'SELECT * FROM applications ORDER BY updated_at DESC,id DESC')
            import assessment_tasks
            for app in apps:
                tracked=list(assessment_tasks.load(db,app).values())
                if tracked:app['assessment_tasks']=tracked
            profile=self.profile_snapshot(db)
            jobs=self.rows(db,'SELECT * FROM jobs ORDER BY active DESC,id DESC')
            # Only explicit catalogue-to-application links are authoritative.
            # Similar titles and reused requisition numbers are not links.
            application_ids={str(app['id']):app['id'] for app in apps}
            linked_apps={r['key'].removeprefix('job_application:'):application_ids.get(r['value'])
                         for r in db.execute("SELECT key,value FROM settings WHERE key GLOB 'job_application:*'")}
            source_map={r['id']:r for r in self.rows(db,'SELECT * FROM sources')}
            reviews={int(r['key'].split(':')[1]):json.loads(r['value']) for r in db.execute("SELECT key,value FROM settings WHERE key LIKE 'source_review:%'")}
            polls={int(r['key'].split(':')[1]):r['value'] for r in db.execute("SELECT key,value FROM settings WHERE key LIKE 'source_check:%'")}
            returned_by_source={source_id:set(info['returned']) for source_id,info in reviews.items()
                                if isinstance(info.get('returned'),list)}
            # Keep the original catalogue ordering and cap candidates at nine:
            # at most one entry is the current job, leaving eight other matches.
            title_index, req_index, identity_keys = {}, {}, {}
            for pos, job in enumerate(jobs):
                company=normalized(job['company'])
                title_key=(company,normalized(job['title']),normalized(job['location']))
                req_key=(company,normalized(job['requisition']))
                identity_keys[job['id']]=(pos,title_key,req_key)
                for index,key in ((title_index,title_key),(req_index,req_key)):
                    matches=index.setdefault(key,[])
                    if len(matches)<9:matches.append(pos)
            for job in jobs:
                job['application_id']=linked_apps.get(job['source_id'])
                src=source_map.get(job['board_id'])
                if src and src['provider']!='demo':
                    info=reviews.get(src['id'],{})
                    last=info.get('seen_at',{}).get(job['source_id'],'')
                    closed=info.get('closed_at',{}).get(job['source_id'],'')
                    expired=not last or (datetime.now(timezone.utc)-datetime.fromisoformat(last)).total_seconds()>86400
                    pending=job['id'] in info.get('missing',[])
                    # A partial response can verify the jobs it actually returned
                    # even while absent jobs remain uncertain. A later failed or
                    # pending request invalidates the previous observation.
                    current_snapshot=bool(info.get('token') and polls.get(src['id'])==info['token'])
                    returned=(job['source_id'] in returned_by_source[src['id']]
                              if src['id'] in returned_by_source else not src['last_error'])
                    uncertain=bool(not current_snapshot or not returned or expired or pending)
                    job['source_verification']={'uncertain':uncertain,'last_seen':last,'closed_confirmed_at':closed,
                        'message':('本次暂不可核实；保留最后记录状态。' if uncertain else '本次接口返回了此岗位。')+' 最后记录：'+('开放' if job['active'] else '关闭')+'；上次接口见到：'+(last or '旧记录未记录时间'),
                        'closure_evidence':info.get('closure_evidence',{}).get(str(job['id'])),
                        'close_token':info.get('token') if pending and polls.get(src['id'])==info.get('token') else ''}
                pos,title_key,req_key=identity_keys[job['id']]
                candidates=set(title_index[title_key])
                if job['requisition']:candidates.update(req_index[req_key])
                candidates.discard(pos)
                similar=[jobs[i]['id'] for i in sorted(candidates)[:8]]
                job['identity_review']=('相似岗位或编号重复，已分别保留；请核对来源和职责后分别记录。相关条目：'+', '.join(map(str,similar[:8]))) if similar else ''
            # Keep recent notifications for desktop polling. Include a bounded
            # separate page of older unread notifications so they cannot vanish.
            recent=self.rows(db,'SELECT * FROM notifications ORDER BY id DESC LIMIT 250')
            older_unread=self.rows(db,'SELECT * FROM notifications WHERE read=0 AND id<? ORDER BY id DESC LIMIT 250',
                                   (recent[-1]['id'],)) if recent else []
            unread_count=db.execute('SELECT COUNT(*) FROM notifications WHERE read=0').fetchone()[0]
            return dict(applications=apps,today=prioritize(apps),**profile,
                companies=self.rows(db,'SELECT * FROM companies ORDER BY name'),
                sources=self.rows(db,self._SOURCE_SNAPSHOT+' ORDER BY s.id'),
                jobs=jobs,
                notifications=recent,older_unread_notifications=older_unread,unread_notification_count=unread_count)

def prioritize(apps, clock=None):
    now_hk=clock or datetime.now(HK)
    ranked=[]
    for row in apps:
        status=row['status']
        if status in ('submitted','waiting'):
            follow=at(row.get('follow_up_on'))
            if follow and follow.date()<=now_hk.astimezone(HK).date():
                days=(now_hk.astimezone(HK).date()-follow.date()).days
                reason='跟进提醒 · '+('今天（香港时间）' if days==0 else f'已逾期 {days} 天')
                # Personal reminders never displace upcoming employer deadlines.
                ranked.append((1,follow.timestamp(),row['id'],{**row,'reason':reason}))
            continue
        if status not in ('assessment','interview','offer','saved'):
            continue
        due_field='interview_reply_by' if status=='interview' else 'deadline'
        due=at(row.get(due_field))
        if status=='interview':
            slot=at(row.get('interview_at'))
            # Prefer a future action over an expired one, then the earlier date.
            if slot and (not due or (slot<now_hk,slot)<=(due<now_hk,due)):
                due, due_field=slot, 'interview_at'
            if not due:
                # A cancelled or not-yet-scheduled interview is actionable,
                # but there is no appointment to attend.
                ranked.append((1,float('inf'),row['id'],{**row,'reason':'面试安排待确认'}))
                continue
        if status=='saved' and not due:
            continue
        if due and due<now_hk and status=='saved':
            continue
        label={'saved':'申请截止','assessment':'待完成网测','interview':'面试回复截止' if due_field=='interview_reply_by' and due else '待参加面试','offer':'待处理 Offer'}[status]
        days=((due.astimezone(HK).date()-now_hk.astimezone(HK).date()).days if due else None)
        precision=(row.get('date_precision') or {}).get(due_field)
        suffix=('日期待确认' if days is None else '时间已过，请确认结果' if due<now_hk else
                '今天（香港时间）' if days==0 else '明天（香港时间）' if days==1 else f'{days} 天后')
        if precision=='estimated':
            suffix+='（推算，请核对通知）'
        epoch=due.timestamp() if due else float('inf')
        # Keep still-actionable items ahead of expired items.
        group=2 if due and due<now_hk else 1 if due is None else 0
        ranked.append((group,epoch,row['id'],{**row,'reason':f'{label} · {suffix}'}))
    return [v[-1] for v in sorted(ranked)]
