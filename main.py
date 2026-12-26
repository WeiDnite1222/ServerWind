import argparse
import asyncio
import logging
import sys
import threading
import os
from concurrent.futures import Future
from pathlib import Path
from queue import Empty, SimpleQueue
from typing import Callable

import discord
import dotenv
from discord import app_commands
from discord.ext import commands
from psygnal import SignalGroup, Signal

from constant import PROJECT_VERSION
from helpers.cf_helper import CloudflareHelper
from helpers.plugins import Plugin, PluginManager
from modules.logger import get_colorful_handler
from modules.shared import Helper, DCBaseTools, SimpleSettings


class DiscordServer(threading.Thread, DCBaseTools):
    def __init__(self, app, *, daemon: bool | None = None) -> None:
        super().__init__(daemon=daemon)
        self.app = app
        self.logger = logging.getLogger("ServerWind.Bot")
        self.intents = discord.Intents.default() | discord.Intents(message_content=True)
        self.token = os.getenv("DISCORD_TOKEN")

        self.client = commands.Bot(command_prefix="/", intents=self.intents)
        self.bot = self.client
        self.commands = {}

        # async
        self._sync_loop: asyncio.AbstractEventLoop | None = None
        self._sync_lock = asyncio.Lock()
        self._plugin_event_lock = threading.Lock()
        self._pending_plugin_events = []

        self.signals = self.Signals()
        self.signals.sync_commands.connect(self.request_sync)
        CloudflareHelper.register_command(self)

        @self.client.event
        async def on_ready():
            self.logger.info(f'Logged in as {self.client.user}')

            with self._plugin_event_lock:
                self._sync_loop = asyncio.get_running_loop()
                pending, self._pending_plugin_events = self._pending_plugin_events, []
            for event in pending:
                self.bot.dispatch(*event)
            await self.sync_commands()

        @self.bot.tree.error
        async def on_app_command_error(interaction, error):
            self.logger.error(
                "Application command failed",
                exc_info=error
            )

            if not interaction.response.is_done():
                await interaction.response.send_message(
                    "Internal server error.",
                    ephemeral=True
                )
            else:
                await interaction.followup.send(
                    "Internal server error.",
                    ephemeral=True
                )

        @self.bot.tree.command(
            name="hello",
            description="Send a greeting"
        )
        async def on_hello_command(interaction: discord.Interaction):
            await interaction.response.send_message(
                f'Hello, {interaction.user.name}!',
                ephemeral=True
            )

        @self.bot.tree.command(
            name="echo",
            description="Send an echo message"
        )
        @app_commands.describe(
            msg="The message you want to echo"
        )
        async def on_echo_command(interaction: discord.Interaction, msg: str):
            await interaction.response.send_message(
                msg,
                ephemeral=True
            )

        @self.bot.tree.command(
            name="where",
            description="Send a message about where you are"
        )
        async def on_where_command(interaction: discord.Interaction):
            if hasattr(interaction, 'guild'):
                url = await self.get_channel_url(interaction)
                await interaction.response.send_message(f'You are in server {interaction.guild.name} and channel {url}')
            else:
                await interaction.response.send_message(f'You are in private chat.')

        @self.bot.tree.command(
            name="help",
            description="List all available commands"
        )
        async def on_help_command(interaction: discord.Interaction):
            embed = discord.Embed(
                title="Available Commands",
                color=discord.Color.blue()
            )

            for command in self.bot.tree.walk_commands():
                if isinstance(command, app_commands.Group):
                    continue

                if command.guild_only and interaction.guild is None:
                    continue

                embed.add_field(
                    name=f"/{command.qualified_name}",
                    value=command.description,
                    inline=False
                )

            await interaction.response.send_message(
                content='This is a stub of the old help command. You can just type "/" to browse all available commands.',
                embed=embed,
                ephemeral=True
            )

        @self.bot.tree.command(name="plugin", description="Enable or disable a plugin (bot owner only)")
        @app_commands.describe(plugin="Plugin ID (group:id)", enabled="Enable or disable the plugin")
        async def on_plugin_command(interaction: discord.Interaction, plugin: str, enabled: bool):
            if not await self.bot.is_owner(interaction.user):
                await self.show_dc_error(interaction, "Permission denied.")
                return

            await interaction.response.defer(ephemeral=True)
            message = await self.app.request_plugin_change(plugin, enabled)
            await interaction.followup.send(message, ephemeral=True)

        @on_plugin_command.autocomplete("plugin")
        async def plugin_choices(interaction: discord.Interaction, current: str):
            if not await self.bot.is_owner(interaction.user):
                return []

            choices = []
            for item in self.app.plugin_manager.plugins.copy():
                key = f"{item.group}:{item.id}"
                if current.casefold() not in f"{key} {item.name}".casefold() or len(key) > 100:
                    continue

                state = "enabled" if item.enabled else "disabled"
                choices.append(app_commands.Choice(name=f"[{state}] {key}"[:100], value=key))
                if len(choices) == 25:
                    break

            return choices

        @self.bot.tree.command(
            name="restart",
            description="Restart a helper"
        )
        @app_commands.describe(
            helper="The helper to restart"
        )
        async def on_restart_command(
                interaction: discord.Interaction,
                helper: str
        ):
            if not await self.bot.is_owner(interaction.user):
                await self.show_dc_error(interaction, "Permission denied.")
                return

            await interaction.response.defer(ephemeral=True)

            result = await asyncio.to_thread(
                self.app.restart_helper,
                helper
            )

            if result:
                await interaction.followup.send(
                    f"Helper '{helper}' restarted.",
                    ephemeral=True
                )
            else:
                await self.show_dc_error(
                    interaction,
                    f"Failed to restart helper '{helper}'."
                )

        @self.bot.tree.command(
            name="list_helper",
            description="List all registered helpers and their status"
        )
        async def on_list_helper_command(interaction: discord.Interaction):
            statuses = self.app.helper_statuses()
            message = "\n".join(f"{name}: {status}" for name, status in statuses.items())
            await interaction.response.send_message(
                message or "No helpers registered.",
                ephemeral=True
            )

        @self.bot.tree.command(
            name="stop_helper",
            description="Stop specific helper"
        )
        @app_commands.describe(
            helper="Target helper to stop"
        )
        async def on_stop_helper_command(interaction: discord.Interaction, helper: str):
            if not await self.bot.is_owner(interaction.user):
                await self.show_dc_error(interaction, "Permission denied.")
                return

            if not self.app.contains_helper(helper):
                await interaction.response.send_message(
                    f"Helper '{helper}' not found.",
                    ephemeral=True
                )
                return

            result = await asyncio.to_thread(
                self.app.stop_helper(),
                helper
            )

            if not result:
                await self.show_dc_error(interaction, "Failed to stop helper.")
            else:
                await interaction.response.send_message(
                    f"Helper '{helper}' stopped.",
                    ephemeral=True
                )

        @self.bot.tree.command(
            name="start",
            description="Start a helper."
        )
        @app_commands.describe(
            helper="The name of the helper to start."
        )
        async def stop_helper(interaction: discord.Interaction, helper: str):
            if not await self.bot.is_owner(interaction.user):
                await self.show_dc_error(interaction, "Permission denied.")
                return

            if not self.app.contains_helper(helper):
                await self.show_dc_error(interaction, f"Helper \"{helper}\" not found.")
                return

            result = await asyncio.to_thread(
                lambda: self.app.start_helper(helper)
            )

            if not result:
                await self.show_dc_error(interaction, f"Helper \"{helper}\" failed to start.")
                return
            else:
                await interaction.response.send_message(f"Helper \"{helper}\" started.", ephemeral=True)

    class Signals(SignalGroup):
        sync_commands = Signal()

    def dispatch_plugin_event(self, name: str, *args):
        """Deliver startup events on first ready and later events on the bot loop."""
        with self._plugin_event_lock:
            loop = self._sync_loop
            if loop is None:
                self._pending_plugin_events.append((name, *args))
                return

        if loop.is_running():
            loop.call_soon_threadsafe(self.bot.dispatch, name, *args)
            if not self.app.plugin_manager.is_loading:
                self.signals.sync_commands.emit()

    def request_sync(self):
        loop = self._sync_loop

        if loop is not None and loop.is_running():
            asyncio.run_coroutine_threadsafe(
                self.sync_commands(), loop
            )

    async def sync_commands(self):
        async with self._sync_lock:
            self.logger.info("Registering command handlers...")
            try:
                synced = await self.bot.tree.sync()
            except Exception:
                self.logger.exception("Failed to sync commands.")
                return
            self.logger.info(f"Synced {len(synced)} commands")

    def run(self):
        if self.token is None:
            raise Exception('Discord bot token is required. Place it (DISCORD_TOKEN) in .env file.')

        self.client.run(self.token, log_handler=None)

