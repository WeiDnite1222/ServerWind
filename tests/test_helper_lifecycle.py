import asyncio
import logging
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from helpers.cf_helper import CloudflareHelper
from main import App
from modules.shared import Helper


class Worker(Helper):
    def run_helper(self):
        self.stop_event.wait()


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.app = App()
        self.app.logger = Mock()
        self.addCleanup(self.app.on_shutdown)

    def test_failed_initialization_is_not_reported_as_success(self):
        failed = Worker()
        failed.on_startup = Mock(return_value=False)
        self.app.register_helper("test", Mock(side_effect=[Worker(), failed]))
        self.assertTrue(self.app.start_helper("test"))
        self.assertFalse(self.app.restart_helper("test"))
        self.assertIsNone(self.app.get_ready_helper("test"))
        self.assertTrue(failed.stop_event.is_set())

    def test_timeout_does_not_create_second_worker(self):
        release = threading.Event()
        entered = threading.Event()
        worker = Worker()

        def busy():
            entered.set()
            release.wait(3)

        worker.run_helper = busy
        factory = Mock(return_value=worker)
        self.app.register_helper("test", factory)
        self.addCleanup(release.set)
        self.assertTrue(self.app.start_helper("test"))
        self.assertTrue(entered.wait(1))
        self.assertFalse(self.app.restart_helper("test", timeout=0.01))
        factory.assert_called_once()
        release.set()
        self.app.on_shutdown()
        self.assertFalse(worker.is_alive())
        self.assertFalse(self.app.restart_helper("test"))

    def test_startup_timeout_stops_delayed_worker(self):
        release = threading.Event()
        worker = Worker()
        worker.on_startup = lambda: release.wait(2)
        worker.run_helper = Mock()
        self.addCleanup(release.set)
        self.app.register_helper("slow", lambda: worker)
        self.assertFalse(self.app.start_helper("slow", timeout=0.02))
        release.set()
        worker.join(1)
        worker.run_helper.assert_not_called()

    def test_overlapping_restart_does_not_block_other_helpers(self):
        worker = Worker()
        release = threading.Event()
        worker.run_helper = lambda: release.wait(3)
        factory = Mock(side_effect=[worker, Worker()])
        self.app.register_helper("busy", factory)
        self.app.register_helper("other", Worker)
        self.assertTrue(self.app.start_helper("busy"))
        self.assertTrue(self.app.start_helper("other"))
        results = []
        thread = threading.Thread(target=lambda: results.append(self.app.restart_helper("busy", 2)))
        thread.start()
        try:
            self.assertTrue(worker.stop_event.wait(1))
            self.assertEqual(self.app.helper_statuses(), {"busy": "restarting", "other": "running"})
            self.assertIsNotNone(self.app.get_ready_helper("other"))
            self.assertIsNone(self.app.get_ready_helper("busy"))
            self.assertFalse(self.app.restart_helper("busy"))
        finally:
            release.set()
            thread.join(3)
        self.assertEqual(results, [True])
        self.assertEqual(factory.call_count, 2)


class DiscordLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = App()
        self.app.logger = Mock()
        self.dc = self.app.dc_server
        self.dc._sync_loop = asyncio.get_running_loop()
        self.root = SimpleNamespace(config_dir=Path(self.enterContext(TemporaryDirectory())))
        self.addCleanup(self.app.on_shutdown)

    def helper(self):
        helper = CloudflareHelper(self.root, self.dc)
        helper.update_ddns = Mock()
        helper.handle_command = AsyncMock()
        return helper

    async def test_list_helper(self):
        command = self.dc.bot.tree.get_command("list_helper")
        interaction = Mock()
        send = interaction.response.send_message = AsyncMock()
        await command.callback(interaction)
        send.assert_awaited_once_with("No helpers registered.", ephemeral=True)

        self.app.register_helper("first", Worker)
        self.app.register_helper("second", Worker)
        self.assertTrue(await asyncio.to_thread(self.app.start_helper, "first"))
        await command.callback(interaction)
        send.assert_awaited_with("first: running\nsecond: stopped", ephemeral=True)

    async def test_same_command_dispatches_to_new_instance(self):
        name = "cloudflare-helper"
        self.app.register_helper(name, self.helper)
        command = self.dc.bot.tree.get_command("cf")
        self.assertTrue(await asyncio.to_thread(self.app.start_helper, name))
        old = self.app.get_ready_helper(name)
        interaction = Mock()
        await command.callback(interaction, "update_ddns")
        self.assertTrue(await asyncio.to_thread(self.app.restart_helper, name))
        new = self.app.get_ready_helper(name)
        self.assertIsNot(old, new)
        self.assertFalse(old.is_alive())
        self.assertIs(self.dc.bot.tree.get_command("cf"), command)
        await command.callback(interaction, "update_ddns")
        old.handle_command.assert_awaited_once()
        new.handle_command.assert_awaited_once()

    async def test_failed_save_only_broadcasts_to_committed_channels(self):
        helper = self.helper()
        helper.config["ddnsBroadcastCode"] = "test"
        self.assertTrue(helper.add_broadcast_channel("server", 1, "test")[0])
        original = helper.config.target.read_bytes()
        helper.logger.setLevel(logging.INFO)
        helper.logger.propagate = False
        channel = SimpleNamespace(guild=SimpleNamespace(name="server"), send=AsyncMock())

        def fail_save(*args, **kwargs):
            helper.logger.info("in flight")
            raise OSError("disk full")

        with patch.object(self.dc.client, "get_channel", return_value=channel) as lookup:
            with patch("modules.shared.yaml.safe_dump", side_effect=fail_save):
                result = await asyncio.to_thread(helper.add_broadcast_channel, "server", 2, "test")
            self.assertFalse(result[0])
            await asyncio.sleep(0)
            lookup.assert_called_once_with(1)
            channel.send.assert_awaited_once()
        self.assertEqual(helper.broadcast_snapshot(), {"server": {1}})
        self.assertEqual(helper.config.target.read_bytes(), original)

    async def test_parallel_additions_preserve_old_snapshot(self):
        helper = self.helper()
        helper.config["ddnsBroadcastCode"] = "test"
        helper.add_broadcast_channel("server", 1, "test")
        old = helper.broadcast_snapshot()
        results = await asyncio.gather(*(
            asyncio.to_thread(helper.add_broadcast_channel, "server", ch, "test")
            for ch in (2, 3, 4)
        ))
        self.assertTrue(all(ok for ok, _ in results))
        self.assertEqual(old, {"server": {1}})
        helper.config.load()
        self.assertEqual(helper.parse_allowed_broadcast_channels(), {"server": {1, 2, 3, 4}})
