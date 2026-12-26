"""Local, deterministic extraction and reconciliation of recruitment notices.

This is a conservative preview parser, not a source of confirmed hiring decisions.
All writes and history are the caller's responsibility.
"""
from bisect import bisect_left
from datetime import date, datetime, time, timedelta, timezone
from email import policy
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from hashlib import sha256
from html.parser import HTMLParser
import json
import re
import unicodedata

HKT = timezone(timedelta(hours=8), 'HKT')
STATUS_ACTION = {
    'saved': '核对岗位要求，决定是否投递',
    'submitted': '等待招聘方回复',
    'waiting': '等待招聘方回复',
    'assessment': '查看原通知并完成笔试／网测',
    'interview': '核对面试时间并准备面试',
    'offer': '阅读 Offer，核对回复要求',
    'closed': '',
}
PHASE = {'saved': 0, 'submitted': 1, 'waiting': 2, 'assessment': 3, 'interview': 4, 'offer': 5, 'closed': 6}
_MONTHS = {month: i for i, month in enumerate((
    'january february march april may june july august september october november december'
).split(), start=1)}
_MONTH = r'Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?'
_DATES = [
    re.compile(r'(?<!\d)(?P<y>20\d{2})(?:[-/.]|\s*年\s*)(?P<m>\d{1,2})(?:[-/.]|\s*月\s*)(?P<d>\d{1,2})(?:\s*[日号號]|(?!\d))', re.I),
    re.compile(r'(?<!\d)(?:(?P<y>20\d{2})\s+)?(?P<d>\d{1,2})(?:st|nd|rd|th)?[ ,\-]+(?P<english>' + _MONTH + r')\.?\b(?:[ ,\-]+(?P<y2>20\d{2})(?![:\d]))?', re.I),
    re.compile(r'\b(?P<english>' + _MONTH + r')\.?[ ,\-]+(?P<d>\d{1,2})(?:st|nd|rd|th)?\b(?:[ ,\-]+(?P<y>20\d{2})(?![:\d]))?', re.I),
    re.compile(r'(?<![\d年])(?P<m>\d{1,2})\s*月\s*(?P<d>\d{1,2})\s*[日号號]', re.I),
]
_CLOCK = re.compile(
    r'^[\s,T，]*(?:(?:at|on|time|时间|時間)\s*[:：]?\s*)?'
    r'(?:(?:Mon(?:day)?|Tue(?:sday)?|Wed(?:nesday)?|Thu(?:rsday)?|Fri(?:day)?|Sat(?:urday)?|Sun(?:day)?)[,. ]+|[（(](?:周|週|星期)[一二三四五六日天][）)]\s*)?'
    r'(?P<half>上午|下午|晚上|中午)?\s*(?P<h>\d{1,2})'
    r'(?:[:：](?P<minute>\d{2})(?::\d{2})?|[点點时時](?P<zhminute>\d{1,2})?\s*分?|(?=\s*[ap]\.?m\.?\b))'
    r'\s*(?P<meridiem>[ap]\.?m\.?)?(?!\d)', re.I)
_RELATIVE = re.compile(
    r'(?:(?:within|another|next|extended\s+(?:by|for)|延长|延長|额外|額外|接下[来來])\s*(?:the\s+next\s+|another\s+)?'
    r'(?P<n1>\d{1,3}|one|two|three|four|five|six|seven)\s*(?P<u1>business\s+days?|working\s+days?|calendar\s+days?|days?|hours?|小[时時]|[个個]?工作[日天]|天|日)|'
    r'(?P<n2>\d{1,3})\s*(?P<u2>小[时時]|[个個]?工作[日天]|天|日)\s*(?:内|內|之[内內]))', re.I)
_DEADLINE = re.compile(r'deadline|due(?:\s+(?:by|on|at))?|no later than|(?:complete|submit|respond|reply|finish)\b[^.\n]{0,80}\b(?:by|before|within)\b|closes?|expires?|cutoff|cut-off|截止|最[晚遲迟]|限期|[内內]完成|延[期至长長]|須於|须于|請於|请于', re.I)
_OFFER_ACCEPT_BY = re.compile(r'\s*(?:please|kindly)\s+accept(?:\s+(?:this|the|our)\s+offer)?\s+(?:by|before)\s*[:：]?\s*', re.I)
_OFFER_OR = re.compile(r'\bor\b|或者?', re.I)
_OFFER_ALTERNATIVE = re.compile(
    r'\s*(?:\(?\s*(?:HKT|SGT|Z|香港(?:时间|時間)?|北京(?:时间|時間)?|'
    r'(?:GMT|UTC)(?:\s*[+-]\s*[\d:]+)?|[+-]\d{2}:?\d{2})\s*\)?)?'
    r'\s*[,，]?\s*(?:\bor\b|或者?)\s*(?P<label>(?:by|before)\s+)?', re.I)
_EVENT = re.compile(r'interview|面[试試]|date\s*/\s*time|面談|面谈', re.I)
_APPLICATION_LIMIT = re.compile(r'\bapplications?\s+(?:deadline|clos(?:e[sd]?|ing date))|(?:申请|申請|投递|投遞|报名|報名)(?:的)?截止', re.I)
_REPLY_LIMIT = re.compile(r'\b(?:reply|respond|response|rsvp|confirm(?:ation)?)\b.{0,55}?\b(?:by|before|within|deadline|due|no later than)\b|\brsvp\s*[:：]|(?:回复|答复|回覆|答覆|确认|確認).{0,12}?(?:截止|期限|限期|最晚|最迟|最遲)', re.I)
_CANCELLED = re.compile(r'interview\s+(?:(?:has been|was|is)\s+)?cancel(?:led|ed)|已取消.{0,15}面[试試]|面[试試].{0,15}已取消', re.I)
# Keep ASCII identifiers and slash paths out, but allow adjacent Chinese text.
_NON_YEAR_FIRST_SLASH_DATE = re.compile(r'(?<![\w/])(?:0?[1-9]|[12]\d|3[01])/(?:0?[1-9]|[12]\d|3[01])/20\d{2}(?![\w/])', re.ASCII)
_MULTIPLE_INTERVIEW_TIMES = '检测到多个可能的面试时间，请手动确认。'
_MULTIPLE_DEADLINES = '检测到多个可能的截止时间，请手动确认。'
_CANCELLATION_DATE_REVIEW = '通知同时提到面试取消和日期，无法确定是原场次还是新安排；请核对后手动确认，不会自动更改台账。'
# A prospective rejection followed by its condition is not a decision.
# Keep the boundary at this sentence so a subsequent definite rejection is
# still detected, and keep ordinary assessment/interview deadlines intact.
# Only a single soft line break may separate words. Paragraph breaks
# and quote barriers are deliberately not whitespace in this expression.
_CONDITIONAL_GAP = r'(?:[ \t]+|[ \t]*\n[ \t]*)'
# Continuations may split the material name, deadline, date/time or zone.
# A blank/quoted/HTML paragraph, sentence punctuation, or a separate
# capitalized sentence or status/identity header remains a boundary.
# Restrict cross-line continuation to likely words/numbers/date zones;
# a distinct outcome must still be scanned as independent evidence.
_CONDITIONAL_CONTINUATION = (
    r'\n[ \t]*(?!\n|(?:company|employer|organization|organisation|role|position|job(?: title| id)?|'
    r'requisition|vacancy|deadline|date|time|subject|from|to)\s*[:：#]|'
    r'(?:your|the|this) application\s+(?:was|is|has been)\b|'
    r'(?:unfortunately|regrettably)\b|thank you for applying\b|'
    r'(?:your|the|this) interview\s+(?:was|is|has been)\b|'
    r'we\s+(?:regret|are pleased|are sorry)\b|'
    r'interview\s+(?:invitation|confirmation|confirmed|cancelled|rescheduled)\b|'
    r'online\s+(?:assessment|test)\b|(?:assessment|test)\s+(?:invitation|deadline)\b)'
    r'(?=(?-i:[a-z0-9]|[+-]\d|HKT\b|SGT\b|UTC\b|GMT\b|Z\b|'
    r'Jan(?:uary)?\b|Feb(?:ruary)?\b|Mar(?:ch)?\b|Apr(?:il)?\b|May\b|Jun(?:e)?\b|'
    r'Jul(?:y)?\b|Aug(?:ust)?\b|Sep(?:tember)?\b|Oct(?:ober)?\b|Nov(?:ember)?\b|Dec(?:ember)?\b))')
_CONDITIONAL_REJECTION = re.compile(
    rf'\b(?:(?:(?:your|the|this){_CONDITIONAL_GAP}application|you){_CONDITIONAL_GAP})?'
    rf'(?:will|would|may|might|could){_CONDITIONAL_GAP}(?:'
    rf'(?:become|be){_CONDITIONAL_GAP}unsuccessful|'
    rf'not{_CONDITIONAL_GAP}(?:be{_CONDITIONAL_GAP})?(?:shortlisted|selected|progress(?:ed|ing)?)|'
    rf'not{_CONDITIONAL_GAP}(?:be{_CONDITIONAL_GAP}moving|move|proceed|progress)|'
    rf'be{_CONDITIONAL_GAP}(?:rejected|closed|withdrawn))'
    r'\b[^.!。！？;；\n]{0,100}?(?:\n[ \t]*)?\b(?:if|unless)\b'
    r'(?:[ \t]+|\n[ \t]*)'
    rf'(?:[^.!。！？;；\n]|{_CONDITIONAL_CONTINUATION}){{1,400}}', re.I)
_CONDITIONAL_REJECTION_REVIEW = '通知含条件性拒绝或补材料期限，并非已结束；请核实原文及实际截止，避免覆盖现有流程。'
_NOT_OLD = re.compile(r'previous(?:ly)?|original(?:ly)?|formerly|old (?:time|date)|原定|原时间|原時間|旧时|舊時', re.I)
_NEW = re.compile(r'rescheduled\s*(?:to|for)|new\s+(?:time|date|deadline)|updated\s+(?:time|date|deadline)|extended\s+to|改[为為到至]|新(?:时间|時間|日期|截止)|延期至|延長至|延长至|调整[至到为]|調整[至到為]', re.I)


def _clean(value):
    return str(value or '').strip()


