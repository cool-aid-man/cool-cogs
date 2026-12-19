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

import asyncio
import contextlib
import json
import logging
import re
import time
from collections import OrderedDict, defaultdict
from operator import itemgetter
from pathlib import Path
from typing import Any, Coroutine, Dict, Final, List, Optional, Set, Union

import aiohttp
import discord
from rapidfuzz import fuzz, process
from redbot.core import commands
from redbot.core.bot import Red
from redbot.core.config import Config
from redbot.core.data_manager import cog_data_path
from redbot.core.errors import CogLoadError
from redbot.core.utils import AsyncIter
from redbot.core.utils.chat_formatting import humanize_list
import TagScriptEngine as tse
from TagScriptEngine import __version__ as tse_version

from .abc import CompositeMetaClass
from .dashboard import DashboardMixin
from .errors import MissingTagPermissions, TagCharacterLimitReached, TagWorkloadExceeded
from .mixins import Commands, OwnerCommands, Processor
from .objects import Tag
from .store import GLOBAL, TagStore
from .utils import DEFAULT_COMMAND_LIMIT, MAX_TAGSCRIPT_WORKLOAD, RequesterType

log: logging.Logger = logging.getLogger("red.coolaid.tags")

TAGSCRIPT_LIMIT: Final[int] = 10_000
# A server's tags leave memory after this long without a lookup.
IDLE_UNLOAD: Final[int] = 3600
# Read from the raw script too, since a channel built from {args} or {if} can be blank when the tag is saved.
CHANNEL_COMMAND_RE: Final["re.Pattern[str]"] = re.compile(r"\{\s*(?:c|com|command)\s*[(.]", re.IGNORECASE)


