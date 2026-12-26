import threading
from copy import deepcopy
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
import discord
import yaml

class SimpleSettings:
    def __init__(self, target: Path, defaults: dict | None=None):
        self._settings = deepcopy(defaults) or {}
        self.defaults = deepcopy(defaults or {})
        self.target: Path = target

    def save(self):
        self.target.parent.mkdir(parents=True, exist_ok=True)
        temp = NamedTemporaryFile("w", dir=self.target.parent, encoding="utf-8", delete=False)
        try:
            with temp:
                yaml.safe_dump(self._settings, temp, allow_unicode=True)
            Path(temp.name).replace(self.target)
        finally:
            Path(temp.name).unlink(missing_ok=True)

    def load(self):
        with self.target.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f)

        if data is None:
            data = {}

        if not isinstance(data, dict):
            raise TypeError("Expected a dictionary.")

        self._settings = data

    def exists(self):
        return self.target.exists()

    def __getitem__(self, key):
        if key not in self._settings:
            return self.defaults[key]

        return self._settings[key]

    def get(self, key, fallback: Any = None):
        return self._settings.get(
            key, self.defaults.get(key, fallback)
        )

    def get_default(self, key):
        return self.defaults[key]

    def __setitem__(self, key, value):
        self._settings[key] = value

    def replace(self, config: dict):
        self._settings = config

    def copy(self) -> dict:
        return deepcopy(self._settings)

    def __contains__(self, key):
        return key in self._settings


class Helper(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.stop_event = threading.Event()
        self.ready_event = threading.Event()
        self.startup_done = threading.Event()

    def on_startup(self) -> bool:
        return True

    def on_shutdown(self):
        pass

    def run_helper(self):
        raise NotImplementedError

    def stop(self):
        self.stop_event.set()
        self.ready_event.clear()

    def run(self):
        try:
            if self.stop_event.is_set():
                return

            if not self.on_startup():
                return

            if not self.stop_event.is_set():
                self.ready_event.set()
                self.startup_done.set()
                self.run_helper()
        finally:
            self.stop()
            self.startup_done.set()
            self.on_shutdown()

class DCBaseTools:
    @staticmethod
    async def show_dc_error(
            interaction: discord.Interaction,
            message: str
    ):
        embed = discord.Embed(
            title="Error",
            description=message,
            color=discord.Color.red()
        )

        if interaction.response.is_done():
            await interaction.followup.send(
                embed=embed,
                ephemeral=True
            )
        else:
            await interaction.response.send_message(
                embed=embed,
                ephemeral=True
            )

    @staticmethod
    async def get_channel_url(interaction: discord.Interaction):
        url = getattr(interaction.channel, "mention", None)
        if not url or not (url := interaction.channel.jump_url):
            url = f"https://discord.com/channels/{interaction.guild_id}/{interaction.channel_id}"

        return url
