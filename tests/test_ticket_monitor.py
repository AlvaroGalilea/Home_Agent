import unittest
from unittest import mock

from ticket_monitor.bot import Bot
from ticket_monitor.checker import CheckResult, evaluate
from ticket_monitor.monitor import Monitor
from ticket_monitor.storage import STATUS_AVAILABLE, STATUS_UNAVAILABLE, Storage

SOLD_OUT = "<html><body><h1>Concierto</h1><p>AGOTADO</p><script>var x='Comprar'</script></body></html>"
ON_SALE = "<html><body><h1>Concierto</h1><button class='buy'>Comprar entradas</button></body></html>"


class EvaluateTests(unittest.TestCase):
    def test_not_contains(self):
        self.assertFalse(evaluate(SOLD_OUT, "not_contains", "Agotado").available)
        self.assertTrue(evaluate(ON_SALE, "not_contains", "Agotado").available)

    def test_contains_ignores_scripts(self):
        self.assertFalse(evaluate(SOLD_OUT, "contains", "comprar").available)
        self.assertTrue(evaluate(ON_SALE, "contains", "comprar").available)

    def test_regex(self):
        self.assertTrue(evaluate(ON_SALE, "regex", r"comprar\s+entradas").available)
        self.assertFalse(evaluate(SOLD_OUT, "regex", r"comprar\s+entradas").available)

    def test_selector_with_text(self):
        self.assertTrue(evaluate(ON_SALE, "selector", "button.buy :: Comprar").available)
        self.assertFalse(evaluate(ON_SALE, "selector", "button.buy :: Agotado").available)
        self.assertFalse(evaluate(SOLD_OUT, "selector", "button.buy").available)

    def test_changed(self):
        first = evaluate(SOLD_OUT, "changed", "")
        self.assertFalse(first.available)
        self.assertFalse(evaluate(SOLD_OUT, "changed", "", first.fingerprint).available)
        self.assertTrue(evaluate(ON_SALE, "changed", "", first.fingerprint).available)

    def test_invalid_mode(self):
        with self.assertRaises(ValueError):
            evaluate(ON_SALE, "nope", "x")


class FakeChecker:
    def __init__(self):
        self.html = SOLD_OUT
        self.error = None

    def check(self, url, mode, pattern, fp=None):
        if self.error:
            raise self.error
        return evaluate(self.html, mode, pattern, fp)


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.storage = Storage(":memory:")
        self.checker = FakeChecker()
        self.sent = []
        self.monitor = Monitor(self.storage, self.checker, self.sent.append,
                               renotify_minutes=10, error_alert_threshold=3)
        self.event = self.storage.add_event("Concierto", "https://x.com", "not_contains", "Agotado", 60)

    def test_notifies_once_on_transition_and_renotifies_later(self):
        e = self.monitor.process_event(self.event, now=1000)
        self.assertEqual(e.status, STATUS_UNAVAILABLE)
        self.assertEqual(self.sent, [])

        self.checker.html = ON_SALE
        e = self.monitor.process_event(e, now=1100)
        self.assertEqual(e.status, STATUS_AVAILABLE)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("DISPONIBLES", self.sent[0])

        e = self.monitor.process_event(e, now=1200)
        self.assertEqual(len(self.sent), 1)
        e = self.monitor.process_event(e, now=1100 + 600)
        self.assertEqual(len(self.sent), 2)

        self.checker.html = SOLD_OUT
        e = self.monitor.process_event(e, now=1800)
        self.assertEqual(e.status, STATUS_UNAVAILABLE)
        self.assertIn("ya no", self.sent[-1])

    def test_error_alert_after_threshold(self):
        self.checker.error = ConnectionError("boom")
        e = self.event
        for i in range(4):
            e = self.monitor.process_event(e, now=1000 + i)
        self.assertEqual(e.error_count, 4)
        self.assertEqual(len(self.sent), 1)
        self.checker.error = None
        e = self.monitor.process_event(e, now=2000)
        self.assertEqual(e.error_count, 0)
        self.assertIn("vuelve a funcionar", self.sent[-1])

    def test_run_once_respects_interval_and_pause(self):
        self.assertEqual(self.monitor.run_once(now=10_000), 1)
        self.storage.update_event(self.event.id, last_checked=10_000)
        self.assertEqual(self.monitor.run_once(now=10_030), 0)
        self.storage.update_event(self.event.id, enabled=False, last_checked=0)
        self.assertEqual(self.monitor.run_once(now=20_000), 0)


