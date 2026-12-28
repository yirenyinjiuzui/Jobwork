"""Read an explicitly configured, upstream-owned application queue.

This projection never creates a catalogue, changes the source or records an
application. The adapter is responsible for publishing truthful, current
status and immutable identity tokens from its own original ledger.
"""
import hashlib
import json
import re
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit

MAX_BYTES = 2 * 1024 * 1024
MAX_ROLES = 10000


def clean_text(value):
    return value if (isinstance(value, str) and 0 < len(value) <= 255
                     and value == value.strip() and value.isprintable()) else ''


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON key')
        result[key] = value
    return result


def reject_json_constant(value):
    # Python accepts NaN/Infinity by default, unlike valid JSON. A corrupt
    # upstream snapshot must not authorize an old application handoff.
    raise ValueError("nonstandard JSON constant")


# A deliberately narrow single-address format. Ambiguous addresses, display
# names and address lists require verification by the upstream adapter.
_MAILBOX = re.compile(r"[A-Za-z0-9_+%'-]+(?:\.[A-Za-z0-9_+%'-]+)*@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")


# DOS device names are not ordinary attachment files in the Windows
# workflow, even with an extension. Use platform-independent validation
# so a Linux-hosted test or adapter cannot approve them for Windows.
_WINDOWS_DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])")


def attachment_name(value):
    name = clean_text(value)
    if (not name or any(c in name for c in '/\\:<>|"*?')
            or name in ('.', '..') or name.endswith('.')):
        return ''
    stem = name.partition('.')[0].rstrip(' ').upper()
    return '' if _WINDOWS_DEVICE.fullmatch(stem) else name


def project_email_application(value):
    def blocked(reason):
        return {'can_prepare': False, 'reason': reason}

    if not isinstance(value, dict):
        return blocked('邮件申请信息待核实')
    recipient = clean_text(value.get('recipient'))
    if (not recipient or len(recipient) > 254 or len(recipient.partition('@')[0]) > 64
            or not _MAILBOX.fullmatch(recipient) or value.get('recipient_verified') is not True):
        return blocked('收件人待核实：需要一个原方确认的完整邮箱地址')
    version = clean_text(value.get('resume_version'))
    resume = attachment_name(value.get('resume_attachment'))
    attachments = value.get('required_attachments')
    if not version or not resume:
        return blocked('简历版本或附件待核实')
    if not isinstance(attachments, list) or not 1 <= len(attachments) <= 20:
        return blocked('必需附件清单待核实')
    names = []
    for item in attachments:
        if not isinstance(item, dict):
            return blocked('必需附件清单待核实')
        name = attachment_name(item.get('filename'))
        if not name or item.get('verified') is not True:
            return blocked('附件未齐或未经原方核实')
        names.append(name)
    if len({n.casefold() for n in names}) != len(names) or resume not in names:
        return blocked('简历附件缺失或附件名称冲突')
    fingerprint = hashlib.sha256(json.dumps([recipient, version, resume, names], ensure_ascii=False).encode()).hexdigest()
    return {'can_prepare': True, 'reason': '', 'recipient': recipient, 'resume_version': version,
            'resume_attachment': resume, 'attachments': names, 'fingerprint': fingerprint}


# Only a public-looking, absolute HTTPS URL explicitly verified by the
# upstream adapter. This is a navigation destination, never a server fetch.
_DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_LOCAL_SUFFIXES = {'localhost', 'local', 'localdomain', 'internal', 'intranet', 'lan', 'home', 'corp', 'arpa', 'onion'}


def project_portal_application(value):
    blocked = {'can_open': False, 'reason': '官网申请入口待原方核实'}
    if not isinstance(value, dict) or value.get('url_verified') is not True:
        return blocked
    url = value.get('url')
    if (not isinstance(url, str) or not 0 < len(url) <= 2200
            or not url.startswith('https://') or not re.fullmatch(r'[!-~]+', url)
            or '\\' in url):
        return blocked
    try:
        parsed = urlsplit(url)
        host = parsed.hostname or ''
        labels = host.split('.')
        if (parsed.scheme != 'https' or parsed.netloc.lower() not in (host, host + ':443')
                or parsed.username is not None or parsed.password is not None
                or parsed.port not in (None, 443) or len(host) > 253 or len(labels) < 2
                or any(not _DNS_LABEL.fullmatch(label) for label in labels)
                or not re.match(r'[a-z]', labels[-1]) or labels[-1] in _LOCAL_SUFFIXES):
            return blocked
    except ValueError:
        return blocked
    return {'can_open': True, 'reason': '', 'url': url, 'host': host,
            'fingerprint': hashlib.sha256(url.encode('ascii')).hexdigest()}


