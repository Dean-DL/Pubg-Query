import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml
from app.bootstrap import initialize_config, existing_keys
from app import config
from app.guilds import load_group_registry


class BootstrapTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.password = '00' + secrets.token_urlsafe(20)
        self.keys = ['fake-' + secrets.token_urlsafe(25)]

    def tearDown(self):
        self.temp.cleanup()

    def test_missing_config_creates_all_required_files_with_string_password(self):
        created = initialize_config(self.root, self.password, self.keys)
        self.assertEqual(len(created), 6)
        content = yaml.safe_load((self.root/'config/config.yaml').read_text(encoding='utf-8'))
        self.assertEqual(content['admin_password'], self.password)
        self.assertEqual(existing_keys(self.root), self.keys)
        self.assertEqual(content['detection']['requests_per_minute'], 10)
        self.assertGreaterEqual(content['ledger']['sync_interval_hours'], 2)
        self.assertFalse((self.root/'config/BD_Accounts.txt').exists())

    def test_rerun_preserves_existing_configuration_rosters_groups_and_database(self):
        initialize_config(self.root, self.password, self.keys)
        (self.root/'config/accounts.txt').write_text('Original_Player\n', encoding='utf-8')
        (self.root/'config/groups.json').write_text('[{"key":"g0123456789abcdef","name":"Custom"}]', encoding='utf-8')
        db = self.root/'data/ledger.sqlite3'
        db.write_bytes(secrets.token_bytes(16))
        originals = {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        self.assertEqual(initialize_config(self.root, secrets.token_urlsafe(20), ['different-fake-key']), [])
        self.assertEqual(originals, {p: p.read_bytes() for p in originals})

    def test_empty_keys_are_rejected_without_replacing_files(self):
        with self.assertRaises(ValueError):
            initialize_config(self.root, self.password, [])
        self.assertFalse((self.root/'config').exists())
        (self.root/'config').mkdir()
        (self.root/'config/api_keys.txt').write_text('', encoding='utf-8')
        with self.assertRaises(ValueError):
            initialize_config(self.root, self.password, self.keys)
        self.assertFalse((self.root/'config/config.yaml').exists())

    def test_invalid_existing_yaml_is_not_overwritten(self):
        (self.root/'config').mkdir()
        path = self.root/'config/config.yaml'
        path.write_text('[]', encoding='utf-8')
        with self.assertRaises(ValueError):
            initialize_config(self.root, self.password, self.keys)
        self.assertEqual(path.read_text(), '[]')

    def test_initialized_files_load_without_starting_any_http_requests(self):
        initialize_config(self.root, self.password, self.keys)
        old_settings = dict(config.GLOBAL_CONFIG)
        old_keys = list(config.API_KEYS)
        old_accounts = {key: (value, list(value)) for key, value in config.ACCOUNT_LISTS.items()}
        try:
            with patch.object(config, 'CONFIG_DIR', str(self.root/'config')):
                config.load_config()
                self.assertEqual(config.API_KEYS, self.keys)
                self.assertEqual(config.GLOBAL_CONFIG['admin_password'], self.password)
                self.assertEqual(config.ACCOUNT_LISTS['hwx'][0][1], [])
        finally:
            config.GLOBAL_CONFIG.clear()
            config.GLOBAL_CONFIG.update(old_settings)
            config.API_KEYS[:] = old_keys
            load_group_registry(config.CONFIG_DIR)
            config.ACCOUNT_LISTS.clear()
            for key, (original, contents) in old_accounts.items():
                original[:] = contents
                config.ACCOUNT_LISTS[key] = original

    def test_comments_and_duplicate_key_inputs_do_not_create_fake_keys(self):
        with self.assertRaises(ValueError):
            initialize_config(self.root, self.password, ['#placeholder'])
        initialize_config(self.root, self.password, self.keys * 2)
        self.assertEqual(existing_keys(self.root), self.keys)

    def test_interactive_project_setup_initializes_ledger_and_reruns_without_reset(self):
        from tools import init_project
        from app.ledger.store import LedgerStore
        username = 'bootstrap_' + secrets.token_hex(5)
        ledger_password = '00' + secrets.token_urlsafe(20)
        prompts = [self.password, self.password, self.keys[0], ledger_password, ledger_password]
        arguments = ['init_project.py', '--root', str(self.root)]
        with patch('sys.argv', arguments), patch.dict('os.environ', {}, clear=True), \
             patch.object(init_project.getpass, 'getpass', side_effect=prompts), \
             patch('builtins.input', return_value=username), patch('builtins.print') as output:
            init_project.main()
            self.assertNotIn(ledger_password, str(output.call_args_list))
            self.assertNotIn(self.keys[0], str(output.call_args_list))
        store = LedgerStore(self.root/'data/ledger.sqlite3', self.root/'config/ledger.key')
        self.assertTrue(store.initialize())
        user, _ = store.login(username, ledger_password)
        self.assertTrue(user['is_super'])
        before = (self.root/'config/config.yaml').read_bytes()
        with patch('sys.argv', arguments), patch.dict('os.environ', {}, clear=True), \
             patch.object(init_project.getpass, 'getpass', side_effect=AssertionError('must not reset')), \
             patch('builtins.input', side_effect=AssertionError('must not prompt')), patch('builtins.print'):
            init_project.main()
        self.assertEqual(before, (self.root/'config/config.yaml').read_bytes())
        self.assertTrue(store.login(username, ledger_password)[0]['is_super'])