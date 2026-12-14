from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from repo_maintainer.models import SafetyError
from repo_maintainer.monitor_execution import MonitorExecution


class SessionReadTests(unittest.TestCase):
    def test_session_open_uses_one_fresh_context_and_keeps_each_later_guard(self):
        binding = {"mode": "approval"}
        row = {"binding": binding, "status": "started", "max_attempts": 1}
        event = {"id": "event", "root_execution": row}
        registry = Mock()
        registry.load.return_value = {}
        registry.budget.return_value = {"requests_reserved_unknown": 0, "requests_remaining": 1}
        hub = SimpleNamespace(url="http://127.0.0.1", server_factory=lambda session: session)
        monitor = SimpleNamespace(hub=hub, root=Path.cwd(), root_rules=Mock(), _provider=Mock(),
                                  registries={"monitor": registry}, servers={})
        monitor.root_rules.current.return_value = {"settings": {"read_roots": ["."]}}
        owner = MonitorExecution(monitor)
        current = (event, SimpleNamespace(root=Path.cwd()), object(), object(), binding)
        session = SimpleNamespace(provider=SimpleNamespace(), task_planner=None)
        with patch.object(owner, "context", return_value=current) as context, \
             patch("repo_maintainer.local_ui.UISession", return_value=session) as new_session:
            self.assertIs(owner.session("monitor", event), session)
            self.assertEqual(context.call_count, 1)
            self.assertIs(new_session.call_args.kwargs["target_environment"], current[3])
            self.assertIs(new_session.call_args.kwargs["controller_binding"], binding)

            self.assertIs(owner.session("monitor", event), session)
            self.assertEqual(context.call_count, 2)
            source_guard = new_session.call_args.kwargs["source_guard"]
            source_guard()
            self.assertEqual(context.call_count, 3)
            session.provider.before_model()
            self.assertEqual(context.call_count, 4)
            registry.budget.assert_called_once()

            context.side_effect = SafetyError("fixture branch changed")
            for verify in (lambda: owner.session("monitor", event), source_guard, session.provider.before_model):
                with self.assertRaisesRegex(SafetyError, "fixture branch changed"):
                    verify()
            self.assertEqual(context.call_count, 7)
            registry.budget.assert_called_once()
            new_session.assert_called_once()
