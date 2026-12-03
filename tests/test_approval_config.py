"""Approval setup uses real temporary config files; desktop actions are mocked."""
import importlib
import json
import sys
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'regression_tests'))
from approval_tests import _common
import lima_backup
import lima_action_approver
import lima_test_packages
import lima_test_executor
from lima_approval_recovery import require_clean_approval_config
from lima_test_errors import TestSetupError, TestCleanupError


class ApprovalConfigTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.config = Path(temp.name, 'data', 'config.json')
        self.config.parent.mkdir()
        self.original = b'{ "ask_before_every_action": false, "other": "preserve" }\n'
        self.config.write_bytes(self.original)
        manager = Mock(install_path=temp.name, exe_full_path='LIMA.exe')
        manager.close.return_value = None
        manager.is_running.return_value = False
        manager.launch.return_value = True
        manager.refocus.return_value = True
        self.executor = Mock(process_manager=manager)
        self.user32 = Mock()
        self.user32.RegisterHotKey.return_value = True
        p = patch.object(_common.ctypes, 'WinDLL', return_value=self.user32)
        p.start()
        self.addCleanup(p.stop)
        for target in ('lima_backup.time.sleep', 'approval_tests._common.time.sleep',
                       'approval_tests._common.pyautogui'):
            p = patch(target)
            p.start()
            self.addCleanup(p.stop)

    def assert_enabled(self):
        self.assertIs(json.loads(self.config.read_text())['ask_before_every_action'], True)

    def test_enabled_before_launch_and_original_bytes_restored(self):
        self.executor.process_manager.launch.side_effect = lambda *args: self.assert_enabled() or True
        with _common.approval_config(self.executor):
            self.assertTrue(_common.ensure_approval_lima_ready(self.executor))
            self.assertEqual(json.loads(self.config.read_text())['other'], 'preserve')
        self.executor.process_manager.launch.assert_called_once()
        self.assertEqual(self.config.read_bytes(), self.original)

    def test_scenario_exception_still_restores_config(self):
        with self.assertRaisesRegex(ValueError, 'scenario failed'):
            with _common.approval_config(self.executor):
                raise ValueError('scenario failed')
        self.assertEqual(self.config.read_bytes(), self.original)

    def test_originally_missing_config_is_removed(self):
        self.config.unlink()
        with _common.approval_config(self.executor):
            self.assert_enabled()
        self.assertFalse(self.config.exists())

    def test_partial_setup_failure_restores_config(self):
        def failed_seed(*args, **kwargs):
            self.config.write_text('{}')
            raise OSError('write failed')
        with patch.object(_common, 'seed_config', side_effect=failed_seed):
            with self.assertRaisesRegex(TestSetupError, 'write failed'):
                with _common.approval_config(self.executor):
                    self.fail('Scenario must not start')
        self.assertEqual(self.config.read_bytes(), self.original)

    def test_failed_setting_readback_stops_before_launch(self):
        with patch.object(_common, 'read_lima_config', return_value={}):
            with self.assertRaisesRegex(RuntimeError, 'SETUP FAILED'):
                with _common.approval_config(self.executor):
                    self.fail('Scenario must not start')
        self.executor.process_manager.launch.assert_not_called()
        self.assertEqual(self.config.read_bytes(), self.original)

    def test_setting_changed_by_launch_is_a_setup_failure(self):
        def launch(*args):
            self.config.write_text('{"ask_before_every_action": false}')
            return True
        self.executor.process_manager.launch.side_effect = launch
        with self.assertRaisesRegex(RuntimeError, 'SETUP FAILED'):
            with _common.approval_config(self.executor):
                _common.ensure_approval_lima_ready(self.executor)
        self.executor.process_manager.refocus.assert_not_called()
        self.assertEqual(self.config.read_bytes(), self.original)

    def test_close_failure_prevents_config_changes(self):
        self.executor.process_manager.close.return_value = 'still running'
        with self.assertRaisesRegex(TestCleanupError, 'CLEANUP FAILED'):
            with _common.approval_config(self.executor):
                self.fail('Scenario must not start')
        self.assertEqual(self.config.read_bytes(), self.original)

    def test_failed_shutdown_stops_following_tests_with_real_process_manager(self):
        from lima_process_manager import LimaProcessManager
        manager = LimaProcessManager()
        manager.install_path = self.executor.process_manager.install_path
        old_process = Mock(pid=123)
        old_process.is_running.return_value = True
        old_process.terminate.side_effect = OSError('termination denied')
        manager.process, manager.pid = old_process, 123
        self.executor.process_manager = manager
        following = Mock()
        def run(executor):
            with _common.approval_config(executor):
                self.fail('Must not enter scenario while old LIMA is running')
        with self.assertRaisesRegex(TestCleanupError, 'closing LIMA'):
            self.run_package(run, following)
        following.assert_not_called()
        self.assertIs(manager.process, old_process)
        self.assertEqual(manager.pid, 123)
        self.assertEqual(self.config.read_bytes(), self.original)
        self.assertFalse(self.executor.add_test_result.call_args.kwargs['retried'])

    def test_seed_shutdown_failure_never_writes_config_and_stops_run(self):
        import itertools
        self.executor.process_manager.close.side_effect = itertools.chain(
            [None, 'still running'], itertools.repeat(None))
        following = Mock()
        def run(executor):
            with _common.approval_config(executor):
                self.fail('Scenario must not start')
        with patch.object(lima_backup, 'read_config') as read, self.assertRaises(TestCleanupError):
            self.run_package(run, following)
        read.assert_not_called()
        following.assert_not_called()
        self.assertEqual(self.config.read_bytes(), self.original)

    def test_keyboard_relaunch_shutdown_failure_never_refocuses_old_lima(self):
        from lima_process_manager import LimaProcessManager
        from approval_tests import test_50_answer_keys as keys
        manager = LimaProcessManager()
        manager.install_path = self.executor.process_manager.install_path
        manager.exe_full_path = 'LIMA.exe'
        old_process = Mock(pid=123)
        old_process.is_running.return_value = True
        old_process.terminate.side_effect = OSError('termination denied')
        manager.process, manager.pid = old_process, 123
        manager.launch = Mock(return_value=True)
        manager.refocus = Mock(return_value=True)
        self.executor.process_manager = manager
        self.config.write_text(json.dumps({'ask_before_every_action': True}))
        with patch.object(_common, 'ensure_approval_lima_ready',
                          wraps=_common.ensure_approval_lima_ready) as readiness:
            with self.assertRaisesRegex(TestCleanupError, 'termination denied'):
                keys._relaunch_lima(self.executor)
            readiness.assert_not_called()
        manager.launch.assert_not_called()
        manager.refocus.assert_not_called()
        self.assertIs(manager.process, old_process)
        self.assertEqual(manager.pid, 123)

    def test_keyboard_relaunch_success_starts_a_new_lima(self):
        from approval_tests import test_50_answer_keys as keys
        self.config.write_text(json.dumps({'ask_before_every_action': True}))
        self.assertIsNone(keys._relaunch_lima(self.executor))
        self.executor.process_manager.launch.assert_called_once()
        self.executor.process_manager.refocus.assert_called_once()

    def test_failed_shutdown_during_restore_keeps_backup_and_does_not_write(self):
        with patch.object(lima_backup.FileBackup, 'restore') as restore:
            with self.assertRaisesRegex(TestCleanupError, 'still running'):
                with _common.approval_config(self.executor):
                    seeded = self.config.read_bytes()
                    self.executor.process_manager.close.return_value = 'still running'
            restore.assert_not_called()
        self.assertEqual(self.config.read_bytes(), seeded)
        recovery = self.config.parent / '.lima-approval-backup'
        self.assertEqual((recovery / 'config.json').read_bytes(), self.original)

    def test_package_cleanup_shutdown_failure_stops_retry_and_following_tests(self):
        following = Mock()
        self.executor.process_manager.close.return_value = 'still running'
        def run(executor):
            executor.add_test_result('scenario', 'PASSED', 'worked')
        with self.assertRaises(TestCleanupError):
            self.run_package(run, following)
        following.assert_not_called()
        result = self.executor.add_test_result.call_args
        self.assertEqual(result.args[1], 'FAILED')
        self.assertFalse(result.kwargs['retried'])

    def test_incomplete_snapshot_never_becomes_a_recovery_backup(self):
        real_open = Path.open
        for failure in ('write', 'flush', 'fsync', 'verify', 'rename'):
            with self.subTest(failure=failure):
                def open_snapshot(path, mode='r', *args, **kwargs):
                    handle = real_open(path, mode, *args, **kwargs)
                    if mode != 'wb' or '.lima-approval-staging-' not in str(path):
                        return handle
                    wrapper = Mock(wraps=handle)
                    wrapper.__enter__ = Mock(return_value=wrapper)
                    wrapper.__exit__ = Mock(side_effect=lambda *args: handle.close())
                    if failure == 'write':
                        def partial_write(data):
                            handle.write(data[:10])
                            raise OSError('disk full')
                        wrapper.write.side_effect = partial_write
                    elif failure == 'flush':
                        wrapper.flush.side_effect = OSError('flush failed')
                    return wrapper

                with patch.object(Path, 'open', open_snapshot), \
                     patch.object(_common.os, 'fsync', side_effect=OSError('fsync failed')
                                  if failure == 'fsync' else None), \
                     patch.object(Path, 'read_bytes', return_value=b'corrupt') if failure == 'verify' else nullcontext(), \
                     patch.object(_common.os, 'rename', side_effect=OSError('rename failed')) if failure == 'rename' else nullcontext(), \
                     patch.object(_common, 'seed_config') as seed:
                    with self.assertRaises(TestSetupError):
                        with _common.approval_config(self.executor):
                            self.fail('Scenario must not start')
                    seed.assert_not_called()
                self.assertEqual(self.config.read_bytes(), self.original)
                self.assertEqual(list(self.config.parent.iterdir()), [self.config])
                # No stale recovery marker blocks the next clean invocation.
                with _common.approval_config(self.executor):
                    self.assert_enabled()

    def test_only_verified_snapshot_is_published_before_seeding(self):
        def seed(executor, **settings):
            recovery = self.config.parent / '.lima-approval-backup'
            self.assertEqual((recovery / 'config.json').read_bytes(), self.original)
            self.assertTrue((recovery / 'snapshot-ready').is_file())
            lima_backup.seed_config(executor, **settings)
        with patch.object(_common, 'seed_config', side_effect=seed):
            with _common.approval_config(self.executor):
                self.assert_enabled()

    def test_unverified_legacy_backup_never_recommends_overwriting_live_config(self):
        recovery = self.config.parent / '.lima-approval-backup'
        recovery.mkdir()
        (recovery / 'config.json').write_bytes(self.original[:10])
        with self.assertRaisesRegex(TestCleanupError, 'Do not copy it over the live config'):
            require_clean_approval_config(self.executor.process_manager.install_path)

    def test_recovery_blocks_entire_run_before_launch_or_sweeps(self):
        (self.config.parent / '.lima-approval-backup').mkdir()
        executor = lima_test_executor.LimaTestExecutor()
        executor.process_manager = self.executor.process_manager
        executor.action_approver = Mock()
        with patch.object(lima_test_executor, 'minimize_all_other_windows'), \
             patch.object(lima_test_executor, 'pyautogui', Mock(size=Mock(return_value=(100, 100)))), \
             patch.object(lima_test_executor, 'initialize_openrouter_api_key', return_value=True), \
             patch.object(executor, '_test_lima_discovery', return_value=True), \
             patch.object(executor, '_test_lima_launch') as launch, \
             patch.object(executor, '_test_no_console_window') as first_check, \
             patch.object(executor, '_test_settings_file_persistence') as persistence, \
             patch.object(executor, '_test_all_tools') as tools, \
             patch.object(executor, '_test_all_voices') as voices, \
             patch.object(executor, '_test_all_models') as models, \
             patch.object(executor, '_test_all_packages') as packages, \
             patch.object(executor, '_msgbox'), \
             patch.object(executor, 'print_summary'):
            self.assertFalse(executor.run_tests())
        for operation in (launch, first_check, persistence, tools, voices, models, packages):
            operation.assert_not_called()
        executor.action_approver.stop.assert_called_once()
        self.assertEqual(self.config.read_bytes(), self.original)

    def test_shared_readiness_accepts_normal_config_for_feature_and_ai_tests(self):
        from feature_tests import _common as features
        from ai_tool_tests import _common as ai_tools
        for settings in ({'ask_before_every_action': False}, {}):
            for readiness in (features.ensure_lima_ready, ai_tools.ensure_lima_ready):
                with self.subTest(settings=settings, readiness=readiness):
                    self.config.write_text(json.dumps(settings))
                    self.assertTrue(readiness(self.executor))

    def test_approval_readiness_rejects_normal_config_before_launch(self):
        with self.assertRaises(TestSetupError):
            _common.ensure_approval_lima_ready(self.executor)
        self.executor.process_manager.launch.assert_not_called()

    def test_restore_failure_is_not_a_pass(self):
        with patch.object(lima_backup.FileBackup, 'restore', return_value=(False, 'locked')):
            with self.assertRaisesRegex(RuntimeError, 'CLEANUP FAILED.*locked'):
                with _common.approval_config(self.executor):
                    self.assert_enabled()

    def run_package(self, *runs):
        from types import SimpleNamespace
        modules = [SimpleNamespace(__name__=f'test_{i}', RESULT_NAME=f'test {i}', run=run)
                   for i, run in enumerate(runs)]
        with patch.object(lima_test_packages, 'discover_test_modules', return_value=(modules, [])), \
             patch.object(lima_test_packages, '_crash_log', return_value={}), \
             patch.object(lima_test_packages, '_crash_evidence', return_value=None), \
             patch.object(lima_test_packages, 'RETRY_FAILED_TESTS', 1):
            lima_test_packages.run_test_package(
                self.executor, SimpleNamespace(__name__='approval_tests'), 'Approval', 'approval')

    def test_transient_restore_failure_stops_retry_and_following_tests(self):
        attempts = []
        following = Mock()
        real_restore = lima_backup.FileBackup.restore
        restores = []
        def restore(backup):
            restores.append(backup)
            if len(restores) == 1:
                return False, 'locked'
            return real_restore(backup)
        def run(executor):
            attempts.append(True)
            with _common.approval_config(executor, answer_hotkeys=True):
                executor.add_test_result('approval scenario', 'PASSED', 'worked')
        with patch.object(lima_backup.FileBackup, 'restore', restore):
            with self.assertRaisesRegex(TestCleanupError, 'locked'):
                self.run_package(run, following)
        self.assertEqual(len(attempts), 1)
        following.assert_not_called()
        result = self.executor.add_test_result.call_args
        self.assertEqual(result.args[1], 'FAILED')
        self.assertFalse(result.kwargs['retried'])
        recovery = self.config.parent / '.lima-approval-backup'
        self.assertEqual((recovery / 'config.json').read_bytes(), self.original)
        # A new invocation must refuse the contaminated config, even with a new executor.
        with patch.object(_common, 'backup_data') as backup:
            with self.assertRaisesRegex(TestCleanupError, 'unresolved approval config backup'):
                with _common.approval_config(self.executor):
                    self.fail('Scenario must not start')
            backup.assert_not_called()
        # The durable file is sufficient to recover after losing all in-memory backups.
        self.config.write_bytes((recovery / 'config.json').read_bytes())
        self.assertEqual(self.config.read_bytes(), self.original)

    def test_setup_failure_is_not_retried_but_clean_tests_can_continue(self):
        run = Mock()
        def setup_failure(executor):
            with _common.approval_config(executor):
                run()
        following = Mock(side_effect=lambda executor: executor.add_test_result('next', 'PASSED', 'ok'))
        with patch.object(_common, 'seed_config', side_effect=OSError('write failed')) as seed:
            self.run_package(setup_failure, following)
        seed.assert_called_once()
        run.assert_not_called()
        following.assert_called_once()
        result = self.executor.add_test_result.call_args_list[0]
        self.assertEqual(result.args[1], 'FAILED')
        self.assertFalse(result.kwargs['retried'])
        self.assertEqual(self.config.read_bytes(), self.original)
        self.assertFalse((self.config.parent / '.lima-approval-backup').exists())

    def test_scenario_failure_can_still_retry_with_original_config(self):
        attempts = []
        def run(executor):
            self.assertEqual(self.config.read_bytes(), self.original)
            with _common.approval_config(executor):
                attempts.append(True)
                executor.add_test_result('scenario', 'FAILED' if len(attempts) == 1 else 'PASSED', 'outcome')
        self.run_package(run)
        self.assertEqual(len(attempts), 2)
        result = self.executor.add_test_result.call_args
        self.assertEqual(result.args[1], 'PASSED')
        self.assertTrue(result.kwargs['retried'])
        self.assertEqual(self.config.read_bytes(), self.original)

    def test_missing_original_and_cleanup_exception_keep_recovery_marker(self):
        self.config.unlink()
        with patch.object(_common, 'close_lima_and_restore', side_effect=OSError('locked')):
            with self.assertRaisesRegex(TestCleanupError, 'locked'):
                with _common.approval_config(self.executor):
                    self.assert_enabled()
        self.assertTrue((self.config.parent / '.lima-approval-backup' / 'config-was-missing').exists())

    def test_launch_config_failure_is_not_swallowed_by_approval_modules(self):
        module = importlib.import_module('approval_tests.test_10_deny_stops_action')
        with patch.object(module, 'manual_approvals', side_effect=nullcontext), \
             patch.object(_common, 'cleanup'), \
             patch.object(module, '_run_case', side_effect=TestSetupError('SETUP FAILED: config changed')):
            self.run_package(module.run)
        result = self.executor.add_test_result.call_args
        self.assertEqual(result.args[1], 'FAILED')
        self.assertFalse(result.kwargs['retried'])

    def test_test_bindings_are_temporary_and_probes_are_released(self):
        with _common.approval_config(self.executor, answer_hotkeys=True):
            config = json.loads(self.config.read_text())
            self.assertEqual(config['approve_action_hotkey'], {'modifier': 'ctrl+alt+shift', 'key': 'f11'})
            self.assertEqual(config['deny_action_hotkey'], {'modifier': 'ctrl+alt+shift', 'key': 'f12'})
        self.assertEqual(self.user32.UnregisterHotKey.call_count, 2)
        self.assertEqual(self.config.read_bytes(), self.original)

    def test_occupied_test_binding_uses_another_key(self):
        self.user32.RegisterHotKey.side_effect = [False, True, True]
        with patch.object(_common.ctypes, 'get_last_error', return_value=1409):
            bindings = _common._test_answer_hotkeys(self.executor)
        self.assertEqual(bindings['approve_action_hotkey']['key'], 'f12')
        self.assertEqual(bindings['deny_action_hotkey']['key'], 'f9')
        self.assertEqual(self.user32.UnregisterHotKey.call_count, 2)

    def test_first_four_occupied_uses_supported_fallback_keys(self):
        self.user32.RegisterHotKey.side_effect = [False] * 4 + [True, True]
        with patch.object(_common.ctypes, 'get_last_error', return_value=1409):
            bindings = _common._test_answer_hotkeys(self.executor)
        self.assertEqual(bindings['approve_action_hotkey']['key'], 'f8')
        self.assertEqual(bindings['deny_action_hotkey']['key'], 'f7')
        self.assertEqual(self.user32.UnregisterHotKey.call_count, 2)

    def test_exhaustion_never_probes_unsupported_function_keys(self):
        self.user32.RegisterHotKey.return_value = False
        with patch.object(_common.ctypes, 'get_last_error', return_value=1409):
            with self.assertRaises(TestSetupError):
                _common._test_answer_hotkeys(self.executor)
        probed = [call.args[3] for call in self.user32.RegisterHotKey.call_args_list]
        self.assertEqual(set(probed), set(range(0x70, 0x7C)))

    def test_all_bindings_occupied_fails_setup_and_restores_config(self):
        self.user32.RegisterHotKey.return_value = False
        with patch.object(_common.ctypes, 'get_last_error', return_value=1409):
            with self.assertRaisesRegex(RuntimeError, 'SETUP FAILED: no two available'):
                with _common.approval_config(self.executor, answer_hotkeys=True):
                    self.fail('Scenario must not start')
        self.assertEqual(self.config.read_bytes(), self.original)
        self.user32.UnregisterHotKey.assert_not_called()

    def test_other_lima_binding_is_not_reused(self):
        self.config.write_text(json.dumps({'quick_input_hotkey': {
            'modifier': 'shift+ctrl+alt', 'key': 'f11'}}))
        bindings = _common._test_answer_hotkeys(self.executor)
        self.assertEqual(bindings['approve_action_hotkey']['key'], 'f12')
        self.assertEqual(bindings['deny_action_hotkey']['key'], 'f9')

    def test_unexpected_probe_error_is_reported(self):
        self.user32.RegisterHotKey.return_value = False
        with patch.object(_common.ctypes, 'get_last_error', return_value=5):
            with self.assertRaisesRegex(RuntimeError, 'Windows error 5'):
                _common._test_answer_hotkeys(self.executor)

    def test_hotkey_answer_reads_the_tested_instance_config(self):
        self.config.write_text(json.dumps({'deny_action_hotkey': {
            'modifier': 'ctrl+alt+shift', 'key': 'f12'}}))
        with patch.object(lima_action_approver, 'pyautogui') as keyboard, \
             patch.object(lima_action_approver, '_wait_until_closed', return_value=True):
            self.assertTrue(lima_action_approver.answer_action_prompt(
                123, False, via=lima_action_approver.VIA_HOTKEY,
                install_path=self.executor.process_manager.install_path))
        keyboard.hotkey.assert_called_once_with('ctrl', 'alt', 'shift', 'f12')

    def test_every_approval_module_runs_with_config_and_restores_it(self):
        modules = ('test_10_deny_stops_action', 'test_20_deny_with_replacement',
                   'test_30_waits_for_answer', 'test_40_lima_asks_question',
                   'test_50_answer_keys')
        for name in modules:
            with self.subTest(module=name):
                module = importlib.import_module(f'approval_tests.{name}')
                scenario = '_safe_run_case' if name == 'test_50_answer_keys' else '_run_case'
                def outcome(*args):
                    self.assert_enabled()
                    if name == 'test_40_lima_asks_question':
                        return module.TEST_PASSED, 'checked'
                    return True, 'checked'
                with patch.object(module, 'manual_approvals', side_effect=nullcontext), \
                     patch.object(_common, 'cleanup'), \
                     patch.object(module, scenario, side_effect=outcome) as run:
                    if name == 'test_50_answer_keys':
                        with patch.object(module, 'get_answer_hotkeys', return_value={
                                'approve': ['ctrl', 'alt', 'y'], 'deny': ['ctrl', 'alt', 'n']}):
                            module.run(self.executor)
                        self.assertEqual(run.call_count, 4)
                    else:
                        module.run(self.executor)
                        run.assert_called_once()
                self.assertEqual(self.config.read_bytes(), self.original)


if __name__ == '__main__':
    unittest.main()