class Tags(
    Commands,
    OwnerCommands,
    Processor,
    commands.Cog,
    DashboardMixin,
    metaclass=CompositeMetaClass,
):
    """
    Create and use tags.

    The TagScript documentation can be found [here](https://cool-cogs.readthedocs.io/en/latest/).
    """

    __version__: Final[str] = "3.3.1"
    __author__: Final[List[str]] = ["Cool aid", "inthedark.org", "PhenoM4n4n", "sravan", "npc203"]

    def __init__(self, bot: Red) -> None:
        self.bot: Red = bot
        self.config: Config = Config.get_conf(
            self,
            identifier=567234895692346562369,
            force_registration=True,
        )
        default_guild: Dict[str, Union[Dict[str, Any], int]] = {
            "tags": {},
            "max_tags_limit": 250,
        }
        default_global: Dict[str, Union[Dict[str, Dict[str, Any]], Dict[str, str], bool, int]] = {
            "tags": {},
            "blocks": {},
            "async_enabled": False,
            "dot_parameter": False,
            "send_response_first": False,
            "command_limit": DEFAULT_COMMAND_LIMIT,
            "max_tags_limit": 250,
        }
        self.config.register_guild(**default_guild)
        self.config.register_global(**default_global)

        self.guild_tag_cache: defaultdict[int, Dict[str, Tag]] = defaultdict(dict)
        self.global_tag_cache: Dict[str, Tag] = {}
        # Servers with at least one stored tag; a server not in here never reaches the store.
        self._tag_scopes: Set[int] = set()
        # Loaded servers, least recently used first, with the time of their last lookup.
        self._loaded: OrderedDict[int, float] = OrderedDict()
        self._loading: Dict[int, asyncio.Task] = {}
        self.initialize_task: Optional[asyncio.Task] = None
        self.unload_idle_task: Optional[asyncio.Task] = None
        self.dot_parameter: Optional[bool] = None
        self.async_enabled: Optional[bool] = None
        self.send_response_first: Optional[bool] = None
        self.command_limit: Optional[int] = None
        self.store: TagStore = TagStore(cog_data_path(self) / "tags.db")

        self.session: aiohttp.ClientSession = aiohttp.ClientSession()

        if bot._cli_flags.logging_level == logging.DEBUG:
            logging.getLogger("TagScriptEngine").setLevel(logging.DEBUG)

        with contextlib.suppress(ValueError, TypeError, RuntimeError):
            bot.add_dev_env_value("tags", lambda ctx: self)

        super().__init__()

    def format_help_for_context(self, ctx: commands.Context) -> str:
        pre_processed = super().format_help_for_context(ctx)
        n = "\n" if "\n\n" not in str(pre_processed) else ""
        text = [
            f"{pre_processed}{n}",
            f"Cog Version: **{self.__version__}**",
            f"AdvancedTagScript Version: **{tse_version}**",
            f"Author: {humanize_list(self.__author__)}",
        ]
        return "\n".join(text)

    async def cog_load(self) -> None:
        await self.store.open()
        try:
            await self._move_from_config()
        except BaseException:
            # A refused load never reaches cog_unload, so close what __init__ and open() started.
            await self.session.close()
            await self.store.close()
            raise
        self.initialize_task = self.create_task(self.initialize())
        self.unload_idle_task = self.create_task(self.unload_idle())

    async def _move_from_config(self) -> None:
        """Copy every tag out of Config into the store, compare, then strip Config's copy."""
        guild_group = self.config._get_base_group(Config.GUILD)
        try:
            raw_guilds: Dict[str, Any] = await self.config._driver.get(guild_group.identifier_data)
        except KeyError:
            raw_guilds = {}
        held: Dict[int, Dict[str, Any]] = {
            int(guild_id): data["tags"]
            for guild_id, data in raw_guilds.items()
            if isinstance(data, dict) and data.get("tags")
        }
        if global_tags := await self.config.tags():
            held[GLOBAL] = global_tags
        moved = await self.store.moved()
        if not held:
            if not moved:
                await self.store.mark_moved()
            return
        backup = await asyncio.to_thread(self._write_backup, held)
        held = {scope: self._dated(scope, tags) for scope, tags in held.items()}
        if moved:
            # Only a cut-short strip or an older Tags loaded since leaves tags here; never overwrite the store.
            added = 0
            for scope, tags in held.items():
                added += await self.store.put_many(scope, tags, only_new=True)
            log.warning(
                "Tags: Config still held tags after the move; added %d missing ones to the store (backup: %s)",
                added,
                backup,
            )
        else:
            # A move cut short leaves rows behind, so it starts over from Config.
            await self.store.clear()
            await self.store.import_all(held)
            if problems := await self.store.mismatches(held):
                await self.store.clear()
                raise CogLoadError(
                    "Tags will not load: its tags did not copy intact into the new store "
                    f"({'; '.join(problems[:5])}). Nothing was changed in Config - reload to try again."
                )
            await self.store.mark_moved()
            log.info(
                "Tags: moved %d tags from %d servers out of Config (backup: %s)",
                sum(len(tags) for tags in held.values()),
                len(held) - (GLOBAL in held),
                backup,
            )
        stripped = {
            guild_id: {key: value for key, value in data.items() if key != "tags"}
            for guild_id, data in raw_guilds.items()
            if isinstance(data, dict)
        }
        # One write for every server: clearing them one by one would rewrite the file once each.
        await self.config._driver.set(
            guild_group.identifier_data, value={k: v for k, v in stripped.items() if v}
        )
        await self.config.tags.clear()

    def _dated(self, scope: int, tags: Dict[str, Any]) -> Dict[str, Any]:
        """Give tags saved before creation dates existed one, as loading them used to."""
        return {
            name: data
            if "created_at" in data or "tag" not in data
            else Tag.from_dict(self, name, data, guild_id=scope or None).to_dict()
            for name, data in tags.items()
        }

    def _write_backup(self, held: Dict[int, Dict[str, Any]]) -> Path:
        folder = cog_data_path(self)
        path = folder / "config_tags_backup.json"
        if path.exists():
            path = folder / f"config_tags_backup_{int(time.time())}.json"
        with open(path, "w", encoding="utf-8") as fp:
            json.dump({str(scope): tags for scope, tags in held.items()}, fp, ensure_ascii=False)
        return path

    async def cog_unload(self) -> None:
        await super().cog_unload()
        try:
            await self.__unload()
        except Exception as e:
            log.exception("An error occurred during cog unload.", exc_info=e)

    async def __unload(self) -> None:
        self.bot.remove_dev_env_value("tags")
        for task in (self.initialize_task, self.unload_idle_task):
            if task:
                task.cancel()
        await self.session.close()
        await self.store.close()

    async def red_delete_data_for_user(self, *, requester: RequesterType, user_id: int) -> None:
        if requester not in ("discord_deleted_user", "user"):
            return
        doomed = await self.store.by_author(user_id)
        if not doomed:
            return
        await self.store.delete_many(doomed)
        for scope, name in doomed:
            cache = self.global_tag_cache if scope == GLOBAL else self.guild_tag_cache.get(scope, {})
            if tag := cache.get(name):
                tag.remove_from_cache()

    def task_done_callback(self, task: asyncio.Task) -> None:
        try:
            task.result()
        except asyncio.CancelledError:
            pass
        except Exception as error:
            log.exception("Task failed.", exc_info=error)

    def create_task(self, coroutine: Coroutine, *, name: Optional[str] = None) -> asyncio.Task:
        task = asyncio.create_task(coroutine, name=name)
        task.add_done_callback(self.task_done_callback)
        return task

    async def initialize(self) -> None:
        data = await self.config.all()
        await self.initialize_interpreter(data)

        self._tag_scopes |= await self.store.scopes()
        await self.load_scope(GLOBAL)
        log.debug("Loaded global tags; %d servers have tags.", len(self._tag_scopes))

    async def ensure_loaded(self, guild: Union[discord.abc.Snowflake, int, None]) -> None:
        """
        Make sure a server's tags are in memory before reading them.

        Server tags load on first use and leave after an hour without one.
        ``get_tag``, ``get_unique_tags`` and the cache dicts only see loaded
        servers, so other cogs should await this first. Global tags are always loaded.
        """
        if self.initialize_task and not self.initialize_task.done():
            await asyncio.wait({self.initialize_task})
        scope = guild if isinstance(guild, int) else getattr(guild, "id", GLOBAL)
        if scope == GLOBAL:
            return
        if scope in self._loaded:
            self._touch(scope)
            return
        if scope not in self._tag_scopes:
            return
        if (task := self._loading.get(scope)) is None:
            task = self._loading[scope] = asyncio.create_task(self.load_scope(scope))
            task.add_done_callback(lambda _: self._loading.pop(scope, None))
        # Shielded so one cancelled caller doesn't cancel the load the others are waiting on.
        await asyncio.shield(task)

    def _touch(self, scope: int) -> None:
        self._loaded[scope] = time.monotonic()
        self._loaded.move_to_end(scope)

    async def load_scope(self, scope: int) -> None:
        """Rebuild one server's (or the global) tag cache from the store, dropping what was cached before."""
        cache = self.global_tag_cache if scope == GLOBAL else self.guild_tag_cache.get(scope, {})
        for tag in set(cache.values()):
            tag.remove_from_cache()
        stored = await self.store.scope_tags(scope)
        async for name, tag_data in AsyncIter(stored.items(), steps=100):
            try:
                tag = Tag.from_dict(self, name, tag_data, guild_id=scope or None)
            except (KeyError, TypeError, ValueError):
                log.warning("Skipped stored tag %r in scope %s: unreadable data %r", name, scope, tag_data)
                continue
            tag.add_to_cache()
        if scope != GLOBAL:
            self._touch(scope)
            if not stored:
                self._tag_scopes.discard(scope)

    async def unload_idle(self) -> None:
        """Drop servers whose tags weren't looked up for an hour, oldest first."""
        while True:
            if not self._loaded:
                await asyncio.sleep(IDLE_UNLOAD)
                continue
            scope, last = next(iter(self._loaded.items()))
            if (wait := last + IDLE_UNLOAD - time.monotonic()) > 0:
                await asyncio.sleep(wait)
                continue
            await self._unload_scope(scope)
            await asyncio.sleep(0)

    async def _unload_scope(self, scope: int) -> None:
        for tag in [t for t in self._dirty_tags if t.guild_id == scope]:
            await tag.save()
            self._dirty_tags.discard(tag)
        if scope in self._loaded and self._loaded[scope] + IDLE_UNLOAD <= time.monotonic():
            # Cooldowns stay in TSE's own table, so a reloaded tag keeps its {cooldown}.
            self.guild_tag_cache.pop(scope, None)
            del self._loaded[scope]

    def search_tag(self, tag_name: str, guild: Optional[discord.Guild] = None) -> List[Tag]:
        tags = self.get_unique_tags(guild)
        matches = []
        for tag in tags:
            name_score = fuzz.ratio(tag_name.lower(), tag.name.lower())

            if alias_search := process.extractOne(tag_name, tag.aliases, scorer=fuzz.QRatio):
                alias_score = alias_search[1]
            else:
                alias_score = 0

            if tag_name.lower() in tag.tagscript.lower():
                script_score = 100
            elif script_search := process.extractOne(
                tag_name, re.findall(r"\w+", tag.tagscript), scorer=fuzz.QRatio
            ):
                script_score = script_search[1]
            else:
                script_score = 0

            scores = (name_score, alias_score, script_score)
            final_score = sum(scores)
            log.debug(
                "search: %r | %s NAME: %s ALIAS: %s SCRIPT %s FINAL %s",
                tag_name,
                tag.name,
                name_score,
                alias_score,
                script_score,
                final_score,
            )
            if any(score >= 70 for score in scores) or final_score > 180:
                matches.append((final_score, tag))
        return [match[1] for match in sorted(matches, key=itemgetter(0), reverse=True)]

    def get_tag(
        self,
        guild: Optional[discord.Guild],
        tag_name: str,
        *,
        check_global: bool = True,
        global_priority: bool = False,
    ) -> Optional[Tag]:
        tag = None
        if global_priority and check_global:
            return self.global_tag_cache.get(tag_name)
        if guild is not None:
            # Use .get() not [] to avoid populating defaultdict with empty keys on read.
            tag = self.guild_tag_cache.get(guild.id, {}).get(tag_name)
        if tag is None and check_global:
            tag = self.global_tag_cache.get(tag_name)
        return tag

    def get_unique_tags(self, guild: Optional[discord.Guild] = None) -> List[Tag]:
        path = self.guild_tag_cache.get(guild.id, {}) if guild else self.global_tag_cache
        return sorted(set(path.values()), key=lambda t: t.name)

    def tag_name_conflict(self, guild: Optional[discord.Guild], tag_name: str) -> Optional[str]:
        """
        Why `tag_name` can't be claimed by a new or renamed tag, or None if it can.

        The `TagName` converter's checks, for callers that don't run converters.
        Server tags may share a global tag's name, and global tags ignore server
        tags, as with the commands. Await `ensure_loaded(guild)` first.
        """
        if self.bot.get_command(tag_name) is not None:
            return f"`{tag_name}` is already a registered command."
        if guild is not None:
            tag: Optional[Tag] = self.get_tag(guild, tag_name, check_global=False)
        else:
            tag = self.get_tag(None, tag_name, global_priority=True)
        if tag is not None:
            return f"`{tag_name}` is already a registered tag or alias."
        return None

    async def validate_tagscript(self, ctx: commands.Context, tagscript: str) -> bool:
        actions = await self.check_tagscript(tagscript)
        if await self.bot.is_owner(ctx.author):
            return True
        author_perms = ctx.channel.permissions_for(ctx.author)
        self.check_tagscript_permissions(actions, manage_guild=author_perms.manage_guild)
        return True

    async def check_tagscript(self, tagscript: str) -> Dict[str, Any]:
        """Length and workload checks. Returns the actions, for the permission gate."""
        length = len(tagscript)
        if length > TAGSCRIPT_LIMIT:
            raise TagCharacterLimitReached(TAGSCRIPT_LIMIT, length)
        # charlimit here too: this runs the script at creation time, so an
        # amplifying tag would otherwise stall the bot before it is even saved.
        try:
            output = self.engine.process(tagscript, charlimit=MAX_TAGSCRIPT_WORKLOAD)
            if self.async_enabled:
                output = await output
        except tse.WorkloadExceededError as error:
            raise TagWorkloadExceeded(MAX_TAGSCRIPT_WORKLOAD) from error
        actions = output.actions
        if CHANNEL_COMMAND_RE.search(tagscript):
            actions["command_channel"] = True
        return actions

    @staticmethod
    def check_tagscript_permissions(actions: Dict[str, Any], *, manage_guild: bool) -> None:
        """Gate the blocks that let a tag speak for the whole server."""
        if manage_guild:
            return
        for action, block in (("overrides", "override"), ("allowed_mentions", "allowedmentions")):
            if actions.get(action):
                raise MissingTagPermissions(
                    f"You must have **Manage Server** permissions to use the `{block}` block."
                )
        if actions.get("command_targets") or actions.get("command_channel"):
            raise MissingTagPermissions(
                "You must have **Manage Server** permissions to run a command in another channel."
            )