def _utc(value):
    if isinstance(value, datetime):
        obj = value
    elif _clean(value):
        raw = _clean(value)
        try:
            obj = datetime.fromisoformat(raw.replace('Z', '+00:00'))
        except ValueError:
            try:
                obj = parsedate_to_datetime(raw)
            except (ValueError, TypeError, OverflowError):
                return None
    else:
        return None
    if obj is None:
        return None
    return obj.replace(tzinfo=HKT) if obj.tzinfo is None else obj


def _norm(value):
    return ' '.join(unicodedata.normalize('NFKC', _clean(value)).casefold().split())


def _qid(value):
    return _norm(value)


def _strip_history(text):
    # Keep notices pasted or forwarded on their own; exclude quoted history after
    # the author has already written a meaningful status or schedule.
    lines = []
    for line in text.replace('\r\n', '\n').replace('\r', '\n').splitlines():
        if line.lstrip().startswith('>'):
            # Omitted quoted lines still separate adjacent author text.
            lines.append('')
            continue
        if re.match(r'\s*(?:-{2,}\s*(?:original message|forwarded message|转发邮件|轉寄郵件|原始邮件)|On .{8,} wrote:|在.+写道[:：])', line, re.I):
            previous = '\n'.join(lines)
            if _DEADLINE.search(previous) or _EVENT.search(previous) or _status(previous)[0] == 'offer':
                break
            continue
        lines.append(line)
    return '\n'.join(lines).strip()


def _completed(text):
    # Do not treat "not completed the assessment" or "if you completed
    # the assessment" as a completed round.
    for sentence in re.split(r'[。!\n]|\.(?:\s|$)', text):
        # A job named Test/Assessment is not the object of an application receipt.
        if re.search(r'\b(?:application|resume|cv)\b.{0,120}\b(?:submitted|received|completed)\b|(?:申请|申請|投递|投遞|简历|簡歷).{0,60}(?:已提交|已收到|已完成|提交成功)',sentence,re.I):
            continue
        if re.search(r'\b(?:not|never|if|once|yet to|must|should)\b|未.{0,10}(?:完成|提交)|如已|若已|请完成|請完成', sentence, re.I):
            continue
        if re.search(r'\b(?:assessment|test|hackerrank|codility)\s+(?:(?:has been|was|is)\s+)?(?:successfully\s+)?(?:submitted|completed)\b|(?:completed|submitted)\s+(?:the|your)\s+(?:online\s+)?(?:assessment|test)\b|(?:笔试|筆試|网测|網測|测评|測評)\s*(?:已完成|已提交|提交成功)', sentence, re.I):
            return True
    return False


def _status(text):
    text = _CONDITIONAL_REJECTION.sub(' ', text)
    if re.search(r'(?:if|should you|如未|若未|如果|若通过|若通過|通过后|通過後|逾期)[^.!。\n]{0,100}', text, re.I):
        # Conditional warnings (e.g. noncompletion *will* result in withdrawal)
        # are not confirmed rejection evidence.
        text = re.sub(r'(?:\bif\b|should you|如未|若未|如果|若通过|若通過|通过后|通過後|逾期)[^.!。\n]{0,180}', '', text, flags=re.I)
    if re.search(r'not (?:be |been )?(?:shortlisted|selected|progress(?:ed|ing)?)|will not (?:be moving|move|proceed|progress)|unsuccessful|regret to inform.{0,100}application|application (?:has been |was |is )?(?:rejected|closed|withdrawn)|position (?:has been |was )?filled|未(?:能)?通过|未(?:能)?通過|未入围|未入圍|不再推进|不再推進|流程终止|流程終止|已拒绝|已拒絕|已撤回|很遗憾[^。]{0,70}(?:未|无法)|很遺憾[^。]{0,70}(?:未|無法)', text, re.I):
        return 'closed', True, 'high'
    if re.search(r'offer (?:letter|of employment)|pleased to offer|(?:would like to|delighted to) offer you (?:the|a) (?:role|position|internship)|formal offer|录用通知|錄用通知|正式\s*offer|实习录用|實習錄用', text, re.I):
        return 'offer', True, 'high'
    if _CANCELLED.search(text):
        return 'interview', True, 'medium'
    if re.search(r'面[试試](?:回复|回覆|答复|答覆)(?:截止|期限)|(?:回复|回覆|[确確][认認])(?:是否|能否)?(?:参加|參加|出席)(?:本次)?面[试試]|\binterview (?:rsvp|reply deadline|response deadline)\b', text, re.I):
        return 'interview', True, 'high'
    if re.search(r'interview (?:invitation|confirm(?:ation|ed)|reschedul\w+|(?:has been|was|is)\s+(?:rescheduled|scheduled|confirmed))|(?:reschedul\w+|confirm\w+|invit\w+|join|attend|schedule\w*)[^.!。\n]{0,95}\binterview\b|(?:Date\s*/\s*Time|interviewer)\s*[:：]|面[试試](?:通[知告]|邀请|邀請|安排|改期|确认|確認|时间|時間)|邀[请請][^。]{0,30}面[试試]|面談通知', text, re.I):
        return 'interview', True, 'high'
    if _completed(text):
        return 'waiting', True, 'high'
    if re.search(r'online assessment|online test|coding (?:challenge|assessment|test)|assessment (?:invitation|reopened|deadline|extension)|hackerrank|codility|网测|網測|笔试|筆試|在线测评|在線測評', text, re.I):
        return 'assessment', True, 'high'
    if re.search(r'(?:application|resume|cv)\b[^.\n]{0,30}\b(?:received|submitted|under review)|(?:received|reviewing)\b[^.\n]{0,25}\b(?:application|resume|cv)|thank you for applying|已收到.{0,15}(?:申请|申請|投递|投遞|简历|簡歷)|感谢.{0,8}投递|感謝.{0,8}投遞|投[递遞]成功|审核中|審核中', text, re.I):
        return 'waiting', True, 'high'
    return 'waiting', False, 'low'


# The legacy numeric fallback (also used for old fingerprints) and pasted
# identity evidence share the same numeric value grammar.
_LABELLED_NUMERIC_REQUISITION = r'(?:requisition(?:\s+(?:id|number|no\.?))?|job id|vacancy id)'
_NUMERIC_REQUISITION_VALUE = r'(?:[A-Z]{1,8}[-_])?\d{3,}(?:[-_]\w+)?'


def _identity(text, company, title, requisition):
    fields = {}
    labels = {
        'company': r'company|employer|organization|organisation|公司名称|公司名稱|公司|雇主',
        'title': r'job title|job|position|role|申请岗位|申請崗位|岗位名称|崗位名稱|岗位|崗位|职位|職位',
        'requisition': r'requisition(?:\s*(?:id|number|no\.?))?|job\s*(?:id|reference|no\.?)|vacancy\s*(?:id|number)|岗位编号|崗位編號|职位编号|職位編號|招聘编号|招聘編號',
    }
    for key, provided in [('company', company), ('title', title), ('requisition', requisition)]:
        found = re.search(r'^\s*(?:' + labels[key] + r')\s*[:：#]\s*([^\n]{1,150})', text, re.I | re.M)
        fields[key] = _clean(provided or (found[1] if found else ''))
    if not fields['company']:
        # Prefer explicit body signatures over guessing by an email domain,
        # which often belongs to a portal or recruiting agency.
        found = re.search(r'^\s*([^\n:：]{2,60}?)\s+(?:campus recruiting|talent acquisition|graduate recruitment|early careers|recruiting|recruitment|careers|HR)(?:\s+team)?\s*$', text, re.I | re.M)
        if not found:
            found = re.search(r'^\s*([^\n:：]{2,40}?)(?:人才招聘部|校招团队|校招團隊|招聘团队|招聘團隊|人力资源部|人力資源部)\s*$', text, re.M)
        inferred = _clean(found[1] if found else '')
        if re.search(r'[.。!?？]|^(?:dear|thanks?|best|the|campus|talent|grad(?:uate)?|early|hr|人力|招聘)\b', inferred, re.I):
            inferred = ''
        fields['company'] = inferred
    if not fields['requisition']:
        found = re.search(r'\b' + _LABELLED_NUMERIC_REQUISITION + r'\s*[:#：]?\s*(' + _NUMERIC_REQUISITION_VALUE + r')\b', text, re.I)
        if not found:
            found = re.search(r'\b(JR[-_]\d{4,})\b', text, re.I)
        fields['requisition'] = _clean(found[1] if found else '')
    if not fields['title']:
        fields['title'] = _narrative_title(text)
    return fields


def _narrative_title(text):
    found = re.search(r'\b(?:position of|role of|your application for (?:the )?(?:position|role) of|applied for(?: the position of)?)\s*[:：]?\s*([^\n.!。]{3,100})', text, re.I)
    # Companies sometimes prefix this text with the job ID.
    inferred = re.sub(r'^JR[-_]\d{4,}\s*[-:：]?\s*', '', _clean(found[1] if found else ''), flags=re.I)
    return re.split(r'\s*(?:[,;；，]|\s+at\s+|\s+has\s+been\s+|\s+was\s+|\s+in\s+Hong Kong)', inferred, maxsplit=1, flags=re.I)[0].strip()


def _timezone_continues(suffix):
    """Distinguish a suffix belonging to a zone token from display prose."""
    # A dash surrounded by whitespace can introduce an interview duration.
    # A complete time unit distinguishes this from a second numeric offset.
    if re.match(
        r'\s+-\s+\d+(?:[.,]\d+)?(?:\s*|-)(?:'
        r'(?:minutes?|mins?|hours?|hrs?|seconds?|secs?)\b|'
        r'(?:分钟|小时|秒钟|秒))',
        suffix, re.I):
        return False
    return bool(re.match(
        r'[\w:+-]|[.,](?=\d)|\s+(?:(?:GMT|UTC)\s*[+-]|[+-](?=\S|\s*(?:[\d:+-]|\Z|(?:GMT|UTC)\s*[+-])))',
        suffix, re.I))


