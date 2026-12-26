import asyncio
import logging
import sys

import discord
from colorlog import ColoredFormatter


class DiscordLogger(logging.Logger):
    def info(self, msg, *args, interaction: discord.Interaction | None = None, stacklevel: int = 1, **kwargs) -> None:
        kwargs["interaction"] = interaction
        super().info(msg, *args, stacklevel=stacklevel + 1, **kwargs)

    def warning(self, msg, *args, interaction: discord.Interaction | None = None, stacklevel: int = 1, **kwargs) -> None:
        kwargs["interaction"] = interaction
        super().warning(msg, *args, stacklevel=stacklevel + 1, **kwargs)

    def error(self, msg, *args, interaction: discord.Interaction | None = None, stacklevel: int = 1, **kwargs) -> None:
        kwargs["interaction"] = interaction
        super().error(msg, *args, stacklevel=stacklevel + 1, **kwargs)

    def _log(
            self, level, msg, args,
            exc_info=None, extra=None,
            stack_info=False, stacklevel=1,
            interaction: discord.Interaction | None = None
    ):
        extra = dict(extra or {})
        extra["interaction"] = interaction

        super()._log(
            level, msg, args,
            exc_info=exc_info,
            extra=extra,
            stack_info=stack_info,
            stacklevel=stacklevel + 1
        )


class DCHandler(logging.Handler):
    def __init__(self, helper):
        super().__init__()
        self.helper = helper

    def emit(self, record):
        try:
            content = self.format(record)
            interaction: discord.Interaction | None = getattr(record, "interaction", None)
            loop = self.helper.dc.client.loop

            if interaction is not None:
                if record.levelno >= logging.ERROR:
                    coro = self.helper.show_dc_error(
                        interaction, record.getMessage()
                    )
                else:
                    coro = interaction.followup.send(content)

                asyncio.run_coroutine_threadsafe(coro, loop)
                return

            for server_name, channels in self.helper.allowed_broadcast_channels.items():
                for ch_id in channels:
                    channel = self.helper.dc.client.get_channel(ch_id)

                    if channel is None:
                        continue

                    guild = getattr(channel, "guild", None)
                    if guild is None or guild.name != server_name:
                        continue

                    asyncio.run_coroutine_threadsafe(
                        channel.send(content), loop
                    )

        except Exception:
            self.handleError(record)


DEFAULT_FORMAT = '%(light_white)s%(asctime)s:%(light_green)s%(name)s:%(log_color)s%(levelname)s%(reset)s: %(message)s'
DEFAULT_DATE_FORMAT = '%H:%M:%S'


def get_colorful_handler():
    handler = logging.StreamHandler(sys.stdout)
    formatter = ColoredFormatter(
        DEFAULT_FORMAT,
        log_colors={
            'DEBUG': 'cyan',
            'INFO': 'green',
            'WARNING': 'yellow',
            'ERROR': 'light_red',
            'CRITICAL': 'red',
        },
        datefmt=DEFAULT_DATE_FORMAT
    )
    handler.setFormatter(formatter)
    return handler
