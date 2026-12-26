import asyncio
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock, call, patch

from main import App


class PluginEventTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        cwd = patch.object(Path, "cwd", return_value=Path(directory.name))
        cwd.start()
        self.addCleanup(cwd.stop)
        self.app = App()
        self.addCleanup(self.app.on_shutdown)
        self.dc = self.app.dc_server
        self.dc.bot.dispatch = Mock()
        self.dc.bot.tree.sync = AsyncMock(return_value=[])
        self.manager = self.app.plugin_manager
        folder = self.app.internal_plugins_dir / "demo"
        folder.mkdir(parents=True)
        (folder / "plugin.toml").write_text(
            'group="core"\nid="demo"\nversion="1.0.0"\n'
            'api_version=">=0.0.1"\nentrypoint="demo.py:start"\n',
            encoding="utf-8"
        )
        (folder / "demo.py").write_text(
            'def start(ctx):\n    ctx.on_cleanup(lambda: (ctx.data_dir / "stopped").touch())\n',
            encoding="utf-8"
        )

    async def test_plugin_can_use_host_apis_at_startup(self):
        entry = self.app.internal_plugins_dir / "demo" / "demo.py"
        entry.write_text(
            'def start(ctx):\n'
            '    bot = ctx.get_api("discord.get_bot")()\n'
            '    bot.demo_version = ctx.get_api("app.version")()\n'
            '    ctx.get_api("discord.request_sync")()\n',
            encoding="utf-8"
        )
        self.manager.load_plugins()
        api = self.manager.get_api
        self.assertTrue(self.dc.bot.demo_version)
        self.assertIn("plugins.statuses", api("launcher.apis.list")())
        self.assertEqual(api("plugins.statuses")(), {"core:demo": True})
        self.assertEqual(api("helpers.statuses")(), {})
        self.assertFalse(api("helpers.is_running")("missing"))
        self.assertIsNone(api("helpers.get_ready")("missing"))

    async def test_owner_can_toggle_and_persist_plugin(self):
        self.manager.load_plugins()
        command = self.dc.bot.tree.get_command("plugin")
        self.dc.bot.is_owner = AsyncMock(return_value=True)
        interaction = Mock()
        interaction.response.defer = AsyncMock()
        interaction.followup.send = AsyncMock()
        choices = await command._params["plugin"].autocomplete(interaction, "demo")
        self.assertEqual([item.value for item in choices], ["core:demo"])
        for enabled in (False, True):
            task = asyncio.create_task(command.callback(interaction, "core:demo", enabled))
            await asyncio.sleep(0)
            with patch.object(self.dc, "is_alive", side_effect=[True, False]):
                self.app.main()
            await asyncio.wait_for(task, 1)
            self.app.config.load()
            self.assertEqual(self.manager.plugins[0].enabled, enabled)
            self.assertEqual("core:demo" in self.app.config["plugin"]["enabled"], enabled)
            self.assertTrue(interaction.followup.send.await_args.kwargs["ephemeral"])

    async def test_non_owner_cannot_list_or_toggle_plugins(self):
        self.manager.load_plugins()
        command = self.dc.bot.tree.get_command("plugin")
        self.dc.bot.is_owner = AsyncMock(return_value=False)
        interaction = Mock()
        interaction.response.is_done.return_value = False
        interaction.response.send_message = AsyncMock()
        self.assertEqual(await command._params["plugin"].autocomplete(interaction, ""), [])
        with patch.object(self.app, "request_plugin_change") as change:
            await command.callback(interaction, "core:demo", False)
            change.assert_not_awaited()
        interaction.response.send_message.assert_awaited_once()
        self.assertTrue(self.manager.plugins[0].enabled)

    async def test_startup_ready_reconnect_and_shutdown(self):
        with patch.object(self.dc, "start"), patch.object(self.app, "register_helper", return_value=False):
            self.app.on_startup()
        plugin, = self.manager.plugins
        self.assertTrue(plugin.enabled)
        self.dc.bot.dispatch.assert_not_called()
        await self.dc.bot.on_ready()
        self.dc.bot.tree.sync.assert_awaited_once()
        await self.dc.bot.on_ready()
        self.assertEqual(self.dc.bot.dispatch.call_args_list, [
            call("plugin_state_changed", plugin), call("plugins_loaded")
        ])
        self.app.on_shutdown()
        await asyncio.sleep(0)
        self.assertFalse(plugin.enabled)
        self.assertTrue((self.app.data_dir / "plugins/core/demo/stopped").exists())
        self.assertEqual(self.dc.bot.dispatch.call_count, 2)

    async def test_reload_and_individual_change_sync_once_each(self):
        self.manager.load_plugins()
        await self.dc.bot.on_ready()
        self.dc.bot.dispatch.reset_mock()
        sync = Mock()
        self.dc.signals.sync_commands.connect(sync)
        self.manager.signals.reload_plugins.emit()
        await asyncio.sleep(0)
        sync.assert_called_once_with()
        self.dc.bot.dispatch.assert_called_with("plugins_loaded")
        plugin, = self.manager.plugins
        loop = asyncio.get_running_loop()
        received = loop.create_future()
        self.dc.bot.dispatch.side_effect = lambda *args: received.set_result(asyncio.get_running_loop())
        self.assertTrue(await asyncio.to_thread(self.manager.set_plugin_enabled, plugin, False))
        self.assertIs(await asyncio.wait_for(received, 1), loop)
        await asyncio.sleep(0)
        self.dc.bot.dispatch.assert_called_with("plugin_state_changed", plugin)
        self.assertEqual(sync.call_count, 2)