def _date_hits(line, received, *, offer_alternatives=False):
    hits = []
    date_matches = [list(exp.finditer(line)) for exp in _DATES]
    date_starts = sorted({m.start() for matches in date_matches for m in matches})
    for matches in date_matches:
        for m in matches:
            if any(start <= m.start() < end or start < m.end() <= end for start, end, *_ in hits):
                continue
            parts = m.groupdict()
            explicit = parts.get('y') or parts.get('y2')
            if not explicit and not received:
                hits.append((m.start(), m.end(), '', 'unknown', '日期缺少年份，且未提供收件日期。'))
                continue
            y = int(explicit) if explicit else received.astimezone(HKT).year
            english = parts.get('english')
            mo = int(parts['m']) if not english else next(i for name, i in _MONTHS.items() if name.startswith(english[:3].lower()))
            try:
                day = date(y, mo, int(parts['d']))
                if not explicit and received and day < received.astimezone(HKT).date() - timedelta(days=31):
                    day = day.replace(year=y + 1)
            except ValueError:
                continue
            # A later deadline or event on this line owns its own clock and
            # timezone. Keep a time range without a second date intact.
            next_date = bisect_left(date_starts, m.end())
            stop = date_starts[next_date] if next_date < len(date_starts) else len(line)
            after = line[m.end():stop]
            clock = _CLOCK.search(after)
            note = '' if explicit else '年份根据收件日期推算，请核对。'
            if not clock:
                hits.append((m.start(), m.end(), day.isoformat(), 'date', note))
                continue
            hour = int(clock['h'])
            minute = int(clock['minute'] or clock['zhminute'] or 0)
            meridiem = (clock['meridiem'] or '').lower().replace('.', '')
            half = clock['half']
            if meridiem or half:
                if not 1 <= hour <= 12:
                    continue
                if meridiem == 'pm' or half in ('下午', '晚上', '中午'):
                    hour = hour % 12 + 12
                elif meridiem == 'am' or half == '上午':
                    hour %= 12
            if hour > 23 or minute > 59:
                continue
            remainder = after[clock.end():]
            # Look after the first clock and optional displayed range; the
            # shared offset is usually at the end of a conference invitation.
            # Keep the complete clause for checking the suffix, rather than
            # slicing through the middle of an offset. Limit discovery
            # to the original vicinity of the clock.
            clause = re.split(r'[;；。]|\.\s|\s,\s', remainder, maxsplit=1)[0]
            if offer_alternatives:
                # A second choice must not lend its timezone to the first.
                clause = _OFFER_OR.split(clause, maxsplit=1)[0]
            candidate = clause[:44]
            offset = re.search(r'(?:GMT|UTC)\s*([+-])\s*([\d:]*)', clause, re.I)
            if offset and offset.start() >= 44:
                offset = None
            trailing_offset = re.match(r'\s*([+-])([\d:]*)', clause)
            zone = HKT
            iso_clock = after[:1].upper() == 'T' and not meridiem
            # Mail systems can use a space instead of T. Recognize an
            # attached Z or positive offset in that numeric form; a minus
            # could be the end of an ordinary interview range (14:00-15:00).
            space_clock = bool(
                re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', m[0])
                and re.fullmatch(r'[ \t]+[0-9]{2}:[0-9]{2}(?::[0-9]{2})?', after[:clock.end()])
            )
            bare_offset = trailing_offset if iso_clock or (space_clock and clause.startswith('+')) else None
            raw = offset or bare_offset
            # Z is the complete UTC designator, not a suffix for a numeric
            # offset. Do not silently prefer either marker when both appear.
            z_at_start = re.match(r'\s*Z(?![A-Za-z0-9])', candidate, re.I) if iso_clock or space_clock else None
            numeric_markers = (offset, bare_offset)
            z_after_offset = any(marker and re.match(r'\s*Z(?![A-Za-z0-9])', clause[marker.end():], re.I)
                                 for marker in numeric_markers)
            offset_after_z = z_at_start and _timezone_continues(clause[z_at_start.end():])
            if z_after_offset or (z_at_start and raw) or offset_after_z:
                hits.append((m.start(), m.end() + clock.end(), '', 'unknown', '数字时区偏移与 UTC 标记 Z 冲突，请手动核对。'))
                continue
            # A bare ISO offset and a separate GMT/UTC offset are two
            # distinct declarations. Never let the named one hide the first.
            if bare_offset and offset:
                hits.append((m.start(), m.end() + clock.end(), '', 'unknown', '存在多个时区偏移，请手动核对。'))
                continue
            if raw:
                # An explicit but invalid offset must never be treated as a
                # confirmed Hong Kong time. Match the entire numeric token.
                parsed = re.fullmatch(r'(\d{1,2})(?::?(\d{2}))?' if offset else r'(\d{2}):?(\d{2})', raw[2])
                # Reject a valid-looking prefix followed immediately by
                # another token, decimal digits, or an additional offset.
                # A full stop at the end of a sentence, parentheses and
                # ordinary prose separated by whitespace remain valid.
                suffix = clause[raw.end():]
                continuation = _timezone_continues(suffix)
                if continuation or not parsed or int(parsed[1]) >= 24 or int(parsed[2] or 0) >= 60:
                    hits.append((m.start(), m.end() + clock.end(), '', 'unknown', '时区偏移格式无效，请手动核对。'))
                    continue
                hh, mm = int(parsed[1]), int(parsed[2] or 0)
                zone = timezone(timedelta(hours=hh, minutes=mm) * (1 if raw[1] == '+' else -1))
            # Latin timezone tokens may touch a Chinese conjunction (UTC或).
            elif re.search(r'\b(?:UTC|GMT)\b', candidate, re.I | re.ASCII) or z_at_start:
                zone = timezone.utc
            elif re.search(r'\b(?:EST|EDT|PST|PDT|BST|CST|IST|CEST|CET)\b', candidate, re.I):
                hits.append((m.start(), m.end() + clock.end(), '', 'unknown', '时区缩写不明确，请手动核对。'))
                continue
            elif not re.search(r'HKT|香港|北京|北京时间|北京時間|GMT\+8|UTC\+8|SGT', candidate, re.I):
                note = ' '.join(filter(None, (note, '未写明时区，暂按香港时间。')))
            stamp = datetime.combine(day, time(hour, minute), zone).astimezone(HKT)
            precision = 'estimated' if note else 'exact'
            hits.append((m.start(), m.end() + clock.end(), stamp.isoformat(timespec='minutes'), precision, note))
    return sorted(hits)


def _interview_date_field(before, after, fallback):
    # Only associate the date with instructions in its own clause.
    lead = re.split(r'[。；;,，!?！？\n]|\.\s+', before)[-1]
    tail = re.split(r'[。；;!?！？\n]|\.\s+', after, maxsplit=1)[0].strip()
    tail = re.sub(r'^[（(]?(?:HKT|(?:香港|北京)(?:时间|時間))[)）]?\s*', '', tail, flags=re.I)
    if _APPLICATION_LIMIT.search(lead):
        return 'deadline'
    reply_after = re.match(r'(?:之?前|以?内|以?內)?\s*(?:回复|答复|回覆|答覆|确认|確認)', tail)
    if _REPLY_LIMIT.search(lead) or (reply_after and re.search(r'请[在于於]|請[在于於]|最[迟遲晚]|前|内|內', lead + tail)):
        if re.search(r"\bwe(?:\s+will|['’]ll)\b|\b(?:need not|no need to|do not|don['’]t|not required to)\b|(?:我们|我們|我方|招聘方)[将將会會]|无需|無需|不必|请勿|請勿", lead, re.I):
            return None
        return 'interview_reply_by'
    if re.match(r'(?:参加|參加|出席)面[试試]', tail):
        return 'interview_at'
    return None if fallback == 'deadline' else fallback


def _offer_choice_lines(text, received):
    """Fold hard wraps around an Offer choice, not across separate sentences."""
    def possible_value(rest):
        return (not rest or bool(re.match(r'\d', rest) or _CLOCK.match(rest))
                or any(exp.match(rest) for exp in _DATES))

    joined = []
    for raw in text.splitlines():
        line = raw.lstrip()
        prior = joined[-1] if joined else ''
        if not line or not _OFFER_ACCEPT_BY.search(prior):
            joined.append(raw)
            continue
        if re.search(r'(?:\bor\b|或者?)(?:\s+(?:by|before))?\s*$', prior, re.I):
            choice = re.sub(r'^(?:by|before)(?:\s+|$)', '', line, count=1, flags=re.I)
            if possible_value(choice):
                joined[-1] += ' ' + line
                continue
        leading = re.match(r'^(?:\bor\b|或者?)\s*(?:(?:by|before)(?:\s+|$))?', line, re.I)
        if leading and possible_value(line[leading.end():]):
            hits = _date_hits(prior, received, offer_alternatives=True)
            # Verify that the preceding line ends in the date or its time zone.
            # This avoids borrowing a later paragraph or a separate statement.
            if hits and _OFFER_ALTERNATIVE.fullmatch(prior[hits[-1][1]:] + ' or'):
                joined[-1] += ' ' + line
                continue
        joined.append(raw)
    return joined


