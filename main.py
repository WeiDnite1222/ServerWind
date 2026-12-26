import argparse
import asyncio
import logging
import threading
import time
import os
from pathlib import Path
from signal import Signals

import discord
import dotenv
from discord import app_commands
from discord.ext import commands
from psygnal import SignalGroup, Signal

from helpers.cf_helper import CloudflareHelper
from helpers.plugins import PluginManager
from modules.logger import get_colorful_handler


class DiscordServer(threading.Thread):
    def __init__(self, *, daemon: bool | None = None) -> None:
        super().__init__(daemon=daemon)
        self.logger = logging.getLogger("ServerWind.Bot")
        self.intents = discord.Intents.default() | discord.Intents(message_content=True)
        self.token = os.getenv("DISCORD_TOKEN")

        self.client = commands.Bot(command_prefix="/", intents=self.intents)
        self.bot = self.client
        self.commands = {}

        # async
        self._sync_loop: asyncio.AbstractEventLoop | None = None

        self.signals = self.Signals()
        self.signals.sync_commands.connect(self.request_sync)

        @self.client.event
        async def on_ready():
            self.logger.info(f'Logged in as {self.client.user}')

            self._sync_loop = asyncio.get_running_loop()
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
                await interaction.response.send_message(f'You are in server {interaction.guild.name}')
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
                embed=embed,
                ephemeral=True
            )
            await interaction.response.send_message(
                "This is a stub of the old help command. You can just type \"/\" to browse all available commands."
            )

    class Signals(SignalGroup):
        sync_commands = Signal()

    def request_sync(self):
        loop = self._sync_loop

        if loop is not None and loop.is_running():
            asyncio.run_coroutine_threadsafe(
                self.sync_commands(), loop
            )

    async def sync_commands(self):
        self.logger.info("Registering command handlers...")
        synced = await self.bot.tree.sync()
        self.logger.info(f"Synced {len(synced)} commands")

    def run(self):
        if self.token is None:
            raise Exception('Discord bot token is required. Place it (DISCORD_TOKEN) in .env file.')

        self.client.run(self.token, log_handler=None)

        while True:
            time.sleep(1)

class App:
    def __init__(self):
        self.logger = logging.getLogger('ServerWind.Main')

        self.dc_server = DiscordServer(daemon=True)
        self.cf_helper = CloudflareHelper(self, self.dc_server)

        self.plugin_manager = PluginManager(self)

    def main(self):
        self.logger.info("Working directory: {}".format(os.getcwd()))

        # self.plugin_manager.load_plugins()

        try:
            while self.dc_server.is_alive():
                time.sleep(1)
        except KeyboardInterrupt:
            self.logger.warning('User interrupted.')
        finally:
            self.logger.info("Server stopped.")

    def on_startup(self):
        self.logger.info("SeverHelper starting...")

        self.logger.info("Starting Discord server...")
        self.dc_server.start()

        self.logger.info("Starting CF helper...")
        self.cf_helper.start()

    @property
    def config_dir(self) -> Path:
        return Path.cwd() / "config"

    def on_shutdown(self):
        pass

    def run(self):
        self.on_startup()
        self.main()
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

    app = App()
    app.run()
