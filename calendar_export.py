"""Generate local RFC 5545 iCalendar files without calendar account access."""
from datetime import date, datetime, timezone
from hashlib import sha256
import re

from workbench import HK, at
from assessment_tasks import key as assessment_key

_DEADLINE = {
    'saved': '申请截止', 'assessment': '笔试／网测截止',
    'offer': 'Offer 回复截止'
}

def _clean(value):
    value=str(value or '').replace('\r\n','\n').replace('\r','\n')
    return ''.join(c for c in value if c in ('\n','\t') or (ord(c)>=32 and ord(c)!=127))

def _escape(value):
    return (_clean(value).replace('\\','\\\\').replace('\n','\\n')
            .replace(';','\\;').replace(',','\\,'))

def _fold(line):
    chunks=[]
    body=''
    size=0
    for char in line:
        n=len(char.encode('utf-8'))
        if size+n>75:
            chunks.append(body)
            body=' '
            size=1
        body+=char
        size+=n
    chunks.append(body)
    return '\r\n'.join(chunks)

def _timestamp(dt):
    if not dt.tzinfo:
        dt=dt.replace(tzinfo=HK)
    d=dt.astimezone(timezone.utc)
    return d.strftime('%Y%m%dT%H%M%SZ')

def _start(value):
    source=str(value or '')
    try:
        if re.fullmatch(r'\d{4}-\d\d-\d\d',source):
            day=date.fromisoformat(source)
            return 'DTSTART;VALUE=DATE:'+day.strftime('%Y%m%d'), True
        if source:
            start=datetime.fromisoformat(source.replace('Z','+00:00'))
            return 'DTSTART:'+_timestamp(start), False
    except ValueError:
        pass
    return None,False

def _application_events(application, namespace, dtstamp):
    kind=application.get('status')
    scheduled=[]
    if kind in _DEADLINE:
        scheduled.append(('deadline',_DEADLINE[kind],application.get('deadline'),None))
    # The aggregate is editable independently of the notice ledger. Only
    # replace it when its value and precision agree with the earliest
    # pending identified task; otherwise preserve the user's current date.
    assessment_conflict=False
    if kind=='assessment' and application.get('assessment_tasks'):
        dated=[task for task in application['assessment_tasks']
               if not task['completed'] and at(task.get('deadline'))]
        if dated:
            earliest=min(dated,key=lambda task:(at(task['deadline']),len(task['deadline'])==10))
            if (application.get('deadline')==earliest['deadline'] and
                (application.get('date_precision') or {}).get('deadline','unknown')==earliest.get('precision','unknown')):
                scheduled=[('deadline',_DEADLINE[kind]+' ['+task['id']+']',task['deadline'],task)
                           for task in sorted(dated,key=lambda task:(at(task['deadline']),assessment_key(task['id'])))]
            else:
                assessment_conflict=True
    if kind in ('submitted','waiting'):
        scheduled.append(('follow_up_on','个人跟进',application.get('follow_up_on'),None))
    if kind=='interview':
        scheduled.append(('interview_reply_by','面试回复截止',application.get('interview_reply_by'),None))
        scheduled.append(('interview_at','面试',application.get('interview_at'),None))
    lines=[]
    company=application.get('company','')
    title=application.get('title','')
    precision=application.get('date_precision') or {}
    for field, event_name, value, task in scheduled:
        start, whole_day=_start(value)
        if not start:
            continue
        estimate=(task.get('precision') if task else precision.get(field))=='estimated'
        summary=f'{event_name}：{company} · {title}'
        if estimate:
            summary+='（推算，请核对）'
        if field=='follow_up_on':
            summary+='（个人提醒）'
        elif whole_day:
            summary+='（未注明时刻）'
        details=[]
        if application.get('requisition'):
            details.append('岗位编号：'+str(application['requisition']))
        if task:
            details.append('测评编号：'+task['id'])
        elif assessment_conflict:
            details.append('台账截止与已识别测评日期不一致；仅导出台账日期，请在工作台核对各项测评。')
        if application.get('next_action'):
            details.append('下一步：'+str(application['next_action']))
        if estimate:
            details.append('这个时间由通知推算，不是招聘方确认的精确时间。')
        if field=='follow_up_on':
            details.append('个人设置的跟进日期，不是招聘方截止时间。')
        elif whole_day:
            details.append('原记录未注明时刻；仅占位，请核对原通知。')
        details.append('手动导出，不会自动接收改期。')
        event_key=('assessment:'+assessment_key(task['id'])) if task else field
        identity=sha256(f'{namespace}|{application.get("id")}|{event_key}'.encode()).hexdigest()[:32]
        # RFC 5545 defaults to OPAQUE. A deadline, personal reminder, or
        # date-only interview placeholder should remain visible without
        # reserving time (especially a whole day) in the calendar.
        transparency='OPAQUE' if field=='interview_at' and not whole_day else 'TRANSPARENT'
        lines+=['BEGIN:VEVENT',f'UID:{identity}@job-workbench.local',f'DTSTAMP:{dtstamp}',start,
                'CLASS:PRIVATE',f'TRANSP:{transparency}',f'SUMMARY:{_escape(summary)}',f'DESCRIPTION:{_escape(chr(10).join(details))}']
        if field=='interview_at' and application.get('location'):
            lines.append(f'LOCATION:{_escape(application["location"])}')
        lines.append('END:VEVENT')
    return lines

def export_applications(applications, namespace='', clock=None):
    dtstamp=_timestamp(clock or datetime.now(timezone.utc))
    events=[]
    for application in applications:
        events.extend(_application_events(application, namespace, dtstamp))
    if not events:
        raise ValueError('没有可导出的日期。')
    lines=['BEGIN:VCALENDAR','VERSION:2.0','PRODID:-//Job Workbench//Application Dates//ZH-CN','CALSCALE:GREGORIAN','METHOD:PUBLISH',*events,'END:VCALENDAR']
    return ('\r\n'.join(_fold(line) for line in lines)+'\r\n').encode('utf-8')

def export_application(application, namespace='', clock=None):
    return export_applications([application], namespace, clock)
