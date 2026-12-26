import asyncio
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import requests

from helpers.cf_helper import CloudflareHelper
from modules.shared import Helper
from main import App, DiscordServer


def response(status=200, text="", result=None):
    r = requests.Response()
    r.status_code = status
    r._content = text.encode()
    if result is not None:
        r.json = Mock(return_value={"result": result})
    return r


class CloudflareTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.cf = CloudflareHelper(SimpleNamespace(config_dir=Path(directory)), Mock())
        self.cf.logger = Mock()
        self.cf.config["doUpdate"] = True
        self.cf.config["domains"] = [{"name": "a.example"}, {"name": "b.example"}]
        self.get = self.enterContext(patch("helpers.cf_helper.requests.get"))
        self.put = self.enterContext(patch("helpers.cf_helper.requests.put"))

    def test_help_lists_actions_privately_without_a_code(self):
        interaction = SimpleNamespace(guild=Mock(), response=AsyncMock())
        asyncio.run(self.cf.handle_command(interaction, "help", None))

        send = interaction.response.send_message
        send.assert_awaited_once()
        self.assertTrue(send.await_args.kwargs["ephemeral"])
        for action in ("help", "update_ddns", "add_channel", "reload"):
            self.assertIn(f"/cf action:{action}", send.await_args.args[0])

    def test_partial_failure_retries_only_until_success(self):
        self.cf.config["timeout"] = 2.5
        ip = response(text="192.0.2.1\n")
        zone = response(result=[{"id": "zone"}])
        records = response(result=[
            {"name": "a.example", "type": "A", "id": "a"},
            {"name": "b.example", "type": "A", "id": "b"},
        ])
        self.get.side_effect = [ip, zone, records, ip, zone, records, ip]
        self.put.side_effect = [response(), response(503), response(), response()]
        self.cf.update_ddns()
        self.assertIsNone(self.cf.last_synced_ip)
        self.cf.update_ddns(force=False)
        self.assertEqual(self.cf.last_synced_ip, "192.0.2.1")
        self.cf.update_ddns(force=False)
        self.assertEqual(self.put.call_count, 4)
        for call in self.get.call_args_list + self.put.call_args_list:
            self.assertEqual(call.kwargs["timeout"], 2.5)

    def test_bad_ip_response_keeps_previous_ip(self):
        self.cf.ip = "192.0.2.1"
        self.get.side_effect = [response(503, "192.0.2.2"), response(text="error"), requests.Timeout()]
        for _ in range(3):
            self.cf.update_ddns()
            self.assertEqual(self.cf.ip, "192.0.2.1")
        self.put.assert_not_called()

    def test_startup_reads_ip_once_before_sleep(self):
        self.get.return_value = response(text="192.0.2.1")
        self.cf.config["refreshDDNSWhenStartup"] = False
        with patch.object(self.cf.stop_event, "wait", return_value=True):
            self.cf.run()
        self.get.assert_called_once()
        self.assertEqual(self.cf.ip, "192.0.2.1")
        self.put.assert_not_called()

    def test_startup_refresh_is_independent_of_periodic_updates(self):
        self.cf.config["doUpdate"] = False
        self.get.side_effect = [response(text="192.0.2.1"), response(text="192.0.2.2")]
        with patch.object(self.cf, "_update_records", return_value=True) as update:
            with patch.object(self.cf.stop_event, "wait", side_effect=[False, True]):
                self.cf.run()
            update.assert_called_once()
        self.assertEqual(self.cf.last_synced_ip, "192.0.2.1")
        self.assertEqual(self.cf.ip, "192.0.2.2")

    def test_stop_interrupts_wait_and_runs_hook_once(self):
        app = App()
        app.register_helper("cf", lambda: self.cf)
        waiting = threading.Event()
        wait = self.cf.stop_event.wait

        def wait_for_stop(seconds):
            waiting.set()
            return wait(seconds)

        self.cf.update_ddns = Mock()
        self.cf.on_shutdown = Mock()
        with patch.object(self.cf.stop_event, "wait", side_effect=wait_for_stop):
            self.assertTrue(app.start_helper("cf"))
            try:
                self.assertTrue(waiting.wait(2))
                self.assertTrue(app.stop_helper("cf", timeout=2))
            finally:
                app.on_shutdown()
        self.assertFalse(self.cf.is_alive())
        self.cf.on_shutdown.assert_called_once_with()
        self.cf.update_ddns.assert_called_once()

    def test_stop_hook_after_worker_error(self):
        self.cf.on_shutdown = Mock()
        with patch.object(self.cf, "run_helper", side_effect=RuntimeError("failed")):
            with self.assertRaisesRegex(RuntimeError, "failed"):
                self.cf.run()
        self.cf.on_shutdown.assert_called_once_with()

    def test_config_values(self):
        for invalid in (False, 0, -1, None, "5", float("inf"), float("nan")):
            self.cf.config["timeout"] = invalid
            self.assertEqual(self.cf.timeout, 10)
        for value, expected in [(123, "123"), (" test ", "test"), ("  ", None), (None, None)]:
            self.cf.config["ddnsBroadcastCode"] = value
            self.assertEqual(self.cf.get_broadcast_code(), expected)


class SyncTests(unittest.IsolatedAsyncioTestCase):
    class DummyApp:
        def __inti__(self):
            self.helpers: dict[str, Helper] = {}

    async def test_sync_requests_are_serialized(self):
        server = DiscordServer(self.DummyApp())
        calls = []

        async def sync():
            calls.append("start")
            await asyncio.sleep(0)
            calls.append("end")
            return []

        with patch.object(server.bot.tree, "sync", sync):
            await asyncio.gather(server.sync_commands(), server.sync_commands())
        self.assertEqual(calls, ["start", "end", "start", "end"])
