"""Read an explicitly configured, upstream-owned application queue.

This projection never creates a catalogue, changes the source or records an
application. The adapter is responsible for publishing truthful, current
status and immutable identity tokens from its own original ledger.
"""
import hashlib
import json
from pathlib import Path
from threading import Lock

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


class PendingApplications:
    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.lock = Lock()
        # Ephemeral safety guard, never a second persistent ledger. A changed
        # identity for a seen key is not silently approved by another refresh.
        self.seen = {}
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
                data = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique_object)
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
                if len(group) != 1:
                    reason = '身份冲突：来源编号重复'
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
                result.append({'id': stable_id, 'identity': token, 'company': company,
                               'title': title, 'can_continue': not reason, 'reason': reason or '已放行、材料齐'})
            return {'available': True, 'source': source, 'roles': result, 'reason': ''}
