"""Exercise the real HTTP read-only adapter, never a real applicant ledger."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from urllib.request import urlopen

from server import WorkbenchServer
from workbench import Store


def fixture():
    return {'version': 1, 'source': 'DEMO', 'roles': [
        {'id': f'K0{i}', 'identity': f'fictional-role-{i}', 'company': 'Fictional Lab',
         'title': f'Intern {i}', 'status': status, 'materials_ready': ready, 'source_valid': True}
        for i, (status, ready) in enumerate(
            [('ready', True), ('in_progress', True), ('done', True), ('ready', False)], 1)
    ]}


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

    def test_missing_or_malformed_source_no_demo_fallback(self):
        self.assertFalse(self.read()['available'])
        self.path.write_text('{"version":1,"source":"DEMO","roles":', encoding='utf-8')
        self.assertEqual(self.read()['roles'], [])
        self.write({'version': 1, 'source': '', 'roles': []})
        self.assertFalse(self.read()['available'])
