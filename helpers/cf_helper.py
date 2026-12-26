import asyncio
import logging
import threading
import time
import traceback
from typing import Any

import discord
import requests
from discord import app_commands, Interaction
from modules.logger import DiscordLogger, DCHandler
from modules.shared import SimpleSettings

CF_ZONE_ENDPOINT = "https://api.cloudflare.com/client/v4/zones"


class Helper(threading.Thread):
    def __init__(self):
        threading.Thread.__init__(self, daemon=True)

    def on_startup(self):
        pass

    def on_shutdown(self):
        pass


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


class CloudflareHelper(Helper):
    def __init__(self, app ,dc):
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

        self.init = False
        self.ip = None
        self.allowed_broadcast_channels = {}


    def ready(self):
        # Register commands
        @self.dc.bot.tree.command(
            name="cf",
            description="Send an action to Cloudflare helper"
        )
        @app_commands.guild_only()  # Ensure this command can only run in server channel
        @app_commands.describe(
            action="The action you want to execute",
            secret_code="Broadcast authorization code"
        )
        async def cf(
                interaction: discord.Interaction,
                action: str,
                secret_code: str | None = ""
        ):
            guild = interaction.guild
            if action == "update_ddns":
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
                    await self.show_dc_error(interaction, "Usage: /cf:add_channel SECRET_CODE")
                    return

                await interaction.response.defer(ephemeral=True)
                ok, result = await asyncio.to_thread(
                    self.add_broadcast_channel,
                    server_name=guild.name,
                    channel_id=interaction.channel_id,
                    input_code=secret_code.strip()
                )

                if ok:
                    url = getattr(interaction.channel, "mention", None)
                    if not url or not (url := interaction.channel.jump_url):
                        url = f"https://discord.com/channels/{interaction.guild_id}/{interaction.channel_id}"

                    await interaction.followup.send(
                        f"Channel {url} added to the cf operator list.",
                        ephemeral=True
                    )
                else:
                    await self.show_dc_error(interaction, result)
            else:
                await self.show_dc_error(
                    interaction,
                    f"Unknown action: {action}"
                )

    def run(self):
        if not self.on_startup():
            return

        # Register commands and sync to discord
        self.ready()
        self.dc.signals.sync_commands.emit()

        refresh_at_startup = self.config.get("refreshDDNSWhenStartup", False)
        if isinstance(refresh_at_startup, bool) and refresh_at_startup:
            self.ip = self.what_is_my_ip()
            self.init = self.ip is not None

            if self.ip is None:
                self.logger.error("Unable to determine IP address. Failed to refresh ddns for startup process.")
            else:
                self.logger.info("Refreshing ddns for startup process...")
                self.update_ddns()
        elif refresh_at_startup:
            self.logger.warning("Setting \"refreshDDNSWhenStartup\" should be boolean.")

        while True:
            do_update = self.config.get("doUpdate", False)
            result = self.detect_ip_change()

            if result and do_update is True:
                self.logger.info("Detected a valid IP change. Updating ddns...")
                self.update_ddns()

            seconds = self.config.get("doIPCheckInterval")

            if type(seconds) is not int or seconds <= 0:
                self.logger.error("Invalid doIPCheckInterval setting. Expected an integer and must be greater than 0.")
                break

            time.sleep(seconds)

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

    def detect_ip_change(self):
        if not self.init:
            self.ip = self.what_is_my_ip()
            self.init = True
            return False

        ip = self.what_is_my_ip()

        if ip is None:
            self.logger.warning("Unable to get IP. Is the internet connected?")
            return False

        if self.ip != ip:
            self.logger.info("IP change detected!")
            self.ip = ip
            return True

        return False

    def what_is_my_ip(self):
        try:
            response = requests.get('https://api.ipify.org', timeout=5)
            public_ip = response.text
            return public_ip
        except requests.exceptions.RequestException as e:
            self.logger.error("An error occurred while getting ip: {}".format(e))
            return None

    def update_ddns(self, interaction: Interaction | None = None) -> None:
        domains: list | Any = self.config.get('domains', [])

        if not isinstance(domains, list):
            self.logger.error("Invalid domains configuration. Expected a list.", interaction=interaction)
            return

        if not domains:
            self.logger.info("No domains configured for DDNS update. Ignoring...",
                             interaction=interaction)
            return

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.config.get('cfSecret')}",
        }

        try:
            r = requests.get(CF_ZONE_ENDPOINT, headers=headers, params={
                "name": self.config.get('zone', None),
            })

            if r.status_code == 200:
                data = r.json()
            else:
                self.logger.error("Unable to get DDNS data. Status code: {}".format(r.status_code),
                                  interaction=interaction)
                return
        except requests.exceptions.RequestException as e:
            self.logger.error("An error occurred while getting CF zone: {}".format(e), interaction=interaction)
            return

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
            return

        try:
            r = requests.get(f"{CF_ZONE_ENDPOINT}/{zone_id}/dns_records", headers=headers, timeout=5)

            if r.status_code == 200:
                dns_records = r.json().get("result", {})
            else:
                self.logger.error("Unable to get dns records. Status code: {}".format(r.status_code),
                                  interaction=interaction)
                return
        except requests.exceptions.RequestException as e:
            self.logger.error("An error occurred while getting DNS records: {}".format(e), interaction=interaction)
            return

        self.logger.info("Updating to IP: {}".format(self.ip), interaction=interaction)

        for item in domains:
            domain = item.get("name", None)
            proxied = item.get("proxied", False)
            domain_type = item.get("type", "A")

            if domain is None:
                continue

            record_id = None

            for record in dns_records:
                name = record.get("name", None)
                record_type = record.get("type", None)

                if name == domain and record_type == domain_type:
                    record_id = record.get("id", None)

            if record_id is None:
                self.logger.error(
                    f"The domain {domain} ({domain_type}) does not exist in CF zone {self.config.get('zone', None)}",
                    interaction=interaction
                )
                continue

            request_data = {
                "type": domain_type,
                "name": domain,
                "content": self.ip,
                "ttl": 120,
                "proxied": proxied
            }

            try:
                r = requests.put(f"{CF_ZONE_ENDPOINT}/{zone_id}/dns_records/{record_id}",
                                 json=request_data,
                                 headers=headers, timeout=5)

                if r.status_code == 200:
                    self.logger.info("Successfully updated DNS record for: {} > {}".format(domain, self.ip),
                                     interaction=interaction)
                else:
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
                self.logger.error(f"Unable to update dns record for domain name {domain}: {e}",
                                  interaction=interaction)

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
        return server_name in self.allowed_broadcast_channels

    def get_broadcast_code(self):
        key = None
        for k in ("broadcastCode", "ddnsBroadcastCode", "code"):
            if k in self.config:
                key = k
                break

        value = self.config.get(key, None)
        return value

    def serialize_allowed_broadcast_channels(self):
        result = []
        for server_name, channels in self.allowed_broadcast_channels.items():
            result.append({
                server_name: {
                    "channels": [str(ch_id) for ch_id in sorted(channels)]
                }
            })
        return result

    def add_broadcast_channel(self, server_name, channel_id, input_code):
        expected_code = self.get_broadcast_code()

        if expected_code is None:
            return False, "Broadcast code is not configured in cf.yaml."

        if str(input_code).strip() != expected_code:
            return False, "Invalid code."

        if server_name not in self.allowed_broadcast_channels:
            self.allowed_broadcast_channels[server_name] = set()

        if channel_id in self.allowed_broadcast_channels[server_name]:
            return True, "This channel is already in DDNS broadcast list."

        old = self.config.copy()

        self.allowed_broadcast_channels[server_name].add(channel_id)
        self.config["allowedBroadcastServer"] = self.serialize_allowed_broadcast_channels()

        try:
            self.config.save()
        except Exception as e:
            self.logger.error(f"Unable to save cf.yaml: {e}")
            self.config.replace(old) # Restore old config and channels
            self.allowed_broadcast_channels = self.parse_allowed_broadcast_channels()
            return False, "Failed to save configuration."

        return True, "Added current channel to DDNS broadcast list."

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

        self.allowed_broadcast_channels = self.parse_allowed_broadcast_channels()
        return True