def _date_candidates(text, status, received, *, offer_accept_only=False):
    warnings = []
    by_field = {'deadline': [], 'interview_at': [], 'interview_reply_by': []}
    interview_alternative_priorities = set()
    lines = _offer_choice_lines(text, received) if status == 'offer' else text.splitlines()
    for i, line in enumerate(lines):
        line = line.strip()
        if not line:
            continue
        # In a multi-line template the heading may carry the context.
        prev = lines[i - 1].strip() if i else ''
        context = line if _DEADLINE.search(line) or _EVENT.search(line) or len(prev) > 65 else prev + ' ' + line
        deadline = not offer_accept_only and bool(_DEADLINE.search(context))
        event = bool(_EVENT.search(context)) or (status == 'interview' and bool(re.search(r'(?:new |updated )?(?:date|time|日期|时间|時間)\s*[:：]', context, re.I)))
        has_acceptance_cue = status == 'offer' and bool(_OFFER_ACCEPT_BY.search(line))
        hits = _date_hits(line, received, offer_alternatives=has_acceptance_cue)
        previous_slot = None
        previous_acceptance = None
        for pos, (start, end, value, precision, note) in enumerate(hits):
            prefix = line[:start]
            nearest_new = list(_NEW.finditer(prefix))
            nearest_old = list(_NOT_OLD.finditer(prefix))
            old = nearest_old and (not nearest_new or nearest_old[-1].end() > nearest_new[-1].end())
            if old:
                continue
            priority = 2 if nearest_new or _NEW.search(context) and len(hits) == 1 else 1
            # Only treat acceptance wording as a deadline when it points
            # directly to this date in an explicit Offer, not another clause.
            lead = re.split(r'[。；;!?！？]|\.\s+', prefix)[-1]
            offer_acceptance = status == 'offer' and bool(_OFFER_ACCEPT_BY.fullmatch(lead))
            if previous_acceptance:
                prev_pos, prev_end, prev_priority, prev_value = previous_acceptance
                if pos == prev_pos + 1 and _OFFER_ALTERNATIVE.fullmatch(line[prev_end:start]):
                    offer_acceptance = True
                    priority = prev_priority
                    if not value or value != prev_value:
                        warnings.append(_MULTIPLE_DEADLINES)
            if offer_acceptance:
                previous_acceptance = (pos, end, priority, value)
                tail = line[end:]
                alternative = _OFFER_ALTERNATIVE.match(tail)
                if alternative:
                    other = tail[alternative.end():]
                    next_start = hits[pos+1][0] if pos+1 < len(hits) else None
                    if next_start != end + alternative.end() and (
                            alternative['label'] or not other.strip(' .') or
                            _CLOCK.match(other) or re.match(r'\d', other) or
                            any(exp.match(other) for exp in _DATES)):
                        # A partial clock, malformed date or unfinished choice
                        # is not enough evidence for a unique cutoff.
                        warnings.append(_MULTIPLE_DEADLINES)
            if not value:
                if (deadline or event or offer_acceptance) and note:
                    warnings.append(note)
                continue
            before = prefix if context == line else prev + ' ' + prefix
            previous_deadline = list(_DEADLINE.finditer(before))
            previous_event = list(_EVENT.finditer(before))
            if previous_deadline and previous_event and status == 'interview':
                field = 'deadline' if previous_deadline[-1].end() > previous_event[-1].end() else 'interview_at'
            elif previous_event and event and status == 'interview':
                field = 'interview_at'
            else:
                field = 'deadline' if deadline or offer_acceptance else 'interview_at' if event and status == 'interview' else None
            if status == 'interview':
                lead = line[hits[pos-1][1]:start] if pos else prefix
                # Some templates put the reply label on a separate line.
                if not lead.strip() and not pos and not _date_hits(prev, received):
                    lead = prev
                tail = line[end:hits[pos+1][0]] if pos+1<len(hits) else line[end:]
                field = _interview_date_field(lead, tail, field)
            if field:
                by_field[field].append((priority, value, precision, note))
            if field == 'interview_at':
                if previous_slot:
                    prev_pos, prev_end, prev_priority, prev_value = previous_slot
                    if (pos == prev_pos + 1 and value != prev_value
                            and re.search(r'\bor\b|或', line[prev_end:start], re.I)):
                        # An explicit connector wins over wording such as
                        # “或改为”, which otherwise gives the second slot priority.
                        interview_alternative_priorities.add(max(priority, prev_priority))
                previous_slot = (pos, end, priority, value)
    for m in (() if offer_accept_only else _RELATIVE.finditer(text)):
        field = 'deadline'
        if status == 'interview':
            field = _interview_date_field(text[max(0,m.start()-120):m.end()], text[m.end():m.end()+80], None)
            if field not in ('interview_reply_by','deadline'):
                continue
        elif not _DEADLINE.search(text) and status not in ('assessment', 'offer'):
            continue
        number = _norm(m['n1'] or m['n2'])
        count = int(number) if number.isdigit() else ['zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven'].index(number)
        unit = _norm(m['u1'] or m['u2'])
        if not received:
            warnings.append('相对期限需要已核实的通知时间，未自动填入截止日期。')
            continue
        if re.search(r'business|working|工作', unit):
            warnings.append('工作日期限依赖招聘方工作日历，未自动推算。')
            continue
        if not count or count > 366:
            continue
        priority = 2 if re.search(r'another|extend|延[长長]|[额額]外', m[0], re.I) else 1
        if 'hour' in unit or re.search('小[时時]', unit):
            guessed = (received.astimezone(HKT) + timedelta(hours=count)).isoformat(timespec='minutes')
        else:
            guessed = (received.astimezone(HKT).date() + timedelta(days=count)).isoformat()
        by_field[field].append((priority, guessed, 'estimated', '按通知时间推算；属于估算，以原邮件或招聘系统为准。'))
    result, precisions = {}, {}
    for field, vals in by_field.items():
        # A concrete deadline outweighs a relative estimate of the same priority.
        best = max(((row[0], row[2] != 'estimated') for row in vals), default=(0, False))
        shortlist = [row for row in vals if (row[0], row[2] != 'estimated') == best]
        unique = {row[1]: row for row in shortlist}
        if field == 'interview_at' and best[0] in interview_alternative_priorities:
            result[field], precisions[field] = '', 'unknown'
            warnings.append(_MULTIPLE_INTERVIEW_TIMES)
        elif len(unique) == 1:
            _, value, precision, note = next(iter(unique.values()))
            result[field], precisions[field] = value, precision
            if note:
                warnings.append(note)
        else:
            result[field], precisions[field] = '', 'unknown'
            if len(unique) > 1:
                warnings.append(_MULTIPLE_INTERVIEW_TIMES if field == 'interview_at' else _MULTIPLE_DEADLINES)
    return result, precisions, list(dict.fromkeys(warnings))


def parse_notice(text, received_at=None, source_url='', company='', title='', requisition=''):
    """Return an editable notice preview with no side effects."""
    notice = _parse_text(text, received_at, source_url, company, title, requisition)
    # For pasted ordinary messages, an optional manual recruitment number
    # must not silently override a different number printed in the notice.
    # Likewise, selecting the first of multiple explicit body IDs can send
    # a rejection or schedule to the wrong application. Keep both as evidence
    # without changing the historic pasted-notice fingerprint.
    # Keep blank paragraphs and omitted quote lines as boundaries; collapsing
    # them before joining a wrapped field could attach an unrelated number.
    scope = _mail_scope(text, keep_boundaries=True)
    hits = _pasted_requisition_hits(scope)
    number_evidence = [{'field': 'requisition', 'source': '粘贴通知当前正文',
                        'value': value, 'quote': quote[:250]} for value, quote in hits]
    distinct_body = {_qid(value): value for value, _ in hits}
    # Use the same evidence for selection and conflict detection. Keep the
    # legacy fingerprint from _parse_text untouched for existing histories.
    if not _clean(requisition):
        if len(distinct_body) == 1:
            notice['requisition'] = next(iter(distinct_body.values()))
        elif not distinct_body:
            bare = re.search(r'\b(JR[-_]\d{4,})\b', scope, re.I)
            notice['requisition'] = _clean(bare[1] if bare else '')
        else:
            notice['requisition'] = ''
    if _clean(requisition):
        value = _mail_scope(requisition).replace('\n', ' ')[:150]
        number_evidence.append({'field': 'requisition', 'source': '手动提供',
                                'value': value, 'quote': value})
    conflicting_numbers = len({_qid(e['value']) for e in number_evidence if _qid(e['value'])}) > 1
    if conflicting_numbers and not notice['completion'] and notice['status'] != 'assessment':
        notice['warnings'].append('粘贴通知中的岗位编号与其他正文或手动提供的编号冲突，请人工核对。')
        notice['notes'] = '\n'.join(notice['warnings'])
        # Repeated identical labels must not crowd out a conflicting ID.
        distinct_numbers = {}
        for item in number_evidence:
            distinct_numbers.setdefault(_qid(item['value']), item)
        notice['evidence'] = list(distinct_numbers.values())[:10] + notice['evidence']
        notice.update(requires_review=True, has_explicit_status=False, confidence='low',
                      status='waiting', requisition='', deadline='', interview_at='',
                      interview_reply_by='', next_action='', date_precision={},
                      completion=False, interview_cancelled=False)
    structured_paste = False
    if notice['completion'] or notice['status'] == 'assessment':
        parts = [{'source': '粘贴通知当前正文', 'text': _mail_scope(text),
                  'status_text': scope}]
        parsed = _parse_notice_parts(parts, received_at, source_url, company, title, requisition,
                                     legacy_fingerprint=notice['fingerprint'])
        if conflicting_numbers or notice['completion'] or (parsed['assessment_id'] and parsed['status'] == 'assessment'):
            notice = parsed
            structured_paste = True

    # The legacy parser gives manual fields and the first body label priority.
    # Keep all distinct explicit current-body titles as independent evidence,
    # so neither priority can hide a contradictory role. The scoped body
    # excludes old quotes and suggested jobs; the legacy fingerprint is not
    # recomputed. Do not treat ordinary narrative or links as extra titles.
    title_evidence = {}
    for value, quote in _pasted_title_hits(scope):
        title_evidence.setdefault(_norm(value), {'field': 'title',
            'source': '粘贴通知当前正文', 'value': value, 'quote': quote[:250]})
    # Read the role from exactly the same scoped explicit evidence that is
    # checked for conflicts. Leave the legacy fingerprint unchanged.
    if not _clean(title):
        if len(title_evidence) == 1:
            notice['title'] = next(iter(title_evidence.values()))['value']
        elif not title_evidence and not structured_paste:
            # Do not fall back to a legacy label match across a blank/quote
            # or inside redacted URLs/recommendations. Narrative names still
            # use the existing inference on the active, scoped body.
            notice['title'] = _narrative_title(scope)
    if _clean(title):
        value = _mail_scope(title).replace('\n', ' ')[:150]
        if _norm(value):
            title_evidence.setdefault(_norm(value), {'field': 'title',
                'source': '手动提供', 'value': value, 'quote': value})
    if len(title_evidence) > 1:
        warning = '粘贴通知中存在岗位名称冲突（当前正文或手动提供），请人工核对。'
        notice['warnings'] = list(dict.fromkeys(notice['warnings'] + [warning]))
        notice['notes'] = '\n'.join(notice['warnings'])
        notice['evidence'] = list(title_evidence.values())[:10] + notice['evidence']
        notice.update(requires_review=True, has_explicit_status=False, confidence='low',
                      status='waiting', deadline='', interview_at='', interview_reply_by='',
                      next_action='', date_precision={}, completion=False,
                      interview_cancelled=False, assessment_relative=False,
                      assessment_completion=False)
    return notice


def _interview_date_mentions(text):
    """Bounded raw evidence, even when a date or time zone fails validation."""
    previous = ''
    for raw in text.splitlines():
        line = unicodedata.normalize('NFKC', raw)
        if (_EVENT.search(line) or re.search(r'(?:date|time|日期|时间|時間)\s*[:：]', line, re.I)
                or (not _DEADLINE.search(line) and _EVENT.search(previous))):
            hit = next((m for exp in _DATES if (m := exp.search(line))), None)
            if hit:
                yield line[max(0, hit.start()-30):hit.end()+65]
            else:
                # Date order varies by sender. Treat this as cancellation
                # evidence only; never parse it as a replacement time.
                visible = _mail_scope(line)
                hit = _NON_YEAR_FIRST_SLASH_DATE.search(visible)
                if hit:
                    yield visible[max(0, hit.start()-30):hit.end()+65]
        previous = line.strip()


