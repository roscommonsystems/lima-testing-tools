"""Shutdown must confirm exit before discarding the process handle."""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'regression_tests'))
from lima_process_manager import LimaProcessManager


class ProcessShutdownTests(unittest.TestCase):
    def setUp(self):
        self.manager = LimaProcessManager()
        self.process = Mock(pid=123)
        self.process.is_running.return_value = True
        self.manager.process = self.process
        self.manager.pid = 123

    def assert_tracked(self):
        self.assertIs(self.manager.process, self.process)
        self.assertEqual(self.manager.pid, 123)

    def test_termination_failure_retains_tracking_and_can_be_retried(self):
        self.process.terminate.side_effect = psutil.AccessDenied(123)
        self.assertIsNotNone(self.manager.close())
        self.assert_tracked()
        self.process.terminate.side_effect = None
        self.assertIsNone(self.manager.close())
        self.assertIsNone(self.manager.process)
        self.assertIsNone(self.manager.pid)

    def test_unreadable_process_state_retains_tracking(self):
        self.process.is_running.side_effect = psutil.AccessDenied(123)
        self.assertIsNotNone(self.manager.close())
        self.assert_tracked()

    def test_kill_is_followed_by_wait_before_tracking_is_cleared(self):
        def wait(timeout):
            self.assert_tracked()
            if self.process.wait.call_count == 1:
                raise psutil.TimeoutExpired(timeout, 123)
            return 0
        self.process.wait.side_effect = wait
        self.assertIsNone(self.manager.close())
        self.process.kill.assert_called_once()
        self.assertEqual(self.process.wait.call_count, 2)
        self.assertIsNone(self.manager.process)

    def test_kill_timeout_retains_tracking(self):
        self.process.wait.side_effect = psutil.TimeoutExpired(5, 123)
        self.assertIsNotNone(self.manager.close())
        self.assert_tracked()

    def test_kill_failure_retains_tracking(self):
        self.process.wait.side_effect = psutil.TimeoutExpired(5, 123)
        self.process.kill.side_effect = psutil.AccessDenied(123)
        self.assertIsNotNone(self.manager.close())
        self.assert_tracked()

    def test_process_that_already_exited_clears_tracking(self):
        self.process.is_running.return_value = False
        self.assertIsNone(self.manager.close())
        self.process.terminate.assert_not_called()
        self.assertIsNone(self.manager.process)

    def test_process_disappearing_during_shutdown_is_success(self):
        self.process.terminate.side_effect = psutil.NoSuchProcess(123)
        self.assertIsNone(self.manager.close())
        self.assertIsNone(self.manager.process)
