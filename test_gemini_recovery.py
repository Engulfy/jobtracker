import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import maintenance
from agent import Store
from gemini_provider import AIUnavailable, Gemini


class GeminiRecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name))
        self.addCleanup(self.store.db.close)
        env = patch.dict('os.environ', {
            'GEMINI_API_KEY': 'test', 'GEMINI_RUN_REQUESTS': '3', 'GEMINI_DAILY_REQUESTS': '3'})
        env.start()
        self.addCleanup(env.stop)
        self.ai = Gemini(self.store)

    def test_503_recovers_and_counts_each_attempt(self):
        success = Mock(status_code=200, ok=True)
        success.json.return_value = {'candidates': [{'finishReason': 'STOP', 'content': {'parts': []}}]}
        with patch('gemini_provider.requests.post', side_effect=[Mock(status_code=503), success]) as post, \
             patch('gemini_provider.time.sleep'):
            self.assertEqual(self.ai.request({}), {'parts': []})
        self.assertEqual(post.call_count, 2)
        self.assertEqual(json.loads(self.store.setting('gemini_budget'))['used'], 2)

    def test_exhausted_service_errors_are_bounded(self):
        with patch('gemini_provider.requests.post', return_value=Mock(status_code=503)) as post, \
             patch('gemini_provider.time.sleep'):
            with self.assertRaisesRegex(AIUnavailable, '503.*3 attempts'):
                self.ai.request({})
        self.assertEqual(post.call_count, 3)

    def test_quota_errors_do_not_retry(self):
        with patch('gemini_provider.requests.post', return_value=Mock(status_code=429)) as post:
            with self.assertRaisesRegex(AIUnavailable, 'quota'):
                self.ai.request({})
        self.assertEqual(post.call_count, 1)

    def test_budget_still_limits_retries(self):
        with patch.dict('os.environ', {'GEMINI_RUN_REQUESTS': '1'}), \
             patch('gemini_provider.requests.post', return_value=Mock(status_code=503)) as post, \
             patch('gemini_provider.time.sleep'):
            with self.assertRaisesRegex(AIUnavailable, 'allowance'):
                self.ai.request({})
        self.assertEqual(post.call_count, 1)

    def test_maintenance_records_unavailability_without_proposal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in maintenance.ALLOWED:
                (root / name).write_text('')
            out = root / 'output'
            with patch.object(maintenance, 'ROOT', root), \
                 patch.object(maintenance, 'candidates', return_value=[{'source': 'demo', 'error': 'http_500'}]), \
                 patch.object(maintenance.Gemini, 'generate_json', side_effect=AIUnavailable('HTTP 503')):
                maintenance.generate(out)
            report = json.loads((out / 'health.json').read_text())
            self.assertEqual(report['status'], 'AI unavailable')
            self.assertIn('503', report['summary'])
            self.assertFalse((out / 'proposal.json').exists())

    def test_network_timeout_recovers(self):
        import requests
        success = Mock(status_code=200, ok=True)
        success.json.return_value = {'candidates': [{'finishReason': 'STOP', 'content': {'parts': []}}]}
        with patch('gemini_provider.requests.post', side_effect=[requests.Timeout(), success]), \
             patch('gemini_provider.time.sleep'):
            self.assertEqual(self.ai.request({}), {'parts': []})

    def test_invalid_json_has_controlled_error(self):
        with patch.object(self.ai, 'request', return_value={'parts': [{'text': 'invalid'}]}):
            with self.assertRaisesRegex(AIUnavailable, 'invalid JSON'):
                self.ai.generate_json('instruction', {})

    def test_auth_failure_does_not_retry(self):
        with patch('gemini_provider.requests.post', return_value=Mock(status_code=401, ok=False)) as post:
            with self.assertRaisesRegex(AIUnavailable, '401'):
                self.ai.request({})
        self.assertEqual(post.call_count, 1)

    def test_generation_rejects_invalid_proposals_and_preserves_report(self):
        proposals = [[], {'summary': 'bad', 'edits': None},
                     {'summary': 'bad', 'edits': [{'path': 'agent.py'}]},
                     {'summary': 'bad', 'edits': [None]}]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in maintenance.ALLOWED:
                (root / name).write_text('VALUE = 1\n')
            out = root / 'output'
            for proposal in proposals:
                with self.subTest(proposal=proposal), patch.object(maintenance, 'ROOT', root), \
                     patch.object(maintenance, 'candidates', return_value=[{'source': 'demo'}]), \
                     patch.object(maintenance.Gemini, 'generate_json', return_value=proposal):
                    maintenance.generate(out)
                self.assertEqual(json.loads((out / 'health.json').read_text())['status'], 'proposal rejected')
                self.assertFalse((out / 'proposal.json').exists())

    def test_proposal_round_trip_regression_fails_before_and_passes_after(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in maintenance.ALLOWED:
                (root / name).write_text('VALUE = 1\n')
            regression = ('import unittest\nfrom job_sources import VALUE\n'
                          'class RepairTest(unittest.TestCase):\n'
                          '    def test_value(self):\n'
                          '        self.assertEqual(VALUE, 200)\n')
            proposal = {'summary': 'repair fixture', 'edits': [
                {'path': 'job_sources.py', 'old': 'VALUE = 1', 'new': 'VALUE = 200'}],
                'regression_test': regression}
            out = root / 'output'
            with patch.object(maintenance, 'ROOT', root), \
                 patch.object(maintenance, 'candidates', return_value=[{'source': 'demo'}]), \
                 patch.dict('os.environ', {'BASE_SHA': 'a' * 40, 'GITHUB_RUN_ID': '123'}), \
                 patch.object(maintenance.Gemini, 'generate_json', return_value=proposal):
                maintenance.generate(out)
            saved = json.loads((out / 'proposal.json').read_text())
            self.assertTrue(saved['branch'].endswith('-123'))
            self.assertEqual(saved['base_sha'], 'a' * 40)
            self.assertEqual((root / 'job_sources.py').read_text(), 'VALUE = 1\n')
            name = maintenance.test_file(saved)
            (root / name).write_text(regression)
            before = subprocess.run([sys.executable, '-B', '-m', 'unittest', name[:-3]],
                                    cwd=root, capture_output=True, text=True)
            self.assertEqual(before.returncode, 1, before.stderr)
            self.assertIn('FAIL:', before.stderr)
            (root / name).unlink()
            for path, content in maintenance.validate(saved, root).items():
                (root / path).write_text(content)
            after = subprocess.run([sys.executable, '-B', '-m', 'unittest', 'discover'],
                                   cwd=root, capture_output=True, text=True)
            self.assertEqual(after.returncode, 0, after.stderr)
            self.assertIn('Ran 1 test', after.stderr)
