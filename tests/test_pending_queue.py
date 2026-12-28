"""Exercise the real HTTP read-only adapter, never a real applicant ledger."""
import hashlib
import json
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from urllib.request import urlopen
from urllib.parse import urlencode

from server import WorkbenchServer
from workbench import Store


def fixture():
    return {'version': 1, 'source': 'DEMO', 'roles': [
        {'id': f'K0{i}', 'identity': f'fictional-role-{i}', 'company': 'Fictional Lab',
         'title': f'Intern {i}', 'status': status, 'materials_ready': ready, 'source_valid': True}
        for i, (status, ready) in enumerate(
            [('ready', True), ('in_progress', True), ('done', True), ('ready', False)], 1)
    ]}


def email_fixture():
    return {'recipient': 'hiring@example.invalid', 'recipient_verified': True,
            'resume_version': 'English CV v2', 'resume_attachment': 'CV-v2.pdf',
            'required_attachments': [
                {'filename': 'CV-v2.pdf', 'verified': True},
                {'filename': 'Transcript.pdf', 'verified': True}]}


class PendingQueue(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        folder = Path(self.temp.name)
        self.path = folder / 'read-only.json'
        self.store = Store(folder / 'test.sqlite3')
        self.server = WorkbenchServer(('127.0.0.1', 0), self.store, pending_queue_path=self.path)
        self.addCleanup(self.server.server_close)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.thread.join, 2)
        self.addCleanup(self.server.shutdown)
        self.url = f'http://127.0.0.1:{self.server.server_port}/api/pending-applications'

    def write(self, data):
        self.path.write_text(json.dumps(data), encoding='utf-8')

    def read(self):
        with urlopen(self.url, timeout=4) as response:
            return json.load(response)

    def assert_allowed(self, result, ids):
        self.assertEqual([r['id'] for r in result['roles'] if r['can_continue']], ids)

    def test_four_roles_refresh_original_once_without_writes(self):
        data = fixture()
        self.write(data)
        before = self.store.state()
        raw_before = self.path.read_bytes()
        info = self.read()
        self.assertEqual(info['source'], 'DEMO')
        self.assertEqual(len(info['roles']), 4)
        self.assert_allowed(info, ['K01'])
        self.assertEqual([r['reason'] for r in info['roles'][1:]], ['在办', '已办', '材料不齐'])
        self.assertEqual(self.path.read_bytes(), raw_before)
        data['roles'][0]['status'] = 'done'
        self.write(data)
        for _ in range(2):
            refreshed = self.read()
            self.assertEqual(len(refreshed['roles']), 4)
            self.assert_allowed(refreshed, [])
        self.assertEqual(self.store.state(), before)

    def test_identity_change_and_disconnection_fail_closed(self):
        data = fixture()
        self.write(data)
        self.assert_allowed(self.read(), ['K01'])
        data['roles'][0]['identity'] = 'different-identity'
        self.write(data)
        result = self.read()
        self.assert_allowed(result, [])
        self.assertIn('身份冲突', result['roles'][0]['reason'])
        self.path.unlink()
        unavailable = self.read()
        self.assertFalse(unavailable['available'])
        self.assertEqual(unavailable['roles'], [])
        self.write(data)
        self.assert_allowed(self.read(), [])

    def test_duplicates_and_uncertain_fields_fail_closed(self):
        data = fixture()
        data['roles'] += [dict(data['roles'][0], identity='other')]
        data['roles'][1]['status'] = 'paused'
        data['roles'][2].update(status='ready', source_valid=False)
        data['roles'][3].update(status='ready', materials_ready='true')
        self.write(data)
        info = self.read()
        self.assertEqual(len(info['roles']), 4)
        self.assert_allowed(info, [])
        self.assertIn('身份冲突', info['roles'][0]['reason'])
        self.assertEqual([r['reason'] for r in info['roles'][1:]], ['暂缓', '来源失效或待核实', '材料不齐'])

    def test_same_identity_multiple_ids_and_unknown_identity(self):
        data = fixture()
        data['roles'][1].update(identity=data['roles'][0]['identity'], status='ready')
        data['roles'][2].update(identity='', status='ready')
        self.write(data)
        info = self.read()
        self.assert_allowed(info, [])
        self.assertIn('身份冲突', info['roles'][0]['reason'])
        self.assertIn('身份冲突', info['roles'][1]['reason'])
        self.assertEqual(info['roles'][2]['reason'], '身份不明')

    def test_seen_identity_renumbered_across_snapshots_stays_blocked(self):
        data = fixture()
        original = dict(data['roles'][0], status='done')
        data['roles'] = [original]
        self.write(data)
        first = self.read()
        self.assert_allowed(first, [])
        self.assertEqual(first['roles'][0]['reason'], '已办')
        state_before = self.store.state()
        data['roles'] = [dict(original, id='K05', status='ready')]
        self.write(data)
        expected_bytes = self.path.read_bytes()
        for _ in range(2):
            info = self.read()
            self.assertEqual(info['roles'][0]['identity'], first['roles'][0]['identity'])
            self.assert_allowed(info, [])
            self.assertIn('身份冲突', info['roles'][0]['reason'])
        self.path.unlink()
        self.assertFalse(self.read()['available'])
        self.write(data)
        self.assert_allowed(self.read(), [])
        self.assertEqual(self.path.read_bytes(), expected_bytes)
        self.assertEqual(self.store.state(), state_before)
        # No ambiguous identity becomes eligible merely by returning to its old ID.
        data['roles'] = [dict(original, status='ready'), fixture()['roles'][1]]
        data['roles'][1]['status'] = 'ready'
        self.write(data)
        self.assert_allowed(self.read(), ['K02'])
        self.assertIn('身份冲突', self.read()['roles'][0]['reason'])

    def test_identity_renumbering_uses_raw_identity_and_source_namespace(self):
        data = fixture()
        original = data['roles'][0]
        data['roles'] = [original]
        self.write(data)
        self.assert_allowed(self.read(), ['K01'])
        # Same identity remains a conflict even if title/company changed with ID.
        data['roles'] = [dict(original, id='K05', title='Renamed Intern', company='Renamed Lab')]
        self.write(data)
        self.assert_allowed(self.read(), [])
        self.assertIn('身份冲突', self.read()['roles'][0]['reason'])
        # Another source is an independent namespace; exact same ID and identity are valid.
        data['source'] = 'DEMO-OTHER'
        self.write(data)
        self.assert_allowed(self.read(), ['K05'])
        data['source'] = 'DEMO'
        self.write(data)
        self.assert_allowed(self.read(), [])

    def test_ambiguous_snapshot_cannot_be_resolved_by_dropping_one_id(self):
        data = fixture()
        original = data['roles'][0]
        data['roles'] = [original, dict(original, id='K05')]
        self.write(data)
        self.assert_allowed(self.read(), [])
        data['roles'] = [data['roles'][1]]
        self.write(data)
        self.assert_allowed(self.read(), [])
        self.assertIn('身份冲突', self.read()['roles'][0]['reason'])

    def test_same_number_distinct_identities_stay_blocked_after_snapshot_changes(self):
        data = fixture()
        a = dict(data['roles'][0], status='done', identity='identity-a',
                 email_application=email_fixture(),
                 portal_application={'url': 'https://careers.example.invalid/jobs/A', 'url_verified': True})
        b = dict(a, identity='identity-b', status='ready', company='Other Fictional Lab',
                 title='Different Intern', portal_application={'url': 'https://careers.example.invalid/jobs/B',
                                                              'url_verified': True})
        control = dict(data['roles'][1], status='ready')
        before = self.store.state()
        for n, (first, second) in enumerate(((a, b), (b, a))):
            with self.subTest(order=n):
                source = f'DEMO-COLD-{n}'
                data.update(source=source, roles=[first, second, control])
                self.write(data)
                self.assert_allowed(self.read(), ['K02'])
                for survivor in (second, first, second):
                    data['roles'] = [dict(survivor, status='ready'), control]
                    self.write(data)
                    raw = self.path.read_bytes()
                    for _ in range(2):
                        result = self.read()
                        self.assert_allowed(result, ['K02'])
                        row = result['roles'][0]
                        self.assertIn('身份冲突', row['reason'])
                        self.assertNotIn('email_application', row)
                        self.assertNotIn('portal_application', row)
                        # Even a previously constructed local link cannot open it.
                        fingerprint = hashlib.sha256(survivor['portal_application']['url'].encode()).hexdigest()
                        status, headers, _ = self.portal_response(
                            {'source': source, 'id': 'K01', 'identity': row['identity'], 'fingerprint': fingerprint})
                        self.assertEqual(status, 409)
                        self.assertNotIn('Location', headers)
                        self.assertEqual(self.path.read_bytes(), raw)
                        self.assertEqual(self.store.state(), before)

    def test_known_number_conflict_revokes_old_mail_and_portal_until_process_exit(self):
        data = fixture()
        original = dict(data['roles'][0], email_application=email_fixture(),
                        portal_application={'url': 'https://careers.example.invalid/jobs/A', 'url_verified': True})
        other = dict(original, identity='new-identity', status='ready')
        control = dict(data['roles'][1], status='ready')
        before = self.store.state()
        data['roles'] = [original, control]
        self.write(data)
        first = self.read()['roles'][0]
        self.assertTrue(first['email_application']['can_prepare'])
        query = {'source': 'DEMO', 'id': 'K01', 'identity': first['identity'],
                 'fingerprint': first['portal_application']['fingerprint']}
        self.assertEqual(self.portal_response(query)[0], 302)
        data['roles'] = [dict(original, status='done'), control]
        self.write(data)
        self.assert_allowed(self.read(), ['K02'])
        data['roles'] = [dict(original, status='done'), other, control]
        self.write(data)
        # Observe the conflict through the actual local click route, not only polling.
        self.assertEqual(self.portal_response(query)[0], 409)
        self.path.unlink()
        self.assertFalse(self.read()['available'])
        for source, role, allowed in [('DEMO', original, ['K02']), ('DEMO', other, ['K02']),
                                      ('DEMO-OTHER', original, ['K01', 'K02']), ('DEMO', original, ['K02'])]:
            with self.subTest(source=source, identity=role['identity']):
                data.update(source=source, roles=[role, control])
                self.write(data)
                raw = self.path.read_bytes()
                for _ in range(2):
                    result = self.read()
                    self.assert_allowed(result, allowed)
                    row = result['roles'][0]
                    if source == 'DEMO':
                        self.assertIn('身份冲突', row['reason'])
                        self.assertNotIn('email_application', row)
                        self.assertNotIn('portal_application', row)
                        status, headers, _ = self.portal_response(query)
                        self.assertEqual(status, 409)
                        self.assertNotIn('Location', headers)
                    else:
                        self.assertTrue(row['email_application']['can_prepare'])
                        self.assertEqual(self.portal_response(dict(query, source=source))[0], 302)
                    self.assertEqual(self.path.read_bytes(), raw)
                    self.assertEqual(self.store.state(), before)

    def test_sequential_number_reuse_revokes_old_handoff_until_process_exit(self):
        original = dict(fixture()['roles'][0], email_application=email_fixture(),
                        portal_application={'url': 'https://careers.example.invalid/jobs/A', 'url_verified': True})
        replacement = dict(original, identity='replacement-identity', company='Fictional Other Lab')
        control = dict(fixture()['roles'][1], status='ready')
        before = self.store.state()
        for n, first in enumerate((original, replacement)):
            second = replacement if first is original else original
            source = f'DEMO-SEQUENTIAL-{n}'
            data = dict(fixture(), source=source, roles=[first, control])
            self.write(data)
            row = self.read()['roles'][0]
            query = {'source': source, 'id': row['id'], 'identity': row['identity'],
                     'fingerprint': row['portal_application']['fingerprint']}
            self.assertEqual(self.portal_response(query)[0], 302)
            data['roles'] = [dict(first, status='done'), control]
            self.write(data)
            self.assert_allowed(self.read(), ['K02'])
            # A single replacement snapshot; A and B never coexist.
            data['roles'] = [second, control]
            self.write(data)
            self.assertEqual(self.portal_response(query)[0], 409)
            self.assert_allowed(self.read(), ['K02'])
            self.path.unlink()
            self.assertFalse(self.read()['available'])
            for row_source, role, allowed in (
                    (source, first, ['K02']), (source, second, ['K02']),
                    (source + '-OTHER', first, ['K01', 'K02']), (source, first, ['K02'])):
                with self.subTest(source=row_source, identity=role['identity']):
                    data.update(source=row_source, roles=[role, control])
                    self.write(data)
                    raw = self.path.read_bytes()
                    for _ in range(2):
                        result = self.read()
                        row = result['roles'][0]
                        status, headers, _ = self.portal_response(dict(query, source=row_source))
                        self.assertEqual(([r['id'] for r in result['roles'] if r['can_continue']],
                                          'email_application' in row, 'portal_application' in row,
                                          status, 'Location' in headers),
                                         (allowed, row_source != source, row_source != source,
                                          409 if row_source == source else 302, row_source != source))
                        if row_source == source:
                            self.assertIn('身份冲突', row['reason'])
                            self.assertNotIn('email_application', row)
                            self.assertNotIn('portal_application', row)
                            self.assertEqual(status, 409)
                            self.assertNotIn('Location', headers)
                        else:
                            self.assertTrue(row['email_application']['can_prepare'])
                            self.assertEqual(status, 302)
                        self.assertEqual(self.path.read_bytes(), raw)
                        self.assertEqual(self.store.state(), before)

    def test_sequential_unknown_or_display_only_changes_can_recover(self):
        data = fixture()
        original = dict(data['roles'][0], email_application=email_fixture())
        self.write(dict(data, roles=[original]))
        self.assert_allowed(self.read(), ['K01'])
        before = self.store.state()
        for changed in (dict(original, identity=''), dict(original, title='Changed display title'),
                        dict(original, company='Changed Display Company')):
            with self.subTest(changed=changed):
                self.write(dict(data, roles=[changed]))
                self.assert_allowed(self.read(), [])
                self.write(dict(data, roles=[original]))
                self.assert_allowed(self.read(), ['K01'])
                self.assertTrue(self.read()['roles'][0]['email_application']['can_prepare'])
        self.assertEqual(self.store.state(), before)

    def test_same_number_identical_or_unknown_identity_duplicates_can_recover(self):
        data = fixture()
        role = dict(data['roles'][0], email_application=email_fixture(),
                    portal_application={'url': 'https://careers.example.invalid/jobs/K01', 'url_verified': True})
        control = dict(data['roles'][1], status='ready')
        before = self.store.state()
        for n, duplicate in enumerate((dict(role), dict(role, identity=''))):
            with self.subTest(duplicate=n):
                source = f'DEMO-CONTROL-{n}'
                data.update(source=source, roles=[duplicate, role, control])
                self.write(data)
                self.assert_allowed(self.read(), ['K02'])
                data['roles'] = [role, control]
                self.write(data)
                raw = self.path.read_bytes()
                for _ in range(2):
                    result = self.read()
                    self.assert_allowed(result, ['K01', 'K02'])
                    row = result['roles'][0]
                    self.assertTrue(row['email_application']['can_prepare'])
                    self.assertTrue(row['portal_application']['can_open'])
                    self.assertEqual(self.portal_response(
                        {'source': source, 'id': 'K01', 'identity': row['identity'],
                         'fingerprint': row['portal_application']['fingerprint']})[0], 302)
                    self.assertEqual(self.path.read_bytes(), raw)
                    self.assertEqual(self.store.state(), before)

    def test_email_projection_only_for_verified_materials(self):
        data = fixture()
        data['roles'][0]['email_application'] = email_fixture()
        data['roles'][1]['email_application'] = dict(email_fixture(), recipient='other@example.invalid')
        data['roles'][0]['email_application']['private_path'] = '/private/example.pdf'
        self.write(data)
        before = self.store.state()
        raw = self.path.read_bytes()
        info = self.read()
        mail = info['roles'][0]['email_application']
        self.assertTrue(mail['can_prepare'])
        self.assertEqual(mail['recipient'], 'hiring@example.invalid')
        self.assertEqual(mail['resume_version'], 'English CV v2')
        self.assertEqual(mail['attachments'], ['CV-v2.pdf', 'Transcript.pdf'])
        self.assertRegex(mail['fingerprint'], r'^[0-9a-f]{64}$')
        self.assertNotIn('private_path', mail)
        self.assertNotIn('email_application', info['roles'][1])
        self.assertEqual(self.store.state(), before)
        self.assertEqual(self.path.read_bytes(), raw)

    def test_email_draft_requires_one_verified_recipient_and_all_attachments(self):
        data = fixture()
        first = data['roles'][0]
        for changes in [
            {'recipient': 'hiring@example.invalid, other@example.invalid'},
            {'recipient': 'hiring@example.invalid\nBcc:other@example.invalid'},
            {'recipient': 'invalid'},
            {'recipient_verified': False},
            {'recipient_verified': 'true'},
            {'resume_version': ''},
            {'resume_attachment': 'Other-CV.pdf'},
            {'required_attachments': []},
            {'required_attachments': [{'filename': 'CV-v2.pdf', 'verified': False}]},
            {'required_attachments': [{'filename': 'CV-v2.pdf', 'verified': True},
                                      {'filename': 'cv-v2.pdf', 'verified': True}]},
            {'required_attachments': [{'filename': '../CV-v2.pdf', 'verified': True}]},
            {'required_attachments': [{'filename': 'CV-v2.pdf', 'verified': True},
                                      {'filename': 'Transcript.pdf', 'verified': False}]},
        ]:
            with self.subTest(changes=changes):
                first['email_application'] = dict(email_fixture(), **changes)
                self.write(data)
                mail = self.read()['roles'][0]['email_application']
                self.assertFalse(mail['can_prepare'])
                self.assertTrue(mail['reason'])
                self.assertNotIn('fingerprint', mail)
        first.pop('email_application')
        self.write(data)
        self.assertNotIn('email_application', self.read()['roles'][0])

    def test_windows_reserved_device_names_are_not_verified_attachments(self):
        data = fixture()
        first = data['roles'][0]
        first['portal_application'] = {'url': 'https://careers.example.invalid/jobs/K01', 'url_verified': True}
        before = self.store.state()
        # A Windows adapter may accidentally claim a device name is a file.
        # Neither a required resume nor a supplementary attachment may be
        # considered ready when its name cannot identify an ordinary file.
        invalid = ('CON.pdf', 'nul.TXT', 'PRN.docx', 'AUX', 'COM1.pdf',
                   'LPT9.pdf', 'COM¹.pdf', 'LPT².pdf', 'CON .pdf', 'CONIN$.pdf',
                   'CONOUT$.pdf')
        for name in invalid:
            for is_resume in (True, False):
                with self.subTest(filename=name, resume=is_resume):
                    mail = email_fixture()
                    if is_resume:
                        mail['resume_attachment'] = name
                        mail['required_attachments'][0]['filename'] = name
                    else:
                        mail['required_attachments'][1]['filename'] = name
                    first['email_application'] = mail
                    self.write(data)
                    raw = self.path.read_bytes()
                    result = self.read()
                    self.assert_allowed(result, ['K01'])
                    projected = result['roles'][0]['email_application']
                    self.assertFalse(projected['can_prepare'])
                    self.assertTrue(projected['reason'])
                    self.assertNotIn('fingerprint', projected)
                    self.assertTrue(result['roles'][0]['portal_application']['can_open'])
                    self.assertEqual(self.path.read_bytes(), raw)
                    self.assertEqual(self.store.state(), before)
        # These are ordinary filenames; do not block them by prefix or
        # restrict normal Chinese or multi-dot filenames.
        for name in ('COM10.pdf', 'LPT10.pdf', 'CONIFER.pdf', 'Report COM1.pdf',
                     'CV.2027.final.pdf', '简历.pdf'):
            with self.subTest(ordinary=name):
                mail = email_fixture()
                mail['resume_attachment'] = name
                mail['required_attachments'][0]['filename'] = name
                first['email_application'] = mail
                self.write(data)
                raw = self.path.read_bytes()
                projected = self.read()['roles'][0]['email_application']
                self.assertTrue(projected['can_prepare'])
                self.assertEqual(projected['attachments'], [name, 'Transcript.pdf'])
                self.assertEqual(self.path.read_bytes(), raw)
                self.assertEqual(self.store.state(), before)

    def test_verified_email_fingerprint_changes_and_no_ledger_write(self):
        data = fixture()
        first = data['roles'][0]
        first['email_application'] = email_fixture()
        self.write(data)
        before = self.store.state()
        old = self.read()['roles'][0]['email_application']['fingerprint']
        first['email_application']['recipient'] = 'new@example.invalid'
        self.write(data)
        new = self.read()['roles'][0]['email_application']['fingerprint']
        self.assertNotEqual(old, new)
        first['email_application']['resume_version'] = 'English CV v3'
        self.write(data)
        self.assertNotEqual(new, self.read()['roles'][0]['email_application']['fingerprint'])
        first['status'] = 'done'
        self.write(data)
        self.assertNotIn('email_application', self.read()['roles'][0])
        self.assertEqual(self.store.state(), before)

    def portal_response(self, query, *, activate=True, headers_override=None):
        # Never follow a redirect; only inspect the local response and headers.
        conn = HTTPConnection('127.0.0.1', self.server.server_port, timeout=4)
        try:
            headers = {'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Dest': 'document',
                       'Sec-Fetch-Site': 'same-origin', 'Sec-Fetch-User': '?1'} if activate else {}
            headers.update(headers_override or {})
            conn.request('GET', '/api/pending-applications/open?' + urlencode(query), headers=headers)
            response = conn.getresponse()
            result = response.status, dict(response.getheaders()), response.read()
            return result
        finally:
            conn.close()

    def test_verified_portal_rechecks_same_role_and_destination(self):
        data = fixture()
        role = data['roles'][0]
        url = 'https://careers.example.invalid/jobs/K01?jobId=123#apply'
        role['portal_application'] = {'url': url, 'url_verified': True,
                                      'private_path': '/fictional/private-resume.pdf'}
        data['roles'][1]['portal_application'] = dict(role['portal_application'])
        self.write(data)
        before = self.store.state()
        raw = self.path.read_bytes()
        result = self.read()
        portal = result['roles'][0]['portal_application']
        self.assertTrue(portal['can_open'])
        self.assertEqual(portal['url'], url)
        self.assertEqual(portal['host'], 'careers.example.invalid')
        self.assertNotIn('private_path', portal)
        self.assertNotIn('portal_application', result['roles'][1])
        query = {'source': result['source'], 'id': 'K01',
                 'identity': result['roles'][0]['identity'], 'fingerprint': portal['fingerprint']}
        status, headers, _ = self.portal_response(query)
        self.assertEqual(status, 302)
        self.assertEqual(headers.get('Location'), url)
        self.assertEqual(headers.get('Referrer-Policy'), 'no-referrer')
        self.assertEqual(headers.get('Cache-Control'), 'no-store')
        # Programmatic reads and arbitrary destination/identity overrides fail closed.
        self.assertEqual(self.portal_response(query, activate=False)[0], 403)
        for override in [{'Sec-Fetch-User': ''}, {'Sec-Fetch-Mode': 'cors'},
                         {'Sec-Fetch-Dest': 'empty'}, {'Sec-Fetch-Site': 'cross-site'},
                         {'Sec-Fetch-Site': 'same-site'}]:
            status, headers, _ = self.portal_response(query, headers_override=override)
            self.assertEqual(status, 403)
            self.assertNotIn('Location', headers)
        self.assertEqual(self.portal_response(list(query.items())+[('fingerprint','wrong')])[0],400)
        for altered in [dict(query, source='OTHER'), dict(query, id='K02'),
                        dict(query, identity='wrong'), dict(query, fingerprint='wrong'),
                        dict(query, url='https://other.example.invalid/jobs/3')]:
            with self.subTest(altered=altered):
                status, headers, _ = self.portal_response(altered)
                self.assertIn(status, (400, 409))
                self.assertNotIn('Location', headers)
        self.assertEqual(self.path.read_bytes(), raw)
        for change in [{'status': 'done'}, {'status': 'in_progress'}, {'materials_ready': False},
                       {'source_valid': False}, {'portal_application': {'url': 'https://careers.example.invalid/jobs/K02', 'url_verified': True}},
                       {'portal_application': {'url': url, 'url_verified': False}}]:
            with self.subTest(change=change):
                original = dict(role)
                role.update(change); self.write(data)
                status, headers, _ = self.portal_response(query)
                self.assertEqual(status, 409)
                self.assertNotIn('Location', headers)
                role.clear(); role.update(original); self.write(data)
        data['source'] = 'OTHER';self.write(data)
        self.assertEqual(self.portal_response(query)[0], 409)
        data['source'] = 'DEMO';self.write(data)
        self.path.unlink()
        self.assertEqual(self.portal_response(query)[0], 409)
        self.write(data)
        role['identity'] = 'replacement'; self.write(data)
        self.assertEqual(self.portal_response(query)[0], 409)
        self.assertEqual(self.store.state(), before)

    def test_portal_projection_rejects_unverified_unsafe_or_ambiguous_urls(self):
        data = fixture()
        role = data['roles'][0]
        for value in [
            {'url': 'https://careers.example.invalid/job', 'url_verified': 'true'},
            {'url': 'https://careers.example.invalid/job'},
            *[{'url': url, 'url_verified': True} for url in [
                'http://careers.example.invalid/job', '//careers.example.invalid/job',
                'javascript:alert(1)', 'file:///tmp/resume.pdf', 'https://user@careers.example.invalid/',
                'https://careers.example.invalid:8080/', 'https://127.0.0.1/',
                'https://2130706433/', 'https://0x7f.0.0.0x1/', 'https://[::1]/',
                'https://localhost/', 'https://server.local/', 'https://intranet.internal/',
                'https://server.home.arpa/', 'https://server.localdomain/',
                'https://bad%2eexample.invalid/', 'https://careers.example.invalid\\evil.invalid/',
                'https://careers.example.invalid/\nother', 'https://careers.example.invalid/space here',
                'https://careers.example.invalid/' + 'x' * 2300,
            ]]
        ]:
            with self.subTest(value=value):
                role['portal_application'] = value;self.write(data)
                portal = self.read()['roles'][0]['portal_application']
                self.assertFalse(portal['can_open'])
                self.assertNotIn('url', portal)
                self.assertNotIn('fingerprint', portal)
        del role['portal_application'];self.write(data)
        self.assertNotIn('portal_application', self.read()['roles'][0])

    def test_nonstandard_json_constants_invalidate_snapshot_and_old_portal(self):
        data = fixture()
        first = data['roles'][0]
        first['email_application'] = email_fixture()
        first['portal_application'] = {'url': 'https://careers.example.invalid/jobs/K01', 'url_verified': True}
        before = self.store.state()
        self.write(data)
        baseline = self.read()
        role = baseline['roles'][0]
        query = {'source': baseline['source'], 'id': role['id'], 'identity': role['identity'],
                 'fingerprint': role['portal_application']['fingerprint']}
        self.assertEqual(self.portal_response(query)[0], 302)
        self.assertTrue(role['email_application']['can_prepare'])
        for token in ('NaN', 'Infinity', '-Infinity'):
            for placement in ('top', 'nested'):
                with self.subTest(token=token, placement=placement):
                    # Python's default serializer emits these non-JSON
                    # constants if an upstream numeric calculation fails.
                    invalid = dict(data, metric='BAD_NUMBER') if placement == 'top' else {
                        **data, 'roles': [dict(first, diagnostics={'metric': 'BAD_NUMBER'}), *data['roles'][1:]]}
                    raw = json.dumps(invalid).replace('"BAD_NUMBER"', token).encode()
                    self.path.write_bytes(raw)
                    result = self.read()
                    status, headers, _ = self.portal_response(query)
                    self.assertEqual((result['available'], len(result['roles']), status, 'Location' in headers),
                                     (False, 0, 409, False))
                    self.assertEqual(result['roles'], [])
                    self.assertEqual(self.path.read_bytes(), raw)
                    self.assertEqual(self.store.state(), before)
        # Literal strings, finite numbers and corrected snapshots are valid.
        data['metrics'] = ['NaN', 'Infinity', '-Infinity', 0, 1.5, -2]
        self.write(data)
        raw = self.path.read_bytes()
        self.assertEqual(self.read(), baseline)
        self.assertEqual(self.portal_response(query)[0], 302)
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual(self.store.state(), before)

    def test_missing_or_malformed_source_no_demo_fallback(self):
        self.assertFalse(self.read()['available'])
        self.path.write_text('{"version":1,"source":"DEMO","roles":', encoding='utf-8')
        self.assertEqual(self.read()['roles'], [])
        self.write({'version': 1, 'source': '', 'roles': []})
        self.assertFalse(self.read()['available'])
