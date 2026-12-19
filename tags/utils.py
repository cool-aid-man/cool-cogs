"""
MIT License

Copyright (c) 2020-2023 PhenoM4n4n
Copyright (c) 2023-2026 japandotorg
Copyright (c) 2026-present cool-aid-man

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

import re
import sys
from pathlib import Path
from typing import Final, Generator, List, Literal, Optional, Sequence, Tuple, TypeAlias, Union

import discord
from redbot.core import commands
from redbot.core.bot import Red
from redbot.core.data_manager import cog_data_path
from redbot.core.errors import CogLoadError

from .views import PageSource, PaginatedView

TSE_VERSION_RE: Final[re.Pattern] = re.compile(
    r"""^__version__\b[^=\n]*=\s*["']([^"']+)["']""", re.MULTILINE
)

# Minimum discord.py version providing Components V2 support (LayoutView, Container, etc.).
COMPONENTS_V2_DPY_VERSION: Final[Tuple[int, int, int]] = (2, 6, 0)

# Conservative cap on {command}/{c} blocks per tag to limit blast radius and rate limits.
DEFAULT_COMMAND_LIMIT: Final[int] = 3
MAX_COMMAND_LIMIT: Final[int] = 10

# Total sleep budget per tag (shared across all {sleep} blocks to limit open-invocation delays).
MAX_TAG_SLEEP_SECONDS: Final[float] = 10.0

# Max characters produced per tag; provides generous headroom while blocking event-loop-freezing expansion loops.
MAX_TAGSCRIPT_WORKLOAD: Final[int] = 100_000

# Max tag name length; keeps prefix command and dashboard validators in sync.
MAX_TAG_NAME_LENGTH: Final[int] = 300

RequesterType: TypeAlias = Literal["discord_deleted_user", "owner", "user", "user_strict"]


async def menu(ctx: commands.Context, pages: List[Union[str, discord.Embed]]) -> None:
    view = PaginatedView(PageSource(pages))
    await view.send_initial_message(ctx)


async def validate_discord_version(bot: Red) -> None:
    if tuple(discord.version_info[:3]) >= COMPONENTS_V2_DPY_VERSION:
        return

    required = ".".join(str(part) for part in COMPONENTS_V2_DPY_VERSION)
    message = (
        f"The Tags cog requires discord.py {required} or higher for the `component` block, but "
        f"discord.py {discord.__version__} is installed. discord.py is pinned by Red, so update "
        "Red to a version that ships a newer discord.py, then restart your bot and reload Tags."
    )
    await bot.send_to_owners(message)
    raise CogLoadError(message)


def _version_tuple(version: Optional[str]) -> Tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", version or "")[:3])


def _version_on_disk(folder: Path) -> Optional[str]:
    try:
        text = (folder / "TagScriptEngine" / "__init__.py").read_text(encoding="utf-8")
    except OSError:
        return None
    match = TSE_VERSION_RE.search(text)
    return match.group(1) if match else None


def _next_tagscriptengine() -> Optional[Path]:
    for entry in sys.path:
        folder = Path(entry or ".").resolve()
        if (folder / "TagScriptEngine" / "__init__.py").is_file():
            return folder
    return None


async def validate_tagscriptengine(bot: Red, tse_version: str) -> None:
    pip_install = f"`[p]pipinstall AdvancedTagScript=={tse_version}`"
    uninstall = (
        f"`{sys.executable} -m pip uninstall -y "
        "AdvancedTagScript AdvancedTagScriptEngine TagScriptEngine TagScript`"
    )
    try:
        import TagScriptEngine as tse
    except ImportError as exc:
        message = (
            f"Tags needs AdvancedTagScript {tse_version}, but it isn't installed. "
            f"Run {pip_install}, then restart your bot and load Tags."
        )
        await bot.send_to_owners(message)
        raise CogLoadError(message) from exc

    loaded = getattr(tse, "__version__", None)
    wanted = _version_tuple(tse_version)
    if _version_tuple(loaded) >= wanted:
        return

    found = loaded or "an old version"
    lib = (cog_data_path(raw_name="Downloader") / "lib").resolve()
    lib_ok = _version_tuple(_version_on_disk(lib)) >= wanted
    # Red appends its lib folder to sys.path, so any other copy is the one a restart loads.
    folder = _next_tagscriptengine()
    on_disk = _version_on_disk(folder) if folder else None

    if _version_tuple(on_disk) >= wanted:
        message = (
            f"AdvancedTagScript {on_disk} is installed, but your bot still has {found} loaded. "
            "Python keeps a library loaded until the bot restarts, so restart your bot, "
            "then load Tags."
        )
        if folder != lib and lib_ok:
            message += (
                f"\nBefore restarting, you can remove the extra copy in `{folder}`, "
                "so it can't hide a future update. Run this in a terminal on the bot's "
                f"machine:\n{uninstall}"
            )
    elif folder is not None and folder != lib:
        steps = [f"1. Run this in a terminal on the bot's machine:\n{uninstall}"]
        if not lib_ok:
            steps.append(f"2. Run {pip_install}")
        steps.append(f"{len(steps) + 1}. Restart your bot, then load Tags.")
        copy = f"an older copy ({loaded})" if loaded else "an older copy"
        message = (
            f"Tags needs AdvancedTagScript {tse_version}, but {copy} in "
            f"`{folder}` is loaded in place of the one Red installs for cogs, so cog updates "
            "can't replace it. To fix it:\n" + "\n".join(steps)
        )
    else:
        message = (
            f"Tags needs AdvancedTagScript {tse_version}, but {found} is installed. "
            f"Run {pip_install}, then restart your bot and load Tags."
        )

    await bot.send_to_owners(message)
    raise CogLoadError(message)


def chunks(l: Sequence, n: int) -> Generator:
    """
    Yield successive n-sized chunks from l.
    https://github.com/flaree/flare-cogs/blob/08b78e33ab814aa4da5422d81a5037ae3df51d4e/commandstats/commandstats.py#L16
    """
    for i in range(0, len(l), n):
        yield l[i : i + n]
