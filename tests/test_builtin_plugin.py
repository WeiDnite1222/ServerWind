import unittest
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock, patch

from main import App


class BuiltinPluginTests(unittest.IsolatedAsyncioTestCase):
    async def test_test_plugin_lifecycle(self):
        source = Path(__file__).resolve().parents[1] / "resources/internal/test_plugin"
        with TemporaryDirectory() as root, patch.object(Path, "cwd", return_value=Path(root)):
            app = App()
            copytree(source, app.internal_plugins_dir / source.name)
            manager = app.plugin_manager
            bot = app.dc_server.bot
            manager.load_plugins()
            self.assertEqual(app.plugin_statuses(), {"serverwind:test": True})
            command = bot.tree.get_command("plugin_test")
            interaction = Mock()
            send = interaction.response.send_message = AsyncMock()
            bot.is_owner = AsyncMock(return_value=False)
            await command.callback(interaction)
            send.assert_awaited_once_with("Permission denied.", ephemeral=True)

            bot.is_owner.return_value = True
            await command.callback(interaction)
            self.assertIn("Enabled plugins: 1/1", send.await_args.args[0])
            self.assertTrue(send.await_args.kwargs["ephemeral"])

            manager.load_plugins()
            self.assertIsNot(bot.tree.get_command("plugin_test"), command)
            plugin, = manager.plugins
            self.assertTrue(manager.set_plugin_enabled(plugin, False))
            self.assertIsNone(bot.tree.get_command("plugin_test"))
            self.assertTrue(manager.set_plugin_enabled(plugin, True))
            self.assertIsNotNone(bot.tree.get_command("plugin_test"))
            app.on_shutdown()
            self.assertIsNone(bot.tree.get_command("plugin_test"))