class PendingApplications:
    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.lock = Lock()
        # Ephemeral safety guard, never a second persistent ledger. A changed
        # identity for a seen key is not silently approved by another refresh.
        self.seen = {}
        # A stable ID observed with multiple distinct upstream identities is
        # ambiguous even if each appeared in a different snapshot. Keep the
        # first raw identity independently of mutable display fields.
        self.seen_id_identity = {}
        self.conflicting_ids = set()
        # Reverse guard: one upstream identity must never acquire a different
        # stable ID within the same source. None is a latched ambiguity, not
        # an unobserved identity; a later snapshot cannot silently resolve it.
        self.seen_identity = {}

    def read(self):
        def unavailable(reason):
            return {'available': False, 'source': '', 'roles': [], 'reason': reason}

        if self.path is None:
            return unavailable('未连接岗位清单来源')
        with self.lock:
            try:
                with self.path.open('rb') as stream:
                    raw = stream.read(MAX_BYTES + 1)
                if len(raw) > MAX_BYTES:
                    raise ValueError('snapshot too large')
                data = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique_object,
                                  parse_constant=reject_json_constant)
                if not isinstance(data, dict) or type(data.get('version')) is not int or data['version'] != 1:
                    raise ValueError('unknown version')
                source = clean_text(data.get('source'))
                roles = data.get('roles')
                if not source or not isinstance(roles, list) or len(roles) > MAX_ROLES:
                    raise ValueError('invalid source')
                grouped = {}
                identity_keys = {}
                for role in roles:
                    if not isinstance(role, dict) or not clean_text(role.get('id')):
                        raise ValueError('invalid stable ID')
                    grouped.setdefault(role['id'], []).append(role)
                    identity=clean_text(role.get('identity'))
                    if identity:
                        identity_keys.setdefault(identity,set()).add(role['id'])
            except (OSError, UnicodeError, ValueError, RecursionError):
                return unavailable('来源断开或清单无法核实；已停止办理')

            # Register all observed associations before authorizing any row,
            # including a multi-ID snapshot. Do not key this guard by the
            # display fingerprint: company/title edits must not hide renumbering.
            for identity, ids in identity_keys.items():
                identity_key = (source, identity)
                if len(ids) != 1:
                    self.seen_identity[identity_key] = None
                else:
                    stable_id = next(iter(ids))
                    previous_id = self.seen_identity.setdefault(identity_key, stable_id)
                    if previous_id != stable_id:
                        self.seen_identity[identity_key] = None

            result = []
            for stable_id, group in grouped.items():
                role = group[0]
                identity, company, title = (clean_text(role.get(k)) for k in ('identity', 'company', 'title'))
                token = hashlib.sha256(json.dumps([identity, company, title], ensure_ascii=False).encode()).hexdigest() if identity and company and title else ''
                key = (source, stable_id)
                previous = self.seen.get(key)
                identities = {clean_text(item.get('identity')) for item in group} - {''}
                for observed in identities:
                    first = self.seen_id_identity.setdefault(key, observed)
                    if first != observed:
                        self.conflicting_ids.add(key)
                if len(group) != 1:
                    reason = '身份冲突：来源编号重复'
                elif key in self.conflicting_ids:
                    reason = '身份冲突：原编号曾对应多个岗位身份'
                elif identity and len(identity_keys[identity])>1:
                    reason = '身份冲突：同一岗位身份对应多个编号'
                elif identity and self.seen_identity[(source, identity)] is None:
                    reason = '身份冲突：同一岗位身份曾对应多个编号'
                elif not token:
                    reason = '身份不明'
                elif previous is not None and previous != token:
                    reason = '身份冲突：原编号对应的岗位已变化'
                elif role.get('source_valid') is not True:
                    reason = '来源失效或待核实'
                elif role.get('status') == 'in_progress':
                    reason = '在办'
                elif role.get('status') == 'done':
                    reason = '已办'
                elif role.get('status') == 'paused':
                    reason = '暂缓'
                elif role.get('status') != 'ready':
                    reason = '状态待核实'
                elif role.get('materials_ready') is not True:
                    reason = '材料不齐'
                else:
                    reason = ''
                if token and len(group) == 1:
                    self.seen.setdefault(key, token)
                row = {'id': stable_id, 'identity': token, 'company': company,
                       'title': title, 'can_continue': not reason, 'reason': reason or '已放行、材料齐'}
                if not reason and 'email_application' in role:
                    row['email_application'] = project_email_application(role['email_application'])
                if not reason and 'portal_application' in role:
                    row['portal_application'] = project_portal_application(role['portal_application'])
                result.append(row)
            return {'available': True, 'source': source, 'roles': result, 'reason': ''}
