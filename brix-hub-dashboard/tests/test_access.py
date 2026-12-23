import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import main


class DashboardAccessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.access = root / 'access.json'
        self.owner = {'Tailscale-User-Login': 'owner@example.invalid'}
        self.access.write_text(json.dumps({'owner': self.owner['Tailscale-User-Login'], 'token': 'test-token'}))
        self.addCleanup(patch.stopall)
        patch.object(main, 'ACCESS_FILE', self.access).start()
        patch.object(main, 'SETTINGS_FILE', root / 'settings.json').start()
        self.client = TestClient(main.app)

    def test_private_endpoints_require_owner(self):
        for path in ('/api/settings', '/api/overview', '/workshop/'):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 403)
                self.assertEqual(self.client.get(path, headers={'Tailscale-User-Login': 'other@example.invalid'}).status_code, 403)
        self.assertEqual(self.client.get('/api/settings', headers=self.owner).status_code, 200)
        self.assertEqual(self.client.get('/health').status_code, 200)

    def test_missing_or_invalid_config_fails_closed(self):
        for value in ('[]', '{}', '{"owner": "", "token": "test"}'):
            with self.subTest(value=value):
                self.access.write_text(value)
                self.assertEqual(self.client.get('/api/settings').status_code, 503)
        self.access.unlink()
        self.assertEqual(self.client.get('/api/settings', headers=self.owner).status_code, 503)

    def test_cross_origin_write_is_rejected(self):
        headers = {**self.owner, 'Origin': 'https://other.example.invalid'}
        self.assertEqual(self.client.put('/api/settings', json={}, headers=headers).status_code, 403)
        self.assertEqual(self.client.post('/api/nas/wake', headers=headers).status_code, 403)


if __name__ == '__main__':
    unittest.main()