def _parse_text(text, received_at=None, source_url='', company='', title='', requisition='', *, status_text=None):
    original = _clean(text)
    active = _strip_history(unicodedata.normalize('NFKC', original))
    status_scope = active if status_text is None else _strip_history(status_text)
    received = _utc(received_at)
    warnings = []
    if _clean(received_at) and not received:
        warnings.append('无法识别收件时间，请使用带时区的 ISO 日期时间。')
    status, explicit, confidence = _status(status_scope)
    identity = _identity(active, company, title, requisition)
    # Completion acknowledgments clear the test due date only when confirmed.
    completion = explicit and status == 'waiting' and _completed(active)
    dates, precisions, date_warnings = _date_candidates(active, status, received)
    warnings.extend(date_warnings)
    if not identity['company'] or not (identity['title'] or identity['requisition']):
        warnings.append('公司或岗位标识不完整；请选择已有投递或手动补充，避免误合并。')
    if not explicit:
        warnings.append('未识别到明确的流程状态，请人工确认。')
    cancellation = status == 'interview' and bool(_CANCELLED.search(active))
    # A template may repeat the cancelled appointment in its Date/Time
    # section. Do not treat it as a replacement or clear a different slot.
    cancellation_date_conflict = cancellation and (bool(dates['interview_at'])
        or _MULTIPLE_INTERVIEW_TIMES in date_warnings
        or next(_interview_date_mentions(active), None) is not None)
    offer_date_conflict = status == 'offer' and _MULTIPLE_DEADLINES in date_warnings
    conditional_matches = (list(_CONDITIONAL_REJECTION.finditer(status_scope))
                           if status == 'waiting' and not completion else [])
    conditional_review = bool(conditional_matches)
    if conditional_review:
        warnings.append(_CONDITIONAL_REJECTION_REVIEW)
    if cancellation_date_conflict:
        warnings.append(_CANCELLATION_DATE_REVIEW)
    if cancellation_date_conflict or offer_date_conflict or conditional_review:
        status, explicit, confidence = 'waiting', False, 'low'
        dates = dict.fromkeys(dates, '')
        precisions = {}
    cancelled = cancellation and not cancellation_date_conflict
    if cancelled:
        warnings.append('面试取消不等于流程终止；请联系招聘方核对是否另行安排。')
    # Identical notices pasted twice remain idempotent. Detect a resend of an
    # equal relative-date template as distinct only if the resolved date differs.
    relative_key = (dates.get('deadline') or dates.get('interview_reply_by')) if _RELATIVE.search(active) else ''
    fp = sha256(json.dumps([_norm(active), _norm(identity['company']), _norm(identity['title']),
                            _qid(identity['requisition']), relative_key], ensure_ascii=False).encode('utf-8')).hexdigest()
    evidence = []
    if conditional_review:
        for match in conditional_matches[:3]:
            quote = ' '.join(_mail_scope(match.group(0)).split())
            evidence.append({'source': '粘贴通知当前正文', 'field': '条件性结果',
                             'value': quote, 'quote': quote})
    if original:
        evidence.append({'source': '粘贴通知当前正文', 'field': 'text',
                         'value': '', 'quote': _mail_scope(original)[:800]})
    return {**identity, **dates, 'status': status, 'next_action': ('确认是否还有下一轮安排' if completion else '向招聘方确认是否重新安排面试' if cancelled else STATUS_ACTION[status]) if explicit else '',
            'evidence': evidence,
            'confidence': confidence, 'has_explicit_status': explicit, 'completion': completion,
            **({'requires_review': True} if cancellation_date_conflict or offer_date_conflict or conditional_review else {}),
            'interview_cancelled': cancelled,
            'rescheduled': bool(re.search(r'reschedul|改期|重新安排',active,re.I)),
            'sent_precision': 'date' if len(_clean(received_at))==10 else 'exact' if received else 'unknown',
            'date_precision': precisions, 'notes': '\n'.join(warnings), 'warnings': warnings,
            'received_at': received.astimezone(HKT).isoformat(timespec='seconds') if received else '',
            'source_url': _clean(source_url), 'fingerprint': fp}


