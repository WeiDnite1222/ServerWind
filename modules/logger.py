import logging
import sys

import discord
from colorlog import ColoredFormatter


class DiscordLogger(logging.Logger):
    def info(self, msg, *args,
             interaction: discord.Interaction | None = None,
             stacklevel: int = 1,
             no_dc: bool = False,
             **kwargs) -> None:
        kwargs["interaction"] = interaction
        kwargs["no_dc"] = no_dc
        super().info(msg, *args, stacklevel=stacklevel + 1, **kwargs)

    def warning(self, msg, *args, interaction: discord.Interaction | None = None,
                no_dc: bool = False,
                stacklevel: int = 1, **kwargs) -> None:
        kwargs["interaction"] = interaction
        kwargs["no_dc"] = no_dc
        super().warning(msg, *args, stacklevel=stacklevel + 1, **kwargs)

    def error(self, msg, *args, interaction: discord.Interaction | None = None,
              no_dc: bool = False,
              stacklevel: int = 1, **kwargs) -> None:
        kwargs["interaction"] = interaction
        kwargs["no_dc"] = no_dc
        super().error(msg, *args, stacklevel=stacklevel + 1, **kwargs)

    def _log(
            self, level, msg, args,
            exc_info=None, extra=None,
            stack_info=False,
            stacklevel=1,
            no_dc: bool = False,
            interaction: discord.Interaction | None = None
    ):
        extra = dict(extra or {})
        extra["interaction"] = interaction
        extra["no_dc"] = no_dc or extra.get("no_dc", False)

        super()._log(
            level, msg, args,
            exc_info=exc_info,
            extra=extra,
            stack_info=stack_info,
            stacklevel=stacklevel + 1
        )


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
