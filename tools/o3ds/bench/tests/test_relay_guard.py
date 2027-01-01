"""Exercise the relay control loop without opening sockets or emitting OS signals."""
import contextlib
import io
from pathlib import Path
import signal
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "host"))
import relay


class GuardTest(unittest.TestCase):
    def test_guard_interrupt_and_exit(self):
        with tempfile.TemporaryDirectory() as folder, contextlib.ExitStack() as stack:
            path = Path(folder) / "relay-events.log"
            stack.enter_context(patch.object(relay, "open", lambda name, *a, **kw:
                                             (Path(folder) / name).open(*a, **kw), create=True))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            stack.enter_context(patch.object(sys, "stdin", Mock(isatty=lambda: True)))
            stack.enter_context(patch.object(relay, "local_address", return_value="192.168.50.1"))
            register = stack.enter_context(patch.object(signal, "signal"))
            listener = stack.enter_context(patch.object(relay, "Relay"))
            server = listener.return_value.__enter__.return_value
            server.server_address = ("192.168.50.1", 8088)
            stack.enter_context(patch.object(relay, "stop_key", side_effect=[False, False, True]))

            def handle_request():
                if server.handle_request.call_count > 1:
                    return
                signum, handler = register.call_args.args
                self.assertEqual(signum, signal.SIGINT)
                handler(signum, None)
                self.assertNotIn("SIGINT received", path.read_text(encoding="utf-8"))

            server.handle_request.side_effect = handle_request
            self.assertEqual(relay.main(["192.168.50.22", "--guard"]), 0)
            self.assertEqual(server.handle_request.call_count, 2)
            register.assert_called_with(signal.SIGINT, register.return_value)
            events = path.read_text(encoding="utf-8")
            self.assertIn("LISTENING", events)
            self.assertIn("SIGINT received", events)
            self.assertIn("Stopped by Q", events)

    def test_handler_restored_on_start_failure(self):
        with patch.object(sys, "stdin", Mock(isatty=lambda: True)), \
                patch.object(relay.Guard, "event") as event, \
                patch.object(relay, "local_address", side_effect=OSError(99, "route")), \
                patch.object(signal, "signal") as register, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(relay.main(["192.168.50.22", "--guard"]), 1)
            register.assert_called_with(signal.SIGINT, register.return_value)
            self.assertIn("errno=99", event.call_args.args[0])

    def test_windows_keys(self):
        for key, expected in [("Q", True), ("й", True), ("x", False), ("\xe0Q", False)]:
            keyboard = Mock(kbhit=lambda: True, getwch=Mock(side_effect=list(key)))
            with self.subTest(key=key), patch.object(sys, "platform", "win32"), \
                    patch.dict(sys.modules, msvcrt=keyboard):
                self.assertEqual(relay.stop_key(), expected)
                self.assertEqual(keyboard.getwch.call_count, len(key))

    def test_noninteractive_guard_refused(self):
        with patch.object(sys, "stdin", io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                patch.object(signal, "signal") as register, self.assertRaises(SystemExit) as status:
            relay.main(["192.168.50.22", "--guard"])
        self.assertEqual(status.exception.code, 2)
        register.assert_not_called()