DEFAULT_CONFIG = {
    "plugin": {
        "enabled": [],
        "initiated": False
    }
}

class App:
    def __init__(self):
        self.logger = logging.getLogger('ServerWind.Main')

        self.config = SimpleSettings(
            target=self.config_dir / 'root.yaml',
            defaults=DEFAULT_CONFIG
        )
        if self.config.exists():
            self.config.load()

        self.dc_server = DiscordServer(self, daemon=True)

        self.helpers: dict[str, Helper] = {}
        self.helper_factories: dict[str, Callable[[], Helper]] = {} # Store factories for creating helpers
        self._helper_lock = threading.RLock()
        self._restarting: set[str] = set()
        self._shutting_down = threading.Event()

        # Plugin support
        self._plugin_requests: SimpleQueue[tuple[str, bool, Future[str]]] = SimpleQueue()
        self.plugin_manager = PluginManager(self, config=self.config)
        self._register_plugin_apis()
        self.plugin_manager.signals.plugins_loaded.connect(self.on_plugins_loaded)
        self.plugin_manager.signals.plugin_state_changed.connect(self.on_plugin_state_changed)

    def _register_plugin_apis(self):
        register = self.plugin_manager.register_api
        register("app.version", lambda: PROJECT_VERSION)
        register("discord.get_bot", lambda: self.dc_server.bot)
        register("discord.request_sync", self.dc_server.request_sync)
        register("helpers.statuses", self.helper_statuses)
        register("helpers.is_running", self.is_helper_running)
        register("helpers.get_ready", self.get_ready_helper)
        register("plugins.statuses", self.plugin_statuses)

    def plugin_statuses(self) -> dict[str, bool]:
        return {f"{p.group}:{p.id}": p.enabled for p in self.plugin_manager.plugins.copy()}

    def on_plugins_loaded(self):
        if not self._shutting_down.is_set():
            self.logger.info("Loaded %d plugins", len(self.plugin_manager.plugins))
            self.dc_server.dispatch_plugin_event("plugins_loaded")

    def on_plugin_state_changed(self, plugin: Plugin):
        if not self._shutting_down.is_set():
            self.logger.info("Plugin %s:%s enabled=%s", plugin.group, plugin.id, plugin.enabled)
            self.dc_server.dispatch_plugin_event("plugin_state_changed", plugin)

    async def request_plugin_change(self, key: str, enabled: bool) -> str:
        # Plugin entry points must run on the App thread, not the Discord loop.
        result = Future()
        with self._helper_lock:
            if self._shutting_down.is_set():
                return "Server is shutting down."

            self._plugin_requests.put((key, enabled, result))

        return await asyncio.wrap_future(result)

    def _change_plugin(self, key: str, enabled: bool) -> str:
        matches = [p for p in self.plugin_manager.plugins if f"{p.group}:{p.id}" == key]

        if not matches:
            return "Plugin not found. Select a plugin from the suggestions."

        if len(matches) > 1:
            return "Duplicate plugin ID. Resolve the conflict before changing its state."

        plugin = matches[0]
        state = "enabled" if enabled else "disabled"
        saved = key in self.config["plugin"].get("enabled", [])

        if plugin.enabled == enabled and saved == enabled:
            return f"Plugin `{key}` is already {state}."

        if not self.plugin_manager.set_plugin_enabled(plugin, enabled):
            return f"Failed to change plugin `{key}`. Check the server logs."

        return f"Plugin `{key}` {state}."

    def main(self):
        self.logger.info("Working directory: {}".format(os.getcwd()))

        try:
            while self.dc_server.is_alive() and not self._shutting_down.is_set():
                try:
                    key, enabled, result = self._plugin_requests.get(timeout=0.5)
                except Empty:
                    continue

                if result.set_running_or_notify_cancel():
                    try:
                        result.set_result(self._change_plugin(key, enabled))
                    except Exception as error:
                        result.set_exception(error)
        except KeyboardInterrupt:
            self.logger.warning('User interrupted.')
        finally:
            self.logger.info("Server stopped.")

    def on_startup(self):
        self.logger.info("SeverHelper starting...")

        self.plugin_manager.signals.load_plugins.emit()

        self.logger.info("Starting Discord server...")
        self.dc_server.start()

        self.logger.info("Starting CF helper...")

        result = self.register_helper(
            "cloudflare-helper",
            lambda : CloudflareHelper(self, self.dc_server)
        )
        if not result:
            self.logger.warning("Failed to register Cloudflare helper.")
            return

        if not self.start_helper("cloudflare-helper"):
            self.logger.error("Failed to start Cloudflare helper.")

    @property
    def data_dir(self) -> Path:
        return Path.cwd() / "data"

    @property
    def config_dir(self) -> Path:
        return Path.cwd() / "config"

    @property
    def plugins_dir(self) -> Path:
        return Path.cwd() / "plugins"

    @property
    def resources_dir(self) -> Path:
        return Path.cwd() / "resources"

    @property
    def internal_plugins_dir(self) -> Path:
        return self.resources_dir / "internal"

    def on_shutdown(self):
        with self._helper_lock:
            self._shutting_down.set()
            while not self._plugin_requests.empty():
                _, _, result = self._plugin_requests.get_nowait()
                if result.set_running_or_notify_cancel():
                    result.set_result("Server is shutting down.")

        if not self.plugin_manager.shutdown_plugins():
            self.logger.error("Some plugins failed to shut down.")

        with self._helper_lock:
            helpers = list(self.helpers.items())

        for _, helper in helpers:
            helper.stop()

        for name, helper in helpers:
            result = self._wait_stopped(name, helper, 10)

            if not result:
                self.logger.error(f"Helper '{name}' reach timeout while stopping. Send SIGKILL if tool is still waiting it to stop.")

    def register_helper(self, name: str, factory: Callable[[], Helper]) -> bool:
        with self._helper_lock:
            if self._shutting_down.is_set() or name in self.helpers:
                return False

            self.helpers[name] = factory()
            self.helper_factories[name] = factory
            return True

    def contains_helper(self, name: str) -> bool:
        with self._helper_lock:
            return name in self.helpers

    def get_ready_helper(self, name: str) -> Helper | None:
        # In my original code, I don't actually think thoroughly about how to manage the helper lifecycle.
        # After asking codex, my brain got fried up to anything they changed.
        with self._helper_lock:
            helper = self.helpers.get(name)

            if (not self._shutting_down.is_set() and helper is not None
                    and helper.ready_event.is_set() and not helper.stop_event.is_set()):
                return helper

            return None

    def helper_statuses(self) -> dict[str, str]:
        statuses = {}
        with self._helper_lock:
            for name, helper in self.helpers.items():
                if name in self._restarting:
                    status = "restarting  🟡"
                elif not helper.is_alive():
                    status = "stopped  🔴"
                elif self._shutting_down.is_set() or helper.stop_event.is_set():
                    status = "stopping ➡️🔴"
                elif helper.ready_event.is_set():
                    status = "running  🟢"
                else:
                    status = "starting ➡️🟢"
                statuses[name] = status

        return statuses

    def is_helper_running(self, name: str) -> bool:
        with self._helper_lock:
            return name in self.helpers and self.helpers[name].is_alive()

    def start_helper(self, name: str, timeout: float = 10.0) -> bool:
        with self._helper_lock:
            helper = self.helpers.get(name)

            # Simply say is just an if condition to ensure
            # the helper is not shutting down, not restarting, not None, not already running, and not in stopping state...
            if (self._shutting_down.is_set() or name in self._restarting
                    or helper is None or helper.ident is not None
                    or helper.stop_event.is_set()):
                return False

            helper.start()

        return self._wait_ready(name, helper, timeout)

    def _wait_ready(self, name: str, helper: Helper, timeout: float) -> bool:
        if helper.startup_done.wait(timeout) and self.get_ready_helper(name) is helper:
            return True

        helper.stop()
        self.logger.error("Helper '{}' failed to initialize or timed out.".format(name))
        return False

    def _wait_stopped(self, name: str, helper: Helper, timeout: float) -> bool:
        if helper is threading.current_thread():
            return False

        if helper.is_alive():
            helper.join(timeout)

        if helper.is_alive():
            self.logger.warning(f"Helper '{name}' did not stop within {timeout} seconds.")
            return False

        return True

    def stop_helper(self, name: str, timeout: float = 10.0) -> bool:
        with self._helper_lock:
            helper = self.helpers.get(name)

            if name in self._restarting or helper is None or helper is threading.current_thread():
                return False

            helper.stop()

        return self._wait_stopped(name, helper, timeout)

    def restart_helper(self, name: str, timeout: float = 10.0) -> bool:
        with self._helper_lock:
            if self._shutting_down.is_set() or name in self._restarting:
                return False

            if name not in self.helper_factories:
                self.logger.warning(f"Helper with name '{name}' does not exist.")
                return False

            old = self.helpers[name]
            if old is threading.current_thread():
                return False

            factory = self.helper_factories[name]
            self._restarting.add(name)

        try:
            self.logger.warning(f"Restarting helper '{name}'...")
            old.stop()
            if not self._wait_stopped(name, old, timeout) or self._shutting_down.is_set():
                return False

            new = factory()
            with self._helper_lock:
                if self._shutting_down.is_set():
                    return False
                self.helpers[name] = new
                new.start()

            if not self._wait_ready(name, new, timeout):
                return False

            self.logger.info(f"Helper '{name}' started")
            return True
        except Exception:
            self.logger.exception("Failed to restart helper '%s'.", name)
            return False
        finally:
            with self._helper_lock:
                self._restarting.discard(name)

    def run(self):
        try:
            self.on_startup()
            self.main()
        finally:
            self.on_shutdown()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--debug', action='store_true', help='Enable debug mode')

    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        handlers=[get_colorful_handler()],
    )

    try:
        dotenv.load_dotenv(Path.cwd() / ".env")
    except Exception:
        raise Exception('Failed to load .env file. Create it before running.')

    application = App()
    application.run()
