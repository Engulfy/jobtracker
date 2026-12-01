import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import agent
import health
import maintenance
import research
import tracker
from test_web_discovery import html


class ResearchTests(unittest.TestCase):
    def setUp(self):
        self.clock = Mock(return_value=0)
        self.research = research.Research({}, tracker.eligible, self.clock)
        self.addCleanup(self.research.close)
        self.url = 'https://example.org/jobs/1'

    def discover(self):
        with patch.object(research.web, 'search_query', return_value=(
                [{'url': self.url, 'title': 'Software intern Singapore'}], 'bing')):
            return self.research.search_web('Singapore intern')

    def test_search_is_unverified_until_page_checked(self):
        result = self.discover()
        self.assertEqual(result['results'][0]['status'], 'unverified')
        self.assertEqual(self.research.verified, {})
        from test_web_discovery import posting
        with patch.object(research.web, 'fetch', return_value=(self.url, html(posting(validThrough='2099-01-01')))):
            result = self.research.verify_candidate(self.url)
        self.assertIn('verified', result['status'])
        self.assertEqual(len(self.research.verified), 1)

    def test_arbitrary_urls_and_budget_are_rejected(self):
        with self.assertRaises(ValueError):
            self.research.verify_candidate('http://127.0.0.1/')
        for _ in range(5):
            self.discover()
        with self.assertRaises(ValueError):
            self.discover()
        self.clock.return_value = 121
        with self.assertRaises(ValueError):
            self.research.verify_candidate(self.url)

    def test_blocked_or_unstructured_pages_never_verified(self):
        self.discover()
        with patch.object(research.web, 'fetch', return_value=(self.url, '<h1>Sign in</h1>')):
            self.research.verify_candidate(self.url)
        self.assertFalse(self.research.verified)
        self.assertIn('Unverified leads', self.research.report())

    def test_owner_reply_never_goes_to_channel(self):
        bot, telegram = Mock(), Mock(chat='@channel')
        bot.handle.return_value = 'Private reply'
        with patch.dict('os.environ', {'TELEGRAM_OWNER_CHAT_ID': '123'}):
            agent.process_update(bot, telegram, {'update_id': 1, 'message': {
                'chat': {'id': 123, 'type': 'private'}, 'text': '/research intern'}})
        telegram.send.assert_called_once_with('Private reply', chat_id='123')

    def test_model_claims_cannot_become_verified_jobs(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = agent.Store(Path(tmp))
            try:
                ai = Mock()
                ai.response.return_value = {'output': [{'type': 'message', 'content': 'Invented job'}]}
                result = agent.Agent(store, ai).research('Find internships')
                self.assertNotIn('Invented job', result)
                self.assertEqual(json.loads(store.setting('research_candidates')), [])
            finally:
                store.db.close()

    def test_research_tool_loop_queues_only_verified_evidence(self):
        from test_web_discovery import posting
        with tempfile.TemporaryDirectory() as tmp:
            store = agent.Store(Path(tmp))
            ai = Mock()
            ai.response.side_effect = [
                {'output': [{'type': 'function_call', 'name': 'search_web',
                             'arguments': '{"query":"Singapore intern"}', 'call_id': '1'}]},
                {'output': [{'type': 'function_call', 'name': 'verify_candidate',
                             'arguments': json.dumps({'url': self.url}), 'call_id': '2'}]},
                {'output': []}]
            try:
                with patch.object(research.web, 'search_query', return_value=(
                        [{'url': self.url, 'title': 'Intern'}], 'bing')), \
                     patch.object(research.web, 'fetch', return_value=(self.url, html(posting(validThrough='2099-01-01')))):
                    result = agent.Agent(store, ai).research('Find internships')
                self.assertIn(self.url, result)
                self.assertEqual(json.loads(store.setting('research_candidates'))[0]['url'], self.url)
            finally:
                store.db.close()


class MaintenanceTests(unittest.TestCase):
    def test_report_only_clears_stale_proposals_without_ai(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / 'output'
            out.mkdir()
            (out / 'proposal.json').write_text('{}')
            with patch.object(maintenance, 'ROOT', root), patch.dict('os.environ', {'GEMINI_API_KEY': ''}), \
                 patch.object(maintenance, 'Gemini') as ai:
                maintenance.generate(out)
            ai.assert_not_called()
            self.assertFalse((out / 'proposal.json').exists())
            self.assertEqual(json.loads((out / 'health.json').read_text())['status'], 'no persistent issue')

    def test_failure_streak_and_recovery(self):
        db = {}
        for i in range(3):
            health.observe(db, 'workday:demo', str(i), False, error='http_500')
        self.assertEqual(len(health.candidates(db)), 1)
        health.observe(db, 'workday:demo', '4', True, 10)
        self.assertFalse(health.candidates(db))
        self.assertEqual(db['maintenance_health']['workday:demo']['last_success'], '4')

    def test_edits_cannot_escape_scope_or_change_existing_tests(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'job_sources.py').write_text('VALUE = 1\n')
            proposal = {'summary': 'fix', 'edits': [{'path': 'job_sources.py', 'old': 'VALUE = 1',
                         'new': 'VALUE = 2'}], 'regression_test': 'import unittest\n'}
            output = maintenance.validate(proposal, root)
            self.assertIn('VALUE = 2', output['job_sources.py'])
            self.assertEqual((root / 'job_sources.py').read_text(), 'VALUE = 1\n')
            for forbidden in ('../agent.py', 'agent.py', '.github/workflows/agent.yml', 'test_agent.py'):
                proposal['edits'][0]['path'] = forbidden
                with self.assertRaises(ValueError):
                    maintenance.validate(proposal, root)

    def test_nonunique_edits_and_invalid_python_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'job_sources.py').write_text('VALUE = 1\n')
            p = {'summary': 'fix', 'edits': [{'path': 'job_sources.py', 'old': 'missing', 'new': 'ok'}],
                 'regression_test': 'import unittest\n'}
            with self.assertRaises(ValueError):
                maintenance.validate(p, root)
            p['edits'][0].update(old='VALUE = 1', new='broken (')
            with self.assertRaises(SyntaxError):
                maintenance.validate(p, root)


if __name__ == '__main__':
    unittest.main()