class BotTests(unittest.TestCase):
    def setUp(self):
        self.storage = Storage(":memory:")
        self.monitor = mock.Mock()
        self.bot = Bot(mock.Mock(), self.storage, self.monitor, [42], default_interval=300, min_interval=30)

    def test_unauthorized_chat_is_rejected(self):
        self.assertIn("no autorizado", self.bot.handle_message(7, "/list"))
        self.assertIn("7", self.bot.handle_message(7, "/id"))
        self.assertEqual(self.storage.list_events(), [])

    def test_add_with_defaults_and_full(self):
        reply = self.bot.handle_message(42, "/add Concierto | https://x.com/e")
        self.assertIn("añadido", reply)
        e = self.storage.list_events()[0]
        self.assertEqual((e.mode, e.pattern, e.interval), ("not_contains", "Agotado", 300))

        self.bot.handle_message(42, "/add@MiBot Final | https://x.com/f | contains | Comprar | 120")
        e = self.storage.list_events()[1]
        self.assertEqual((e.mode, e.pattern, e.interval), ("contains", "Comprar", 120))

    def test_add_validation(self):
        self.assertIn("URL no válida", self.bot.handle_message(42, "/add A | ftp://x"))
        self.assertIn("no válido", self.bot.handle_message(42, "/add A | https://x.com | foo"))
        self.assertIn("mínimo", self.bot.handle_message(42, "/add A | https://x.com | contains | a | 5"))
        self.assertIn("necesita", self.bot.handle_message(42, "/add A | https://x.com | contains"))
        self.assertEqual(self.storage.list_events(), [])

    def test_pause_resume_interval_remove(self):
        self.bot.handle_message(42, "/add A | https://x.com")
        self.bot.handle_message(42, "/pause 1")
        self.assertFalse(self.storage.get_event(1).enabled)
        self.bot.handle_message(42, "/resume #1")
        self.assertTrue(self.storage.get_event(1).enabled)
        self.bot.handle_message(42, "/interval 1 90")
        self.assertEqual(self.storage.get_event(1).interval, 90)
        self.assertIn("No existe", self.bot.handle_message(42, "/remove 9"))
        self.bot.handle_message(42, "/remove 1")
        self.assertEqual(self.storage.list_events(), [])

    def test_non_command_is_ignored(self):
        self.assertIsNone(self.bot.handle_message(42, "hola"))


class TelegramAPITests(unittest.TestCase):
    def test_get_updates_separates_http_and_poll_timeout(self):
        from ticket_monitor.telegram_api import TelegramAPI
        session = mock.Mock()
        session.post.return_value.json.return_value = {"ok": True, "result": []}
        TelegramAPI("t", session=session).get_updates(offset=5, timeout=30)
        _, kwargs = session.post.call_args
        self.assertEqual(kwargs["timeout"], 40)
        self.assertEqual((kwargs["json"]["timeout"], kwargs["json"]["offset"]), (30, 5))


class ConfigTests(unittest.TestCase):
    def test_env_only_with_data_dir_outside_project(self):
        from ticket_monitor.config import load_config
        env = {"TELEGRAM_TOKEN": "t", "TELEGRAM_CHAT_IDS": "1, -2", "CHECK_INTERVAL": "120",
               "PORT": "8765", "DATA_DIR": "/var/lib/ticket-monitor"}
        with mock.patch.dict("os.environ", env, clear=True):
            cfg = load_config(None)
        self.assertEqual(cfg.allowed_chat_ids, [1, -2])
        self.assertEqual((cfg.default_interval, cfg.http_port), (120, 8765))
        self.assertTrue(cfg.db_path.replace("\\", "/").endswith("/var/lib/ticket-monitor/events.db"))

    def test_default_data_dir_is_in_home(self):
        import os
        from ticket_monitor.config import load_config
        with mock.patch.dict("os.environ", {"TELEGRAM_TOKEN": "t"}, clear=True), \
                mock.patch("os.path.expanduser", lambda p: p.replace("~", "/home/u")):
            cfg = load_config("no-existe.json")
        self.assertIn(os.path.join("share", "ticket-monitor"), cfg.data_dir)
        self.assertNotIn(os.getcwd(), cfg.data_dir)

    def test_chat_ids_tolerate_quotes_and_spaces(self):
        from ticket_monitor.config import _parse_chat_ids
        self.assertEqual(_parse_chat_ids(' "123456789" '), [123456789])
        self.assertEqual(_parse_chat_ids("'1' -2;3"), [1, -2, 3])
        with self.assertRaises(ValueError):
            _parse_chat_ids("abc")

    @unittest.skipIf(__import__("os").name == "nt", "solo Linux/Android")
    def test_previous_instance_is_terminated(self):
        import subprocess, sys, tempfile
        from pathlib import Path
        from ticket_monitor.__main__ import take_over_previous_instance
        old = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            with tempfile.TemporaryDirectory() as d:
                pid_file = Path(d) / "monitor.pid"
                pid_file.write_text(str(old.pid))
                take_over_previous_instance(pid_file)
                self.assertIsNotNone(old.wait(timeout=5))
                self.assertEqual(pid_file.read_text(), str(__import__("os").getpid()))
        finally:
            old.kill()

    def test_missing_token_and_bad_number(self):
        from ticket_monitor.config import load_config
        with mock.patch.dict("os.environ", {}, clear=True), self.assertRaises(ValueError):
            load_config(None)
        with mock.patch.dict("os.environ", {"TELEGRAM_TOKEN": "t", "PORT": "abc"}, clear=True), \
                self.assertRaises(ValueError):
            load_config(None)


class StatusServerTests(unittest.TestCase):
    def test_health_endpoint(self):
        import json
        import urllib.request
        from ticket_monitor.http_status import start_status_server
        storage = Storage(":memory:")
        storage.add_event("A", "https://x.com", "contains", "x", 60)
        server = start_status_server(storage, "127.0.0.1", 0)
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/health") as resp:
                data = json.loads(resp.read())
        finally:
            server.shutdown()
        self.assertEqual((data["status"], data["events"], data["active"]), ("ok", 1, 1))


if __name__ == "__main__":
    unittest.main()
