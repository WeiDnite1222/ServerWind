import asyncio
import logging
import math
import threading
import traceback
from ipaddress import ip_address

import discord
import requests
from discord import app_commands, Interaction

from modules.logger import DiscordLogger
from modules.shared import SimpleSettings, Helper, DCBaseTools

CF_ZONE_ENDPOINT = "https://api.cloudflare.com/client/v4/zones"

cf_config = {
    "zone": None,
    "domains": [],
    "doUpdate": False,
    "doIPCheckInterval": 600,
    "cfSecret": None,
    "allowedBroadcastServer": [
    ],
    "ddnsBroadcastCode": None,
    "refreshDDNSWhenStartup": True,
    "timeout": 10
}


class CloudflareHelper(Helper, DCBaseTools):
    def __init__(self, app, dc):
        Helper.__init__(self)
        self.dc = dc
        self.app = app

        # cfg
        self.config: SimpleSettings = SimpleSettings(
            defaults=cf_config,
            target=self.app.config_dir / "cf.yaml"
        )

        # Logger
        self.logger = DiscordLogger("CFHelper")
        self.logger.parent = logging.getLogger()
        dc_sh = DCHandler(self)
        dc_sh.setLevel(logging.INFO)
        dc_sh.setFormatter(logging.Formatter('[%(name)s]: %(message)s'))
        self.logger.addHandler(dc_sh)

        self._update_lock = threading.Lock()
        self._retry_pending = False
        self.ip: str | None = None
        self.last_synced_ip: str | None = None
        self.allowed_broadcast_channels = {}
        self._broadcast_lock = threading.Lock()
        self._save_lock = threading.Lock()

    @staticmethod
    def register_command(dc):
        @dc.bot.tree.command(
            name="cf",
            description="Send an action to Cloudflare helper"
        )
        @app_commands.guild_only()  # Ensure this command can only run in server channel
        @app_commands.describe(
            action="Enter help to list available actions",
            secret_code="Broadcast authorization code"
        )
        async def cf(
                interaction: discord.Interaction,
                action: str,
                secret_code: str | None = ""
        ):
            helper = dc.app.get_ready_helper("cloudflare-helper")
            if not isinstance(helper, CloudflareHelper):
                await dc.show_dc_error(interaction, "Cloudflare helper is stopped.")
                return
            await helper.handle_command(interaction, action, secret_code)

    async def handle_command(self, interaction: Interaction, action: str, secret_code: str | None):
        guild = interaction.guild
        if action == "help":
            await interaction.response.send_message(
                "**Cloudflare commands**\n"
                "`/cf action:help` — Show this guide.\n"
                "`/cf action:update_ddns` — Update DDNS on an allowed server.\n"
                "`/cf action:add_channel secret_code:<code>` — Enable DDNS broadcasts "
                "in this channel. Requires Manage Server and the broadcast code.\n"
                "`/cf action:reload` — Reload settings from `cf.yaml`.",
                ephemeral=True
            )
        elif action == "update_ddns":
            if self.is_allowed_broadcast_server(guild.name):
                await interaction.response.send_message(f"Updating DDNS...")
                await asyncio.to_thread(self.update_ddns,
                                        interaction=interaction)
            else:
                await self.show_dc_error(interaction, f"Unsupported server: {guild.name}")
        elif action == "add_channel":
            if not interaction.permissions.manage_guild:
                await self.show_dc_error(
                    interaction,
                    "Permission denied."
                )
                return

            if not secret_code:
                await self.show_dc_error(interaction, "Usage: /cf action:add_channel secret_code:<code>")
                return

            await interaction.response.defer(ephemeral=True)
            ok, result = await asyncio.to_thread(
                self.add_broadcast_channel,
                server_name=guild.name,
                channel_id=interaction.channel_id,
                input_code=secret_code.strip()
            )

            if ok:
                url = await self.get_channel_url(interaction)
                await interaction.followup.send(
                    f"Channel {url} added to the cf operator list.",
                    ephemeral=True
                )
            else:
                await self.show_dc_error(interaction, result)
        elif action == "reload":
            self.logger.info("Reloading config...")

            result = await asyncio.to_thread(self.reload_config)

            if not result:
                await self.show_dc_error(interaction, "Failed to reload config.")
            else:
                await interaction.response.send_message("Config reloaded. (For full reload, use /restart cloudflare-helper instead)",
                                                        ephemeral=True)
        else:
            await self.show_dc_error(
                interaction,
                f"Unknown action: {action}"
            )

    def run_helper(self) -> None:
        refresh_at_startup = self.config.get("refreshDDNSWhenStartup")

        if not isinstance(refresh_at_startup, bool):
            self.logger.warning("Setting \"refreshDDNSWhenStartup\" should be boolean.")

        self.update_ddns(startup=True, force=refresh_at_startup is True)

        while not self.stop_event.wait(self.config.get("doIPCheckInterval")):
            self.update_ddns(force=False)

    @property
    def timeout(self) -> float:
        value = self.config.get("timeout")

        if type(value) in (int, float) and value > 0 and math.isfinite(value):
            return value

        return self.config.get_default("timeout")

    def what_is_my_ip(self, interaction: Interaction | None = None) -> str | None:
        try:
            response = requests.get('https://api.ipify.org', timeout=self.timeout)
            response.raise_for_status()
            return str(ip_address(response.text.strip()))
        except (requests.exceptions.RequestException, ValueError) as e:
            self.logger.error("An error occurred while getting ip: {}".format(e), interaction=interaction)
            return None

    def update_ddns(self, interaction: Interaction | None = None, *, startup: bool = False,
                    force: bool = True) -> None:
        with self._update_lock:
            if self.stop_event.is_set():
                return
            ip = self.what_is_my_ip(interaction)
            if ip is None:
                if startup and force:
                    self._retry_pending = True
                    self.logger.error("Unable to determine IP address. Failed to refresh ddns for startup process.")
                return

            changed = self.ip is not None and self.ip != ip
            self.ip = ip

            # skip the update if the IP hasn't changed and there's no pending retry
            if not force:
                if self.config.get("doUpdate") is not True or not (changed or self._retry_pending):
                    return

                if changed:
                    self.logger.info("Detected a valid IP change. Updating ddns...")
            elif startup:
                self.logger.info("Refreshing ddns for startup process...")

            domains = self.config.get("domains")

            if not self.verify_domains(domains):
                self.logger.error("Invalid domains configuration. Expected a list.", interaction=interaction)
                self._retry_pending = False
                return

            if not domains:
                self.logger.info("No domains configured for DDNS update. Ignoring...", interaction=interaction)
                self._retry_pending = False
                return

            if self.stop_event.is_set():
                return

            self._retry_pending = not self._update_records(ip, domains, interaction)
            if not self._retry_pending:
                self.last_synced_ip = ip

    @staticmethod
    def verify_domains(domains):
        if not isinstance(domains, list) or any(not isinstance(d, dict) or not d.get("name") for d in domains):
            return False

        return True

    def _update_records(self, ip: str, domains: list[dict], interaction: Interaction | None) -> bool:
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.config.get('cfSecret')}",
        }

        try:
            r = requests.get(CF_ZONE_ENDPOINT, headers=headers, timeout=self.timeout,
                             params={"name": self.config.get('zone', None)})

            if r.status_code == 200:
                data = r.json()
            else:
                self.logger.error("Unable to get DDNS data. Status code: {}".format(r.status_code),
                                  interaction=interaction)
                return False
        except requests.exceptions.RequestException as e:
            self.logger.error("An error occurred while getting CF zone: {}".format(e), interaction=interaction)
            return False

        try:
            zone_id = data.get("result", {})[0].get("id", None)
        except Exception as e:
            if isinstance(e, requests.exceptions.RequestException):
                text = "An error occurred while getting CF zone id: {}".format(e)
            elif isinstance(e, IndexError):
                text = "Unable to get zone id. Is the zone name correct?"
            else:
                text = f"An unexpected error occurred while getting CF zone id.\nError: {str(e)}\nTrackback{traceback.format_exc()}"

            self.logger.error(text, interaction=interaction)
            return False

        if self.stop_event.is_set():
            return False
        try:
            r = requests.get(f"{CF_ZONE_ENDPOINT}/{zone_id}/dns_records", headers=headers, timeout=self.timeout)

            if r.status_code == 200:
                dns_records = r.json().get("result", {})
            else:
                self.logger.error("Unable to get dns records. Status code: {}".format(r.status_code),
                                  interaction=interaction)
                return False
        except requests.exceptions.RequestException as e:
            self.logger.error("An error occurred while getting DNS records: {}".format(e), interaction=interaction)
            return False

        self.logger.info("Updating to IP: {}".format(ip), interaction=interaction)
        success = True

        for item in domains:
            if self.stop_event.is_set():
                return False
            domain = item.get("name", None)
            proxied = item.get("proxied", False)
            domain_type = item.get("type", "A")

            record_id = None

            for record in dns_records:
                name = record.get("name", None)
                record_type = record.get("type", None)

                if name == domain and record_type == domain_type:
                    record_id = record.get("id", None)

            if record_id is None:
                success = False
                self.logger.error(
                    f"The domain {domain} ({domain_type}) does not exist in CF zone {self.config.get('zone', None)}",
                    interaction=interaction
                )
                continue

            request_data = {
                "type": domain_type,
                "name": domain,
                "content": ip,
                "ttl": 120,
                "proxied": proxied
            }

            try:
                r = requests.put(f"{CF_ZONE_ENDPOINT}/{zone_id}/dns_records/{record_id}",
                                 json=request_data,
                                 headers=headers, timeout=self.timeout)

                if r.status_code == 200:
                    self.logger.info("Successfully updated DNS record for: {} > {}".format(domain, ip),
                                     interaction=interaction)
                else:
                    success = False
                    try:
                        error_detail = r.json()
                    except ValueError:
                        error_detail = r.text

                    self.logger.error(
                        "Unable to update DNS record for domain name {}, HTTP Code: {}, response: {}".format(
                            domain, r.status_code, error_detail
                        ),
                        interaction=interaction
                    )
            except requests.exceptions.RequestException as e:
                success = False
                self.logger.error(f"Unable to update dns record for domain name {domain}: {e}",
                                  interaction=interaction)
        return success

    def parse_allowed_broadcast_channels(self):
        raw = self.config.get("allowedBroadcastServer", [])
        allowed = {}

        if type(raw) is not list:
            self.logger.warning("allowedBroadcastServer is not list, skip channel broadcast.")
            return allowed

        for server_entry in raw:
            if type(server_entry) is not dict:
                continue

            for server_name, server_cfg in server_entry.items():
                if type(server_cfg) is not dict:
                    continue

                channels = server_cfg.get("channels", [])
                if type(channels) is not list:
                    continue

                parsed_channels = set()
                for channel_id in channels:
                    try:
                        parsed_channels.add(int(channel_id))
                    except (TypeError, ValueError):
                        self.logger.warning(f"Invalid channel id in {server_name}: {channel_id}")

                if len(parsed_channels) > 0:
                    allowed[server_name] = parsed_channels

        return allowed

    def is_allowed_broadcast_server(self, server_name):
        with self._broadcast_lock:
            return server_name in self.allowed_broadcast_channels

    def get_broadcast_code(self) -> str | None:
        for key in ("broadcastCode", "ddnsBroadcastCode", "code"):
            if not key in self.config:
                continue

            value = self.config[key]

            if type(value) in (str, int):
                return str(value).strip() or None

            return None # for unknown type

        return None

    def broadcast_snapshot(self):
        # Published sets are never mutated. Readers can finish using the old snapshot.
        with self._broadcast_lock:
            return self.allowed_broadcast_channels.copy()

    @staticmethod
    def serialize_allowed_broadcast_channels(channels_by_server):
        return [
            {server: {"channels": [str(ch_id) for ch_id in sorted(channels)]}}
            for server, channels in channels_by_server.items()
        ]

    def add_broadcast_channel(self, server_name, channel_id, input_code):
        expected_code = self.get_broadcast_code()

        if expected_code is None:
            return False, "Broadcast code is not configured in cf.yaml."

        if str(input_code).strip() != expected_code:
            return False, "Invalid code."

        with self._save_lock:
            if self.stop_event.is_set():
                return False, "Cloudflare helper is stopped."
            candidate = self.broadcast_snapshot()
            current = candidate.get(server_name, set())
            if channel_id in current:
                return True, "This channel is already in DDNS broadcast list."

            candidate[server_name] = current | {channel_id}
            old = self.config.copy()
            self.config["allowedBroadcastServer"] = self.serialize_allowed_broadcast_channels(candidate)
            try:
                self.config.save()
            except Exception as e:
                self.config.replace(old)
                self.logger.error(f"Unable to save cf.yaml: {e}", no_dc=True)
                return False, "Failed to save configuration."

            with self._broadcast_lock:
                self.allowed_broadcast_channels = candidate

        return True, "Added current channel to DDNS broadcast list."

    def reload_config(self):
        try:
            self.config.load()
            return True
        except Exception as e:
            self.logger.error("Unable to parse configuration file: {}".format(e))
            return False

    def on_startup(self) -> bool:
        self.logger.info("Starting...")

        if not self.config.exists():
            try:
                self.config.save()
            except Exception as e:
                self.logger.error("Unable to create configuration file: {}".format(e))
                return False
        else:
            try:
                self.config.load()
            except Exception as e:
                self.logger.error("Unable to parse configuration file: {}".format(e))
                return False

        seconds = self.config.get("doIPCheckInterval")
        if type(seconds) is not int or seconds <= 0:
            self.logger.error("Invalid doIPCheckInterval setting. Expected an integer and must be greater than 0.")
            return False

        channels = self.parse_allowed_broadcast_channels()
        with self._broadcast_lock:
            self.allowed_broadcast_channels = channels
        return True

    def on_shutdown(self):
        # Commands can run in asyncio.to_thread workers outside this helper thread.
        with self._update_lock, self._save_lock:
            self.logger.info("Helper is shutting down...")


class DCHandler(logging.Handler):
    def __init__(self, helper):
        super().__init__()
        self.helper = helper

    def emit(self, record):
        if getattr(record, "no_dc", False):
            return

        try:
            content = self.format(record)
            interaction: discord.Interaction | None = getattr(record, "interaction", None)
            loop = self.helper.dc._sync_loop
            if loop is None or not loop.is_running():
                return

            if interaction is not None:
                if record.levelno >= logging.ERROR:
                    coro = self.helper.show_dc_error(
                        interaction, record.getMessage()
                    )
                else:
                    coro = interaction.followup.send(content)

                asyncio.run_coroutine_threadsafe(coro, loop)
                return

            snapshot = self.helper.broadcast_snapshot()
            if snapshot:
                loop.call_soon_threadsafe(self._broadcast, snapshot, content)

        except Exception:
            self.handleError(record)

    def _broadcast(self, snapshot, content):
        for server_name, channels in snapshot.items():
            for ch_id in channels:
                channel = self.helper.dc.client.get_channel(ch_id)
                guild = getattr(channel, "guild", None)
                if guild is not None and guild.name == server_name:
                    asyncio.create_task(channel.send(content))