class _EmailHTML(HTMLParser):
    """Text only: attributes/URLs are never fetched, rendered, or used as IDs."""
    BLOCK = {'br', 'p', 'div', 'li', 'tr', 'h1', 'h2', 'h3', 'section', 'article'}
    VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'}
    IGNORE = {'script', 'style', 'head', 'template', 'noscript', 'iframe', 'svg', 'object', 'blockquote', 'a'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.status_parts = []
        self.stack = []

    def _append(self, text):
        self.parts.append(text)
        self.status_parts.append(text)

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        hidden = ('hidden' in attr or str(attr.get('aria-hidden', '')).lower() == 'true'
                  or re.search(r'display\s*:\s*none|visibility\s*:\s*hidden', attr.get('style') or '', re.I)
                  or re.search(r'gmail_quote|yahoo_quoted', attr.get('class') or '', re.I))
        skip = bool(self.stack and self.stack[-1][1]) or tag in self.IGNORE or bool(hidden)
        if skip and not (self.stack and self.stack[-1][1]) and (tag == 'blockquote' or
                re.search(r'gmail_quote|yahoo_quoted', attr.get('class') or '', re.I)):
            self.status_parts.append('\n\n')
        if not skip and tag in self.BLOCK:
            self._append('\n')
        if not skip and tag in {'td', 'th'}:
            self._append(' ')
        if tag not in self.VOID:
            self.stack.append((tag, skip))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        # Recover from malformed HTML conservatively, without executing anything.
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break
        if not (self.stack and self.stack[-1][1]) and tag in self.BLOCK:
            self._append('\n')
        if tag in {'td', 'th'}:
            self._append(' ')

    def handle_data(self, data):
        if not (self.stack and self.stack[-1][1]):
            self._append(re.sub(r'[\t\r\n ]+', ' ', data))


def _mail_scope(text, *, keep_boundaries=False):
    """Only the current decision body; optionally retain status-only boundaries."""
    text = unicodedata.normalize('NFKC', str(text))
    lines = []
    for line in text.splitlines():
        if re.search(r'(?i)(?:recommended|suggested) (?:jobs|roles|positions|opportunities|vacancies)|other (?:jobs|roles|opportunities)|'
                     r'you (?:may|might) (?:also )?(?:like|be interested|consider)|similar (?:jobs|roles)|'
                     r'推荐职位|推荐岗位|推薦職位|其他职位|其他岗位|其他職位|unsubscribe|取消订阅|取消訂閱|'
                     r'--+\s*(?:original message|forwarded message|转发邮件|轉寄郵件|原始邮件|原始郵件)|^On .+ wrote:|^在.+写道', line):
            break
        if line.lstrip().startswith('>'):
            if keep_boundaries:
                lines.append('')
            continue
        # URL text and tracking parameters cannot supply identity or evidence.
        line = re.sub(r'(?:https?://|www\.)[^\s<>]+', ' [链接已省略] ', line, flags=re.I)
        line = re.sub(r'(?i)\b(?:utm_[a-z_]+|gclid|fbclid|gh_src|tracking_id|token)=[^\s<>]+', '[跟踪参数已省略]', line)
        lines.append(line.strip())
    return '\n'.join(lines).strip() if keep_boundaries else '\n'.join(line for line in lines if line)


_MAIL_LABELS = {
    'company': r'company|employer|organization|organisation|公司名称|公司名稱|公司|雇主',
    'title': r'job title|position|role|申请岗位|申請崗位|岗位名称|崗位名稱|岗位|崗位|职位|職位',
    'requisition': r'requisition(?:\s*(?:id|number|no\.?))?|job\s*(?:id|reference|no\.?)|vacancy\s*(?:id|number)|岗位编号|崗位編號|职位编号|職位編號|招聘编号|招聘編號',
}


def _wrapped_role_is_status(line):
    """Don't discard a role just because it contains an assessment keyword."""
    status, explicit, _ = _status(line)
    if status != 'assessment':
        return explicit
    # A keyword such as 网测 also occurs inside 物联网测试实习生. Only
    # suppress bare test headings and messages with an actual status cue.
    return bool(re.fullmatch(
        r'(?:(?:online|coding) (?:assessment|test|challenge)|hackerrank|codility|'
        r'网测|網測|笔试|筆試|在线测评|在線測評)[.!。！:：]?', line, re.I)
        or re.search(
            r'\b(?:invitation|invited|deadline|due|reopened|extension|complete|please|'
            r'instructions|reminder|scheduled|expires?|take|within|by|your|you|is|was)\b|'
            r'邀请|邀請|通知|截止|提醒|请|請|完成|延期|安排|时间|時間', line, re.I))


def _pasted_title_hits(text):
    """Explicit role fields in the active body, preserving real boundaries.

    A pasted form can wrap its label, delimiter or value onto the next line.
    Only consume adjacent nonblank lines; _mail_scope preserves omitted
    quotes as blanks. Links are redacted before parsing, but the surrounding
    role text is still useful identity evidence.
    """
    label = r'(?:' + _MAIL_LABELS['title'] + r'|job)'
    complete = re.compile(label, re.I)
    field = re.compile(label + r'[ \t]*[:：#][ \t]*(.*)', re.I)
    other_field = re.compile(r'^(?:' + '|'.join(_MAIL_LABELS.values())
        + r'|job|assessment id|test id|date(?:\s*/\s*time)?|time|subject|from|to)\s*[:：#]', re.I)
    markers = re.compile(r'\[(?:链接已省略|跟踪参数已省略)\]')
    lines = text.splitlines()
    index = 0
    hits = []
    while index < len(lines):
        line = lines[index].strip()
        quote = line
        next_line = lines[index + 1].strip() if index + 1 < len(lines) else ''
        # Copying a two-word heading can split "Job Title" itself.
        if line.casefold() == 'job' and re.match(r'^title(?=$|[ \t:：#])', next_line, re.I):
            quote += '\n' + next_line
            line += ' ' + next_line
            index += 1
        if (complete.fullmatch(line) and index + 1 < len(lines)
                and re.match(r'^[:：#]', lines[index + 1])):
            index += 1
            quote += '\n' + lines[index]
            line += lines[index]
        match = field.fullmatch(line)
        if match:
            raw_value = match[1].strip()
            if not raw_value and index + 1 < len(lines):
                candidate = lines[index + 1].strip()
                # An empty role heading can't turn the next structured
                # field or an actual status sentence into a job title.
                if (candidate and not other_field.match(candidate)
                        and not complete.fullmatch(candidate)
                        and not _wrapped_role_is_status(candidate)):
                    raw_value = candidate
                    quote += '\n' + candidate
            value = ' '.join(markers.sub(' ', raw_value).split())
            if value and len(value) <= 150:
                hits.append((value, quote))
        index += 1
    return hits


def _pasted_requisition_hits(text):
    """Recognize explicit fields once for selection and review.

    Numeric labels may be separated from their value by one line break, but
    not by a blank paragraph or an omitted quote. Only a complete adjacent
    numeric token (or delimited structured ID) is joined, not prose.
    """
    # Restore explicit compound labels broken by copy/paste, e.g.
    # "Requisition\nNumber: 12345". Only join a known prefix and an exact
    # allowed adjacent suffix; blank/omitted quote lines and redacted
    # links remain in place. Keep the original two lines for evidence.
    split_labels = {
        'requisition': r'id|number|no\.?',
        'job': r'id|reference|no\.?',
        'vacancy': r'id|number',
    }
    source_lines = text.splitlines()
    lines, quotes = [], []
    index = 0
    while index < len(source_lines):
        line = source_lines[index].strip()
        tail = split_labels.get(line.casefold())
        following = source_lines[index + 1].strip() if index + 1 < len(source_lines) else ''
        if tail and re.match(r'^(?:' + tail + r')(?=$|[ \t:#：])', following, re.I):
            lines.append(line + ' ' + following)
            quotes.append(line + '\n' + following)
            index += 2
        else:
            lines.append(line)
            quotes.append(line)
            index += 1
    label = _MAIL_LABELS['requisition']
    complete_label = re.compile(r'^(?:' + label + r')$', re.I)
    # The colon/hash can also wrap to the next line. Do not reassemble
    # across a blank line, and do not interpret a free-standing separator
    # unless it immediately follows a recognized complete label.
    folded, folded_quotes = [], []
    index = 0
    while index < len(lines):
        if (complete_label.fullmatch(lines[index]) and index + 1 < len(lines)
                and re.match(r'^[:#：]', lines[index + 1])):
            folded.append(lines[index] + lines[index + 1])
            folded_quotes.append(quotes[index] + '\n' + quotes[index + 1])
            index += 2
        else:
            folded.append(lines[index])
            folded_quotes.append(quotes[index])
            index += 1
    lines, quotes = folded, folded_quotes
    hits = []
    inline = re.compile(r'^(?:' + label + r')[ \t]*[:#：][ \t]*(.{1,150})$', re.I)
    wrapped = re.compile(r'^(?:' + _LABELLED_NUMERIC_REQUISITION + r')[ \t]*$', re.I)
    wrapped_explicit = re.compile(r'^(?:' + label + r')[ \t]*[:#：]$', re.I)
    # An explicit delimiter also permits an opaque structured alphanumeric
    # ID, as before; do not join arbitrary prose after an empty label.
    opaque_id = re.compile(r'(?=[A-Za-z0-9_-]*[0-9_-])[A-Za-z0-9][A-Za-z0-9_-]{0,149}')
    numeric = re.compile(r'(' + _NUMERIC_REQUISITION_VALUE + r')[.。]?', re.I)
    # Retain the old same-line numeric fallback for a labelled number in
    # prose, but never let it cross lines or ignore a conflicting occurrence.
    labelled_numeric = re.compile(r'\b' + _LABELLED_NUMERIC_REQUISITION +
        r'[ \t]*[:#：]?[ \t]*(' + _NUMERIC_REQUISITION_VALUE + r')\b', re.I)
    for index, line in enumerate(lines):
        line = line.strip()
        if not line:
            continue
        explicit = inline.fullmatch(line)
        if explicit:
            value = explicit[1].strip()
            if value and '[链接已省略]' not in value and '[跟踪参数已省略]' not in value:
                match = numeric.fullmatch(value)
                hits.append((match[1] if match else value, quotes[index]))
            continue
        explicit_wrap = wrapped_explicit.fullmatch(line)
        if (explicit_wrap or wrapped.fullmatch(line)) and index + 1 < len(lines):
            value = lines[index + 1].strip()
            match = numeric.fullmatch(value)
            if match or (explicit_wrap and opaque_id.fullmatch(value)):
                hits.append((match[1] if match else value, quotes[index] + '\n' + value))
            continue
        for match in labelled_numeric.finditer(line):
            hits.append((match[1], quotes[index] if quotes[index] != line else match[0]))
    return hits


def _mail_identity(text, *, pasted=False, identity_text=None):
    fields, evidence, conflicts = {}, [], []
    for field, label in _MAIL_LABELS.items():
        hits = [(m[1].strip(), m[0].strip()) for m in re.finditer(
            r'^\s*(?:' + label + r')\s*[:：#]\s*([^\n]{1,150})$', text, re.I | re.M)]
        if pasted and field == 'requisition':
            hits = _pasted_requisition_hits(identity_text if identity_text is not None else text)
        if pasted and field == 'title':
            hits = _pasted_title_hits(identity_text if identity_text is not None else text)
        # A narrative title must explicitly describe this application, not a bare ID.
        if not hits and field == 'title':
            narrative_text = identity_text if pasted and identity_text is not None else text
            for m in re.finditer(r'(?:your application for (?:the )?(?:(?:position|role) of )?|'
                                 r'position of |role of |applied for (?:the position of )?)'
                                 r'([^\n.!。;；]{3,100})', narrative_text, re.I):
                value = re.split(r'\s+(?:at|has been|was|is)\s+|[,，]', m[1], maxsplit=1, flags=re.I)[0].strip()
                hits.append((value, m[0]))
        if not hits and field == 'company':
            inferred = _identity(text, '', '', '')['company']
            if inferred:
                hits.append((inferred, next((line for line in text.splitlines() if inferred in line), inferred)))
        # ID must be an explicit field in the current body, never bare JR-... text.
        hits = [(v, q) for v, q in hits if '[链接已省略]' not in v]
        unique = {_norm(v): v for v, _ in hits}
        fields[field] = next(iter(unique.values())) if len(unique) == 1 else ''
        if len(unique) > 1:
            conflicts.append('正文包含多个不同的' + {'company': '公司', 'title': '岗位', 'requisition': '岗位编号'}[field])
        evidence.extend({'field': field, 'value': v, 'quote': q[:250]} for v, q in hits)
    return fields, evidence, conflicts


_UNSENT_MAIL_WARNING = '这封邮件标记为未发送，不能作为招聘方通知导入。请选择招聘方实际发来的邮件。'
_DELIVERY_REPORT_WARNING = '这是邮件系统的投递状态报告（例如退信），不是招聘方的申请结果。请核对对应岗位，仅留存历史，不变更投递流程或日程。'


def parse_eml(raw: bytes):
    """Decode BOTH plain/HTML alternatives locally; attachments are not evidence."""
    if not isinstance(raw, bytes) or not raw:
        raise ValueError('请选择一个非空的 .eml 文件。')
    if len(raw) > 5_000_000:
        raise ValueError('.eml 文件不能超过 5 MB。')
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    subject = _mail_scope(_clean(msg.get('Subject', '')))
    sender = _clean(msg.get('From', ''))
    if not any((subject, sender, msg.get('Date'), msg.get('MIME-Version'))):
        raise ValueError('文件不含可识别的邮件头；可以改用粘贴文本。')
    date_header = msg.get('Date', '')
    header_time = getattr(date_header, 'datetime', None)
    anchor = header_time if header_time and header_time.tzinfo is not None else None
    bodies = []
    for kind in ('plain', 'html'):
        body = msg.get_body(preferencelist=(kind,))
        if body is None or body.get_content_disposition() == 'attachment':
            continue
        try:
            contents = body.get_content()
        except (LookupError, UnicodeError):
            contents = (body.get_payload(decode=True) or b'').decode('utf-8', errors='replace')
        status_source = contents
        if kind == 'html':
            parser = _EmailHTML()
            parser.feed(contents)
            parser.close()
            contents = ''.join(parser.parts)
            status_source = ''.join(parser.status_parts)
        status_text = _mail_scope(status_source, keep_boundaries=True)
        contents = _mail_scope(contents)
        if max(len(contents), len(status_text)) > 150000:
            raise ValueError('邮件正文过长，请截取当前通知正文后粘贴。')
        if contents:
            bodies.append({'source': 'HTML 正文' if kind == 'html' else '纯文本正文',
                           'text': contents, 'status_text': status_text})
    # Compatibility text is only for display/legacy callers; reconciliation uses bodies.
    richest = max(bodies, key=lambda b: (sum(bool(v) for v in _mail_identity(b['text'])[0].values()),
                                        _status(b.get('status_text', b['text']))[1], len(b['text'])), default={'text': ''})
    text = '\n'.join(filter(None, [subject, richest['text']]))
    # Only the top-level MIME report envelope is authoritative here. An
    # attached original/bounce in an ordinary employer message is not a report.
    report_type = str(msg.get_param('report-type', header='content-type') or '').lower()
    delivery_report = msg.get_content_type() == 'multipart/report' and report_type in ('delivery-status', 'global-delivery-status')
    # The original message identity must not depend on a shared template or
    # on the company, requisition or date supplied during preview. Treat a
    # single well-formed Message-ID as an opaque identifier; without it we
    # can only establish identity for the exact uploaded bytes.
    ids = msg.get_all('Message-ID', [])
    message_id = _clean(ids[0]) if ids else ''
    valid_id = (len(ids) == 1 and not getattr(ids[0], 'defects', ()) and
                re.fullmatch(r'<[^<>@\s]+@[^<>@\s]+>', message_id))
    identity = b'message-id:' + message_id.encode('utf-8') if valid_id else b'file:' + raw
    original_fingerprint = sha256(b'eml-v2:' + identity).hexdigest()
    return {'text': text, 'bodies': bodies,
            'received_at': anchor.astimezone(HKT).isoformat(timespec='seconds') if anchor else '',
            'subject': subject, 'sender': sender, 'message_id': message_id,
            'original_fingerprint': original_fingerprint,
            'unsent': any(str(value).strip() == '1' for value in msg.get_all('X-Unsent', [])),
            'delivery_report': report_type if delivery_report else ''}


def _plain_delivery_failure(parts):
    """Require corroborating diagnostic fields in the scoped current body.

    Sender/subject and the word "unsuccessful" alone do not establish a
    delivery failure. A quoted history or attached message is not evidence.
    """
    for part in parts:
        if part['source'] != '纯文本正文':
            continue
        text = part['text']
        recipient = re.search(r'^Final-Recipient:[ \t]*rfc822;[ \t]*[^\s;]+@[^\s;]+$', text, re.I | re.M)
        action = re.search(r'^Action:[ \t]*failed$', text, re.I | re.M)
        status = re.search(r'^Status:[ \t]*5\.\d{1,3}\.\d{1,3}$', text, re.I | re.M)
        failure = re.search(
            r'^(?:Delivery was unsuccessful|Mail delivery failed|Delivery failed|'
            r'Delivery to the following recipients failed|Delivery has failed to these recipients or groups|'
            r"Your message (?:was not|wasn't) delivered)[.!:]?$", text, re.I | re.M)
        if recipient and action and status and failure:
            return {'source': part['source'], 'field': '投递状态报告',
                    'value': '纯文本退信诊断',
                    'quote': '；'.join(m[0][:150] for m in (failure, recipient, action, status))}
    return None


def parse_eml_notice(mail, received_at=None, source_url='', company='', title='', requisition=''):
    """Conservative MIME reconciliation with quoted, inert, scoped evidence."""
    parts = ([{'source': '邮件主题', 'text': mail['subject']}] if mail.get('subject') else []) + mail.get('bodies', [])
    unsent = mail.get('unsent', False)
    report = mail.get('delivery_report', '')
    diagnostic = None if report else _plain_delivery_failure(parts)
    reasons = tuple(w for condition, w in ((unsent, _UNSENT_MAIL_WARNING),
                    (report or diagnostic, _DELIVERY_REPORT_WARNING)) if condition)
    notice = _parse_notice_parts(parts, received_at or mail.get('received_at'), source_url, company, title, requisition,
                                 review_reasons=reasons)
    if report or diagnostic:
        # Body wording describes mail delivery, not the hiring stage. Do not
        # offer contradictory status/assessment/date evidence or task controls.
        notice.update(assessment_relative=False, assessment_id='', assessment_completion=False, rescheduled=False)
        notice['evidence'] = [diagnostic or {'source':'邮件 MIME 头','field':'投递状态报告',
                               'value':report,'quote':'multipart/report; report-type='+report}] + [
            e for e in notice['evidence'] if e['field'] in ('company', 'title', 'requisition')]
    notice.update(is_eml=True, unsent=unsent, delivery_report=bool(report or diagnostic))
    if mail.get('original_fingerprint'):
        # Preserve both previous content-only formats for cautious lookup of
        # existing histories; do not rewrite old rows that lack Message-ID.
        notice['eml_legacy_fingerprint'] = notice['fingerprint']
        notice['fingerprint'] = mail['original_fingerprint']
    return notice


def _parse_notice_parts(parts, received_at, source_url, company, title, requisition, legacy_fingerprint=None, *, review_reasons=()):
    evidence, reasons, candidates = [], list(review_reasons), []
    identities = {k: {} for k in _MAIL_LABELS}
    states = set()
    conditional_evidence = []
    for part in parts:
        text = part['text']
        identity, quotes, conflicts = _mail_identity(
            text, pasted=legacy_fingerprint is not None, identity_text=part.get('status_text'))
        reasons.extend(conflicts)
        evidence.extend({**q, 'source': part['source']} for q in quotes)
        for key, value in identity.items():
            if value:
                identities[key][_norm(value)] = value
        status_text = part.get('status_text', text)
        parsed = _parse_text(text, received_at=received_at, status_text=status_text)
        if _CANCELLATION_DATE_REVIEW in parsed['warnings']:
            reasons.append(_CANCELLATION_DATE_REVIEW)
        candidates.append(parsed)
        # Check sentences independently so one MIME representation cannot silently
        # win by the parser's status precedence. Generic footer has no status.
        # Recognize a soft wrap only inside the prospective warning. Keep
        # the original quote (including a wrapped deadline), then mask that
        # span before the existing independent status-evidence scan. Do not
        # join unrelated body paragraphs or MIME parts.
        def mask_conditional(match):
            start = status_text.rfind('\n', 0, match.start()) + 1
            if re.match(r'^\s*(?:' + '|'.join(_MAIL_LABELS.values()) + r')\s*[:：#]', status_text[start:match.start()], re.I):
                return match.group(0)
            raw_quote = match.group(0).strip()
            # Render a soft-wrapped sentence as one line in preview/history,
            # retaining every word of the original conditional evidence.
            quote = ' '.join(raw_quote.split())
            conditional_evidence.append({'source': part['source'], 'field': '条件性结果',
                'value': quote, 'quote': quote})
            return '\n' * raw_quote.count('\n') or ' '
        status_text = _CONDITIONAL_REJECTION.sub(mask_conditional, status_text)
        for line in re.split(r'\n|(?<=[.!。])\s+', status_text):
            if re.match(r'^\s*(?:' + '|'.join(_MAIL_LABELS.values()) + r')\s*[:：#]', line, re.I):
                continue
            status, explicit, _ = _status(line)
            if explicit:
                states.add(status)
                evidence.append({'source': part['source'], 'field': 'status', 'value': status, 'quote': line[:250]})
    identity = {}
    for key, values in identities.items():
        if len(values) > 1:
            reasons.append('邮件各部分的' + {'company': '公司', 'title': '岗位', 'requisition': '岗位编号'}[key] + '不一致')
        identity[key] = next(iter(values.values())) if len(values) == 1 else ''
    for key, value in [('company', company), ('title', title), ('requisition', requisition)]:
        if _clean(value):
            # User-supplied context is visible evidence, never an implicit sender guess.
            value = _mail_scope(value).replace('\n', ' ')[:150]
            evidence.append({'source': '手动提供', 'field': key, 'value': value, 'quote': value})
            if identities[key] and _norm(value) not in identities[key]:
                reasons.append('手动提供的身份与邮件正文不一致')
            identity[key] = value
    if any(p.get('interview_cancelled') for p in candidates) and any(p['has_explicit_status'] and p['status']=='interview' and not p.get('interview_cancelled') for p in candidates):
        reasons.append('邮件各部分对面试取消或确认的描述冲突')
    if len(states) > 1:
        reasons.append('邮件主题或 MIME 正文状态冲突，请逐项核对原通知')
    if not identity['company'] or not (identity['title'] or identity['requisition']):
        reasons.append('仅有雇主或岗位身份不完整，不能建议关联')
    title_value = identity['title']
    if not identity['requisition'] and (re.fullmatch(r'[A-Z]{2,8}(?:\s+(?i:intern|graduate|trainee))?', title_value)
            or _norm(title_value) in {'intern', 'trainee', 'graduate', '实习生', '校招生'}
            or re.search(r'\sor\s|[/／]|或', title_value, re.I)):
        reasons.append('岗位名称为缩写、泛称或多个可能岗位，请人工确认')
    if conditional_evidence and states <= {'waiting'}:
        # A mere receipt plus a future risk must not be labelled as a
        # completed rejection or as a routine wait; keep the original words
        # (including a material deadline) available for review and history.
        reasons.append(_CONDITIONAL_REJECTION_REVIEW)
        evidence[:0] = conditional_evidence[:3]
    if not states:
        reasons.append('未识别到明确状态，请人工确认')
    status = next(iter(states)) if len(states) == 1 else 'waiting'
    chosen = next((p for p in candidates if p['has_explicit_status'] and p['status'] == status), None)
    notice = dict(chosen or _parse_text('', received_at=received_at))
    notice['date_precision'] = dict(notice['date_precision'])
    # Never borrow a date from the alternative silently when it disagrees.
    if status == 'interview':
        for part, candidate in zip(parts, candidates):
            if candidate['status'] != 'interview':
                dates, precision, warnings = _date_candidates(part['text'], status, _utc(received_at))
                candidate.update(dates, date_precision=precision)
                candidate['warnings'].extend(warnings)
    if status == 'offer':
        # A subject can supply the Offer context. Recheck only parts with an
        # acceptance cue, but compare it with their ordinary deadlines too.
        for part, candidate in zip(parts, candidates):
            if candidate['has_explicit_status']:
                continue
            active = _strip_history(unicodedata.normalize('NFKC', part['text']))
            received = _utc(received_at)
            acceptance, _, warnings = _date_candidates(active, status, received, offer_accept_only=True)
            if not acceptance['deadline'] and not warnings:
                continue
            dates, precision, all_warnings = _date_candidates(active, status, received)
            candidate['warnings'].extend(warnings + all_warnings)
            if acceptance['deadline'] and dates['deadline'] and acceptance['deadline'] != dates['deadline']:
                candidate['warnings'].append(_MULTIPLE_DEADLINES)
            candidate['deadline'] = dates['deadline']
            candidate['date_precision']['deadline'] = precision['deadline']
        if any(_MULTIPLE_DEADLINES in p['warnings'] for p in candidates):
            reasons.append(_MULTIPLE_DEADLINES)
    for field in ('deadline', 'interview_at', 'interview_reply_by'):
        vals = {p[field] for p in candidates if p[field]}
        if field == 'interview_at' and any(_MULTIPLE_INTERVIEW_TIMES in p['warnings'] for p in candidates):
            notice[field] = ''
            notice['date_precision'][field] = 'unknown'
        elif len(vals) > 1:
            reasons.append('邮件各部分的日期不一致，请人工核对')
        elif len(vals) == 1:
            value = next(iter(vals)); notice[field] = value
            notice['date_precision'][field] = next(p['date_precision'][field] for p in candidates if p[field] == value)
    if any(p['interview_cancelled'] for p in candidates) and (notice['interview_at']
            or any(next(_interview_date_mentions(p['text']), None) for p in parts)):
        reasons.append(_CANCELLATION_DATE_REVIEW)
    assessment_relative = 'assessment' in states and any(_RELATIVE.search(p['text']) for p in parts)
    assessment_ids = {}
    for part in parts:
        for line in part['text'].splitlines():
            hit=re.fullmatch(r'\s*(?:Assessment ID|Test ID|测评编号|測評編號|测试编号)\s*[:：]\s*([A-Za-z0-9_-]{2,80})\s*',line,re.I)
            if hit:
                assessment_ids[_norm(hit[1])]=hit[1]
                evidence.append({'source':part['source'],'field':'assessment_id','value':hit[1],'quote':line[:180]})
    assessment_id=next(iter(assessment_ids.values())) if len(assessment_ids)==1 else ''
    if assessment_relative and (not assessment_id or not notice.get('received_at') or notice.get('sent_precision')!='exact'):
        reasons.append('测评相对期限缺少唯一测评编号或可信发送时间，须复核；不自动更新截止估计')
    notice.update(assessment_relative=assessment_relative,assessment_id=assessment_id,
        assessment_completion=any(p.get('completion') for p in candidates))
    if assessment_relative:
        evidence.append({'source':'发送时间与正文相对期限','field':'deadline','value':notice.get('deadline',''),
            'quote':'发送 '+str(notice.get('received_at') or '未知')+'；推算截止 '+str(notice.get('deadline') or '未知')+'（估算，非精确截止）'})
    reasons = list(dict.fromkeys(reasons))
    if _CANCELLATION_DATE_REVIEW in reasons:
        # Dates are intentionally not suggested as updates, but keep bounded
        # excerpts so the user can tell which date needs verification.
        dates_to_review = []
        for part in parts:
            for quote in _interview_date_mentions(part['text']):
                dates_to_review.append({'source':part['source'],'field':'日期待核对','value':quote,
                    'quote':quote})
                if len(dates_to_review) >= 3:
                    break
            if len(dates_to_review) >= 3:
                break
        evidence[:0] = dates_to_review[:3]
    notice.update(identity)
    unique_evidence={}
    for item in evidence:
        unique_evidence.setdefault((item['source'],item['field'],_norm(item['value'])),item)
    evidence=sorted(unique_evidence.values(),key=lambda e:e['field']!='status')
    notice.update(requires_review=bool(reasons), evidence=evidence[:40], source_url=_clean(source_url))
    notice['status'] = status
    notice['has_explicit_status'] = len(states) == 1 and not reasons
    notice['confidence'] = 'low' if reasons else 'high'
    notice['warnings'] = list(dict.fromkeys(reasons + [w for p in candidates for w in p['warnings'] if '岗位标识不完整' not in w and '未识别到明确的流程状态' not in w]))
    notice['notes'] = '\n'.join(notice['warnings'])
    if reasons:
        notice.update(status='waiting', deadline='', interview_at='', interview_reply_by='', next_action='', completion=False, interview_cancelled=False)
        notice['date_precision'] = {}
    # Keep the legacy fingerprint input exactly compatible with old
    # content-only records; status layout is new parsing metadata only.
    fingerprint_parts = [{'source': p['source'], 'text': p['text']} for p in parts]
    notice['legacy_fingerprint'] = legacy_fingerprint or sha256(json.dumps([fingerprint_parts, identity, notice.get('deadline') or notice.get('interview_reply_by')], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    notice['fingerprint'] = sha256(json.dumps([notice['legacy_fingerprint'],notice.get('received_at','')]).encode()).hexdigest()
    return notice


def application_chronology(notice, application):
    """Compare sent time to user-entered submission only; never creation/event time."""
    raw=application.get('submitted_at','')
    sent=_utc(notice.get('received_at'))
    submitted=_utc(raw)
    if not sent or not submitted or notice.get('sent_precision') in ('date','unknown'):
        return 'unknown'
    if len(str(raw))==10:
        # A day denotes an interval in Hong Kong, not midnight precision.
        end=submitted+timedelta(days=1)
        return 'conflict' if sent<submitted else 'unknown' if sent<end else 'ok'
    return 'conflict' if sent<submitted else 'ok'


def match_application(notice, applications):
    """Exact company plus exact requisition preferred; never match on sender."""
    if notice.get('requires_review'):
        return {'match_id': None, 'matches': [], 'ambiguous': True, 'reason': '邮件证据需复核，不预选投递记录'}
    company, title, req = (_norm(notice.get('company')), _norm(notice.get('title')), _qid(notice.get('requisition')))
    if not company or not (title or req):
        return {'match_id': None, 'matches': [], 'ambiguous': False, 'reason': '缺少公司或岗位标识'}
    same_company = [a for a in applications if _norm(a.get('company')) == company]
    exact = [a for a in same_company if req and _qid(a.get('requisition')) == req]
    verify_history = notice.get('is_eml') or notice.get('assessment_completion')
    if exact and title and any(_norm(a.get('title')) != title for a in exact):
        return {'match_id': None, 'matches': [], 'ambiguous': True, 'reason': '通知编号与台账岗位名称冲突，必须人工复核', 'identity_conflict': True}
    reason = '公司与岗位编号一致'
    if not exact and title:
        titled = [a for a in same_company if _norm(a.get('title')) == title]
        can_backfill = len(titled) == 1 and not _qid(titled[0].get('requisition'))
        exact = titled if not req or can_backfill else []
        reason = '公司与岗位名称唯一一致'
    if verify_history and exact:
        checks=[application_chronology(notice,a) for a in exact]
        eligible=[a for a,check in zip(exact,checks) if check=='ok']
        if len(eligible)!=len(exact):
            return {'match_id':None,'matches':[a.get('id') for a in exact], 'ambiguous':True,
                    'reason':'邮件发送早于实际投递，或发送/投递时间缺失及精度不足；保留候选供人工复核，不预选'}
    matches = [a.get('id') for a in exact]
    return {'match_id': matches[0] if len(matches) == 1 else None,
            'matches': matches, 'ambiguous': len(matches) > 1,
            'reason': reason if len(matches) == 1 else '找到多条历史记录，必须人工选择' if matches else '无足够一致的已有记录'}


def retained_interview_reply_deadline(notice, application):
    """Return the previously recorded deadline only for an applicable new slot."""
    old = application or {}
    prior_slot, new_slot = _utc(old.get('interview_at')), _utc(notice.get('interview_at'))
    if (old.get('status') != 'interview' or not old.get('interview_reply_by')
            or notice.get('status') != 'interview' or not notice.get('has_explicit_status')
            or notice.get('requires_review') or notice.get('interview_cancelled')
            or notice.get('interview_reply_by') or not prior_slot or not new_slot
            or prior_slot == new_slot or (notice.get('is_eml') and application_chronology(notice, old) != 'ok')
            or not apply_notice(notice, old)['update_applied']):
        return ''
    return old['interview_reply_by']


def apply_notice(notice, application_or_none):
    """Reconcile a confirmed notice without losing history or regressing state."""
    out = dict(application_or_none or {})
    if notice.get('review_only'):
        return {**out, 'update_applied': False, 'warnings': ['已复核但未选择新状态，仅记录历史，不变更投递。']}
    warnings = []
    if notice.get('fingerprint') and out.get('last_notice_fingerprint') == notice['fingerprint']:
        return {**out, 'update_applied': False, 'warnings': ['这条通知已处理。']}
    prev_time, new_time = _utc(out.get('last_notice_at')), _utc(notice.get('received_at'))
    if prev_time and new_time and new_time < prev_time:
        return {**out, 'update_applied': False, 'warnings': ['这条通知早于已处理的通知，只记录历史。']}
    prior_slot, incoming_slot = _utc(out.get('interview_at')), _utc(notice.get('interview_at'))
    if prior_slot and incoming_slot and incoming_slot<prior_slot and not notice.get('rescheduled'):
        return {**out,'update_applied':False,'warnings':['通知提到更早的面试安排且没有明确改期证据，仅记录历史，请人工核对。']}
    old_status = out.get('status') or 'saved'
    new_status = notice.get('status') if notice.get('has_explicit_status', True) else ''
    if not out:
        out['status'] = 'waiting'
    if prev_time and not new_time and old_status in ('assessment', 'interview', 'offer', 'closed'):
        return {**out, 'update_applied': False, 'warnings': ['缺少收件时间，不能覆盖较新的流程记录；请核对后在投递台账手动修改。']}
    # A test-completion receipt may transition the test to waiting, but must
    # not erase a later interview/offer. Closed is terminal; use manual edit
    # to explicitly reopen a confirmed closed application.
    completion_after_assessment = notice.get('completion') and old_status == 'assessment'
    if new_status and not completion_after_assessment and PHASE.get(new_status, -1) < PHASE.get(old_status, 0):
        return {**out, 'update_applied': False, 'warnings': ['通知状态早于当前流程，只记录历史。']}
    # Do not interpret a newer but date-less notification as confirmation of
    # any previously unknown schedule. Do not erase manually entered identity.
    for key in ('company', 'title', 'requisition'):
        if notice.get(key) and not out.get(key):
            out[key] = notice[key]
    precision = dict(out.get('date_precision') or {})
    if new_status in PHASE:
        if new_status != old_status:
            if old_status == 'assessment' or new_status in ('offer', 'closed'):
                out['deadline'] = ''
                precision.pop('deadline', None)
            if new_status in ('offer', 'closed'):
                out['interview_at'] = ''
                precision.pop('interview_at', None)
        out['status'] = new_status
        if notice.get('next_action') or new_status == 'closed':
            out['next_action'] = notice.get('next_action', '')
    if new_status not in ('closed',) and not completion_after_assessment:
        for key in ('deadline', 'interview_at', 'interview_reply_by'):
            if notice.get(key):
                out[key] = notice[key]
                precision[key] = (notice.get('date_precision') or {}).get(key, 'unknown')
    elif completion_after_assessment:
        out['deadline'] = ''
        precision.pop('deadline', None)
    if new_status == 'interview' and notice.get('interview_cancelled'):
        out['interview_at'] = ''
        precision.pop('interview_at', None)
        out['interview_reply_by'] = ''
        precision.pop('interview_reply_by', None)
    out['date_precision'] = precision
    if notice.get('source_url'):
        out['source_url'] = notice['source_url']
    if new_time and (new_status or any(notice.get(k) for k in ('deadline','interview_at','interview_reply_by'))):
        out['last_notice_at'] = new_time.astimezone(HKT).isoformat(timespec='seconds')
    if notice.get('fingerprint'):
        out['last_notice_fingerprint'] = notice['fingerprint']
    return {**out, 'update_applied': True, 'warnings': warnings}
