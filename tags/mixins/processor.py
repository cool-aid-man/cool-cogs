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
import logging
import re
import time
from copy import copy
from functools import partial
from typing import Any, Awaitable, Callable, Coroutine, Dict, List, Optional, Set, Tuple, Type, Union

import discord
import TagScriptEngine as tse
from redbot.core import commands
from redbot.core.utils.chat_formatting import inline, text_to_file
from redbot.core.utils.menus import start_adding_reactions

from ..abc import MixinMeta
from ..blocks import (
    CommandInfoBlock,
    DeleteBlock,
    ReactBlock,
    ReplyBlock,
    SilentBlock,
)
from ..errors import BlacklistCheckFailure, RequireCheckFailure, WhitelistCheckFailure
from ..objects import MovedContext, ReplyContext, SilentContext, SilentMovedContext, Tag
from ..utils import MAX_TAG_SLEEP_SECONDS

log = logging.getLogger("red.coolaid.tags.processor")


class Processor(MixinMeta):
    # Matches {author(roleids)} / {author.roleids} and the user/target/member aliases
    ROLEIDS_RE = re.compile(
        r"\{(?:author|user|target|member)\s*[.(]\s*roleids", re.IGNORECASE
    )

    # A bare Discord user id (snowflake) appearing in a tag's arguments.
    TARGET_ID_RE = re.compile(r"\b(\d{17,20})\b")

    # Matches {author(banner)} / {author.banner} and the user/target/member aliases
    BANNER_RE = re.compile(
        r"\{(?:author|user|target|member)\s*[.(]\s*banner", re.IGNORECASE
    )

    # A channel written as a mention or a bare ID.
    CHANNEL_REF_RE = re.compile(r"<#(\d{15,20})>|(\d{15,20})")

    # How long a fetched banner url is reused before another fetch is allowed.
    BANNER_CACHE_TTL: int = 1800  # 30 minutes
    # Hard cap on cached banner entries so the cache can't grow unbounded.
    BANNER_CACHE_MAX: int = 1024

    # The `uses` counter is persisted every Nth use instead of on every
    # invocation; the remainder is flushed on unload or when an idle server is dropped.
    USES_PERSIST_INTERVAL: int = 10

    def __init__(self) -> None:
        self.role_converter: commands.RoleConverter = commands.RoleConverter()
        self.member_converter: commands.MemberConverter = commands.MemberConverter()
        self.emoji_converter: commands.EmojiConverter = commands.EmojiConverter()

        # `user_id -> (timestamp, banner_url)` cache to limit REST fetches to once per TTL per user.
        self._banner_cache: Dict[int, tuple] = {}
        # Tags whose `uses` counter has unpersisted increments.
        self._dirty_tags: Set[Tag] = set()
        # Per-invoker throttle on banner *fetches* (cache misses only), taken
        # once per invocation. Cache hits never consume it.
        self._banner_cooldown: commands.CooldownMapping = commands.CooldownMapping.from_cooldown(
            2, 10.0, commands.BucketType.user
        )

        with contextlib.suppress(ValueError, TypeError, RuntimeError):
            self.bot.add_dev_env_value("tse", lambda ctx: tse)
        super().__init__()

    async def cog_unload(self) -> None:
        self.bot.remove_dev_env_value("tse")
        # Flush use counters that haven't hit the persist interval yet. Skip
        # tags that are no longer cached (deleted) so they aren't resurrected.
        for tag in self._dirty_tags:
            if tag.cache_path.get(tag.name) is tag:
                await tag.save()
        self._dirty_tags.clear()
        await super().cog_unload()

    async def initialize_interpreter(self, data: Optional[Dict[str, Any]] = None) -> None:
        if not data:
            data = await self.config.all()
        self.dot_parameter = data["dot_parameter"]
        self.send_response_first = data["send_response_first"]
        self.command_limit = data["command_limit"]

        tse_blocks: List[tse.Block] = [
            tse.MathBlock(),
            tse.RandomBlock(),
            tse.RangeBlock(),
            tse.AnyBlock(),
            tse.IfBlock(),
            tse.AllBlock(),
            tse.BreakBlock(),
            tse.StrfBlock(),
            tse.StopBlock(),
            tse.AssignmentBlock(),
            tse.FiftyFiftyBlock(),
            tse.ShortCutRedirectBlock("args"),
            tse.LooseVariableGetterBlock(),
            tse.StrictVariableGetterBlock(),
            tse.SubstringBlock(),
            tse.EmbedBlock(),
            tse.ComponentBlock(),
            tse.ReplaceBlock(),
            tse.PythonBlock(),
            tse.URLEncodeBlock(),
            tse.RequireBlock(),
            tse.BlacklistBlock(),
            tse.CommandBlock(limit=data["command_limit"]),
            tse.SleepBlock(limit=MAX_TAG_SLEEP_SECONDS),
            tse.OverrideBlock(),
            tse.RedirectBlock(),
            tse.CooldownBlock(),
            tse.UpperBlock(),
            tse.LowerBlock(),
            tse.CountBlock(),
            tse.LengthBlock(),
            tse.JoinBlock(),
            tse.ListBlock(),
            tse.CycleBlock(),
            tse.OrdinalBlock(),
            tse.AllowedMentionsBlock(),
        ]
        tag_blocks: List[tse.Block] = [
            CommandInfoBlock(self.bot),
            DeleteBlock(),
            SilentBlock(),
            ReplyBlock(),
            ReactBlock(),
        ]
        custom_blocks: List[tse.Block] = [block() for block in await self.compile_blocks(data)]
        interpreter: Union[Type[tse.AsyncInterpreter], Type[tse.Interpreter]] = (
            tse.AsyncInterpreter if data["async_enabled"] else tse.Interpreter
        )
        self.async_enabled = data["async_enabled"]
        self.engine: Union[tse.AsyncInterpreter, tse.Interpreter] = interpreter(
            tse_blocks + tag_blocks + custom_blocks
        )

    @commands.Cog.listener()
    async def on_command_error(
        self, ctx: commands.Context, error: commands.CommandError, unhandled_by_cog: bool = False
    ):
        if not isinstance(error, commands.CommandNotFound):
            return
        message: discord.Message = ctx.message
        await self.ensure_loaded(ctx.guild)
        tag = self.get_tag(ctx.guild, ctx.invoked_with, check_global=True)
        if tag and await self.message_eligible_as_tag(message):
            prefix = ctx.prefix
            tag_command = message.content[len(prefix) :]
            await self.invoke_tag_message(message, prefix, tag_command)

    async def message_eligible_as_tag(self, message: discord.Message) -> bool:
        if message.guild:
            return isinstance(
                message.author, discord.Member
            ) and await self.bot.message_eligible_as_command(message)
        else:
            return await self.bot.allowed_by_whitelist_blacklist(message.author)

    async def invoke_tag_message(
        self, message: discord.Message, prefix: str, tag_command: str
    ) -> None:
        new_message = copy(message)
        new_message.content = f"{prefix}invoketag False {tag_command}"
        ctx = await self.bot.get_context(new_message)
        await self.bot.invoke(ctx)

    @classmethod
    def _resolve_target_member(
        cls, ctx: commands.Context, args: str
    ) -> Optional[discord.Member]:
        # Only the first match is used, the rest are
        # ignored. An @mention always wins; failing that, the first raw user id
        # in the arguments is resolved - but only if that id is a member of this guild
        if ctx.message.mentions:
            first = ctx.message.mentions[0]
            return first if isinstance(first, discord.Member) else None
        if ctx.guild and args:
            match = cls.TARGET_ID_RE.search(args)
            if match:
                return ctx.guild.get_member(int(match.group(1)))
        return None

    @classmethod
    def get_seed_from_context(
        cls, ctx: commands.Context, args: str = ""
    ) -> Dict[str, tse.Adapter]:
        author = tse.MemberAdapter(ctx.author)
        member = cls._resolve_target_member(ctx, args)
        target = tse.MemberAdapter(member) if member is not None else author
        channel = tse.ChannelAdapter(ctx.channel)
        # {bot} exposes the bot user (and owner-only stats).
        bot = tse.RedBotAdapter(
            ctx.bot, owner=ctx.author.id in (ctx.bot.owner_ids or set())
        )
        seed = {
            "author": author,
            "user": author,
            "target": target,
            "member": target,
            "channel": channel,
            "bot": bot,
        }
        if ctx.guild:
            guild = tse.GuildAdapter(ctx.guild)
            seed.update(guild=guild, server=guild)
        return seed

    async def _inject_banners(
        self, ctx: commands.Context, seed: Dict[str, tse.Adapter]
    ) -> None:
        # {author}/{user} and {target}/{member} share adapters, so updating "author" and "target" covers all aliases.
        adapters = []
        for key in ("author", "target"):
            adapter = seed.get(key)
            member = getattr(adapter, "object", None)
            if member is not None:
                adapters.append((adapter, member.id))
        if not adapters:
            return
        # Budget is per invocation (on cache misses) so querying multiple unique users doesn't bypass API rate limits.
        needs_fetch = any(not self._banner_is_fresh(user_id) for _, user_id in adapters)
        may_fetch = self._take_banner_budget(ctx) if needs_fetch else False
        for adapter, user_id in adapters:
            url = await self._resolve_banner(ctx, user_id, may_fetch=may_fetch)
            if url is not None:
                adapter._attributes["banner"] = url

    def _banner_is_fresh(self, user_id: int) -> bool:
        cached = self._banner_cache.get(user_id)
        return cached is not None and time.monotonic() - cached[0] < self.BANNER_CACHE_TTL

    def _take_banner_budget(self, ctx: commands.Context) -> bool:
        """Consume this invoker's fetch token. Returns whether a fetch may run."""
        bucket = self._banner_cooldown.get_bucket(ctx.message)
        return not (bucket is not None and bucket.update_rate_limit())

    async def _resolve_banner(
        self, ctx: commands.Context, user_id: int, *, may_fetch: bool = True
    ) -> Optional[str]:
        # Returns banner URL ("" if none, None if unresolvable). Serves stale cache if `may_fetch` is False.
        now = time.monotonic()
        cached = self._banner_cache.get(user_id)
        if cached is not None and now - cached[0] < self.BANNER_CACHE_TTL:
            return cached[1]
        if not may_fetch:
            return cached[1] if cached is not None else None
        try:
            user = await self.bot.fetch_user(user_id)
        except discord.HTTPException:
            return cached[1] if cached is not None else None
        url = user.banner.url if user.banner else ""
        if len(self._banner_cache) >= self.BANNER_CACHE_MAX:
            for uid, (ts, _) in list(self._banner_cache.items()):
                if now - ts >= self.BANNER_CACHE_TTL:
                    del self._banner_cache[uid]
            if len(self._banner_cache) >= self.BANNER_CACHE_MAX:
                oldest = min(self._banner_cache, key=lambda uid: self._banner_cache[uid][0])
                del self._banner_cache[oldest]
        self._banner_cache[user_id] = (now, url)
        return url

    async def process_tag(
        self,
        ctx: commands.Context,
        tag: Tag,
        *,
        seed_variables: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> Optional[str]:
        seed_variables = {} if seed_variables is None else seed_variables
        # If the tag was invoked with arguments, let {target} fall back to the
        # first raw user id in them (guild members only) when no @mention exists.
        args_adapter = seed_variables.get("args")
        args_text = args_adapter.string if isinstance(args_adapter, tse.StringAdapter) else ""
        seed = self.get_seed_from_context(ctx, args_text)
        # Banner is gateway-absent, so only pay for the REST fetch when the
        # tagscript actually references {author/target/...(banner)}.
        if self.BANNER_RE.search(tag.tagscript):
            await self._inject_banners(ctx, seed)
        seed_variables.update(seed)

        try:
            output = await tag.run(seed_variables, **kwargs)
        except tse.WorkloadExceededError:
            log.warning("Tag %r exceeded the workload limit.", tag.name)
            await ctx.send(
                "This tag produced too much output while running and was stopped."
            )
            return
        if tag.uses % self.USES_PERSIST_INTERVAL == 0:
            await tag.save()
            self._dirty_tags.discard(tag)
        else:
            self._dirty_tags.add(tag)
        dispatch_prefix = "tag" if tag.guild_id else "g-tag"
        self.bot.dispatch("commandstats_action_v2", f"{dispatch_prefix}:{tag}", ctx.guild)
        to_gather = []
        command_messages = []
        # Command index -> the channel a {c(#channel):...} runs in, or the note saying why it was skipped.
        moves: Dict[int, Union[discord.abc.Messageable, str]] = {}
        content = output.body if output.body else None
        # `{author(roleids)}` output >2000 chars is attached as a .txt file; other outputs are truncated.
        send_as_file = False
        if content and len(content) > 2000:
            if self.ROLEIDS_RE.search(tag.tagscript):
                send_as_file = True
            else:
                content = content[:2000]
        actions = output.actions

        if actions:
            try:
                await self.validate_checks(ctx, actions)
            except RequireCheckFailure as error:
                response = error.response
                if response is None:
                    start_adding_reactions(ctx.message, ["❌"])
                elif response.strip():
                    await ctx.send(response[:2000])
                return
            if actions.get("commands"):
                for command in actions["commands"]:
                    split = command.split()
                    if split and split[0] == "invoketag":
                        await ctx.send("Tag looping isn't allowed.")
                        return
                    # Queue empty `{c: }` commands to keep `{sleep}` list indices intact; invalid commands no-op.
                    new = copy(ctx.message)
                    new.content = ctx.prefix + command
                    command_messages.append(new)
                trusted = bool((actions.get("overrides") or {}).get("permissions"))
                for index, raw in (actions.get("command_targets") or {}).items():
                    if index < len(command_messages):
                        moves[index] = self._command_channel(
                            ctx, actions["commands"][index], raw, tag.tagscript, trusted=trusted
                        )

        # Built after the tag-looping check so an aborted tag neither deletes nor leaks a coroutine.
        markers: List[Tuple[Tuple[int, int], Callable[[], Awaitable[Any]]]] = []
        if delete := actions.get("delete", False):
            markers.append((actions.get("delete_at", (0, 0)), partial(self.delete_quietly, ctx)))
        if delete is False and (reactu := actions.get("reactu")):
            markers.append(
                (
                    actions.get("reactu_at", (0, 0)),
                    partial(self.react_to_list, ctx, ctx.message, reactu),
                )
            )

        # Commands run before tag response by default; `[p]tagsettings responsefirst` flips this order.
        silent = actions.get("silent", False)
        reply = actions.get("reply", False)
        overrides = actions.get("overrides", {})
        sleeps = actions.get("sleeps") or []

        async def run_commands() -> None:
            # {sleep} blocks live in this phase too, so a tag with only sleeps
            # still pauses before its response is posted.
            if command_messages or sleeps or markers:
                await self.process_commands(
                    command_messages, silent, reply, overrides, sleeps, markers, moves
                )

        async def post_response() -> None:
            msg = await self.send_tag_response(
                ctx, actions, content, as_file=send_as_file, tagscript=tag.tagscript
            )
            if msg and (react := actions.get("react")):
                # A task so reactions start now; the gather below still awaits it and holds the reference.
                to_gather.append(asyncio.create_task(self.react_to_list(ctx, msg, react)))

        if self.send_response_first:
            await post_response()
            await run_commands()
        else:
            await run_commands()
            await post_response()

        if to_gather:
            await asyncio.gather(*to_gather)

    @staticmethod
    async def send_quietly(
        destination: discord.abc.Messageable, content: Optional[str] = None, **kwargs: Any
    ) -> Optional[discord.Message]:
        with contextlib.suppress(discord.HTTPException):
            return await destination.send(content, **kwargs)

    async def send_tag_response(
        self,
        ctx: commands.Context,
        actions: Dict[str, Any],
        content: Optional[str] = None,
        *,
        as_file: bool = False,
        tagscript: str = "",
        **kwargs: Any,
    ) -> Optional[discord.Message]:
        destination = ctx.channel
        embed = actions.get("embed")
        components_v2 = actions.get("components_v2")
        replying = False

        if reply := actions.get("reply"):
            if reply:
                replying = True

        if target := actions.get("target"):
            if target == "dm":
                destination = ctx.author
            elif target == "reply":
                replying = True
            else:
                chan = self.find_channel(ctx.guild, target)
                # A channel the member picked (through {args} and the like) must be one they can post in.
                if (
                    chan is not None
                    and self.can_post(chan)
                    and (
                        self.named_in_script(tagscript, target, chan)
                        or self.can_post(chan, ctx.author)
                    )
                ):
                    destination = chan

        if not (content or embed is not None or components_v2):
            return

        if components_v2:
            # Components V2 layout replaces content/embeds; plain text becomes the first block, embed is dropped.
            leading = content
            if as_file and content:
                # {author(roleids)} overflow: keep it as a .txt attachment
                # rather than folding a huge id list into the layout.
                kwargs.setdefault("files", []).append(
                    text_to_file(content, filename="roleids.txt")
                )
                leading = None
            kwargs["view"] = tse.build_components_v2_view(components_v2, leading)
            content = None
        else:
            kwargs["embed"] = embed

        if allowed_mentions := actions.get("allowed_mentions"):
            if isinstance(ctx.author, discord.Member):
                if (
                    await self.bot.is_owner(ctx.author)
                    or ctx.author.guild_permissions.manage_guild
                    or allowed_mentions.get("override", False)
                ):
                    mentions = allowed_mentions.get("mentions", True)
                    if isinstance(mentions, list):
                        roles: List[discord.Role] = await self._get_roles(ctx, mentions)
                        if roles:
                            kwargs["allowed_mentions"] = discord.AllowedMentions(roles=roles)
                    else:
                        kwargs["allowed_mentions"] = discord.AllowedMentions(roles=mentions)

        if replying:
            ref = ctx.message.to_reference(fail_if_not_exists=False)
            kwargs["reference"] = ref

        # Only set for {author(roleids)} overflow: send the full list as a .txt
        # attachment instead of truncating it. Any embed/reply still applies.
        if content and as_file:
            kwargs.setdefault("files", []).append(
                text_to_file(content, filename="roleids.txt")
            )
            content = None

        return await self.send_quietly(destination, content, **kwargs)

    async def process_commands(
        self,
        messages: List[discord.Message],
        silent: bool,
        reply: bool,
        overrides: Dict[Any, Any],
        sleeps: Optional[List[Dict[str, Any]]] = None,
        markers: Optional[List[Tuple[Tuple[int, int], Callable[[], Awaitable[Any]]]]] = None,
        moves: Optional[Dict[int, Union[discord.abc.Messageable, str]]] = None,
    ) -> None:
        moves = moves or {}
        # Runs commands sequentially with {sleep} blocks; uses coroutine factories to avoid un-awaited coroutine leaks on failure.
        sleeps = sleeps or []
        timeline: List[Tuple[str, Callable[[], Awaitable[Any]]]] = []
        for index, message in enumerate(messages):
            timeline.extend(("sleep", step) for step in self._sleeps_at(sleeps, index))
            timeline.append(
                (
                    "command",
                    partial(
                        self.process_command, message, silent, reply, overrides, moves.get(index)
                    ),
                )
            )
        # Trailing sleeps (or all sleeps in tags without command blocks).
        timeline.extend(
            ("sleep", step) for step in self._sleeps_at(sleeps, len(messages), trailing=True)
        )

        # A marker runs before the first step reaching its recorded counts; stable sort keeps delete first on ties.
        pending = sorted(markers or [], key=lambda marker: marker[0])
        steps: List[Callable[[], Awaitable[Any]]] = []
        done = {"command": 0, "sleep": 0}
        for kind, step in timeline:
            while pending and pending[0][0] <= (done["command"], done["sleep"]):
                steps.append(pending.pop(0)[1])
            steps.append(step)
            done[kind] += 1
        steps.extend(step for _, step in pending)

        for position, step in enumerate(steps):
            if position:
                # Space out consecutive steps to avoid rate-limit bursts.
                await asyncio.sleep(0.10)
            await step()

    @staticmethod
    def _sleeps_at(
        sleeps: List[Dict[str, Any]], index: int, *, trailing: bool = False
    ) -> List[Callable[[], Awaitable[Any]]]:
        return [
            partial(asyncio.sleep, sleep["seconds"])
            for sleep in sleeps
            if (sleep["index"] >= index if trailing else sleep["index"] == index)
        ]

    async def process_command(
        self,
        command_message: discord.Message,
        silent: bool,
        reply: bool,
        overrides: Dict[Any, Any],
        move: Union[discord.abc.Messageable, str, None] = None,
    ) -> None:
        if isinstance(move, str):
            await self.send_quietly(
                command_message.channel, move, allowed_mentions=discord.AllowedMentions.none()
            )
            return
        if move is not None:
            command_cls = SilentMovedContext if silent else MovedContext
        else:
            command_cls = SilentContext if silent else (ReplyContext if reply else commands.Context)
        ctx: Union[SilentContext, ReplyContext, MovedContext, SilentMovedContext, commands.Context] = (
            await self.bot.get_context(command_message, cls=command_cls)
        )
        if not ctx.valid:
            return
        if move is not None:
            # Only the channel moves: checks and output use it, while ticks and deletes still hit the real message.
            ctx.channel = move
            for cached in ("permissions", "bot_permissions"):
                ctx.__dict__.pop(cached, None)
            if not await self.bot.ignored_channel_or_guild(ctx):
                command = command_message.content[len(ctx.prefix) :]
                await self.send_quietly(
                    command_message.channel,
                    self._skip_note(command, f"I ignore commands in {move.mention}."),
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                return
        if overrides:
            ctx.command = self.handle_overrides(ctx.command, overrides)
        await self.bot.invoke(ctx)

    def find_channel(
        self, guild: Optional[discord.Guild], raw: str
    ) -> Optional[Union[discord.abc.GuildChannel, discord.Thread]]:
        """A channel or thread in ``guild`` by mention, ID, ``#name`` or name."""
        if guild is None:
            return None
        raw = raw.strip()
        if match := self.CHANNEL_REF_RE.fullmatch(raw):
            return guild.get_channel_or_thread(int(match.group(1) or match.group(2)))
        name = raw[1:].strip() if raw.startswith("#") else raw
        if not name:
            return None
        # Channels that take messages win over a category or forum of the same name.
        pools = (
            [*guild.text_channels, *guild.voice_channels, *guild.stage_channels, *guild.threads],
            guild.channels,
        )
        for pool in pools:
            for same in (lambda c: c.name == name, lambda c: c.name.casefold() == name.casefold()):
                found = discord.utils.find(same, pool)
                if found is not None:
                    return found
        return None

    @staticmethod
    def can_post(
        channel: Union[discord.abc.GuildChannel, discord.Thread],
        member: Optional[Union[discord.Member, discord.User]] = None,
    ) -> bool:
        """Whether ``member`` (the bot by default) can post in ``channel``."""
        member = channel.guild.me if member is None else member
        if not isinstance(channel, discord.abc.Messageable) or not isinstance(member, discord.Member):
            return False
        perms = channel.permissions_for(member)
        if isinstance(channel, discord.Thread):
            unlocked = not channel.locked or perms.manage_threads
            return perms.view_channel and perms.send_messages_in_threads and unlocked
        return perms.view_channel and perms.send_messages

    @staticmethod
    def named_in_script(
        tagscript: str, raw: str, channel: Union[discord.abc.GuildChannel, discord.Thread]
    ) -> bool:
        """Whether the tag's own script names ``channel``, so its author chose it."""
        script = tagscript.casefold()
        if str(channel.id) in script:
            return True
        name = re.escape(channel.name.casefold())
        if re.search(rf"#{name}(?![\w-])", script):
            return True
        # A bare name counts only as the block's own parameter, as in {c(mod-reports):...}.
        bare = re.escape(raw.strip().casefold())
        return bool(bare) and re.search(rf"\(\s*{bare}\s*\)|\.\s*{bare}\s*:", script) is not None

    @staticmethod
    def _skip_note(command: str, reason: str) -> str:
        return f"Skipped {inline(command.strip() or 'an empty command')}: {reason}"

    def _command_channel(
        self,
        ctx: commands.Context,
        command: str,
        raw: str,
        tagscript: str = "",
        *,
        trusted: bool = False,
    ) -> Union[discord.abc.Messageable, str, None]:
        """Where a ``{c(#channel):...}`` command runs, or the note saying why it can't."""
        if ctx.guild is None:
            return self._skip_note(command, "commands only move to another channel in a server.")
        channel = self.find_channel(ctx.guild, raw)
        if channel is None:
            return self._skip_note(command, f"I can't find the channel {inline(raw.strip())}.")
        if channel == ctx.channel:
            return None
        if not isinstance(channel, discord.abc.Messageable):
            return self._skip_note(command, f"{channel.mention} can't hold messages.")
        if not self.can_post(channel):
            return self._skip_note(command, f"I can't post in {channel.mention}.")
        # {override(permissions)} vouches for the member, as it does for the command's own checks.
        if not (
            trusted
            or self.named_in_script(tagscript, raw, channel)
            or self.can_post(channel, ctx.author)
        ):
            return self._skip_note(command, f"you can't post in {channel.mention}.")
        return channel

    @classmethod
    def handle_overrides(
        cls, command: commands.Command, overrides: Dict[str, Any]
    ) -> commands.Command:
        overriden_command = copy(command)
        # `command.copy()` is avoided because it converts `ctx` into a regular argument.
        requires: commands.Requires = copy(command.requires)
        priv_level = requires.privilege_level
        if priv_level not in (
            commands.PrivilegeLevel.NONE,
            commands.PrivilegeLevel.BOT_OWNER,
            commands.PrivilegeLevel.GUILD_OWNER,
        ):
            if overrides["admin"] and priv_level is commands.PrivilegeLevel.ADMIN:
                requires.privilege_level = commands.PrivilegeLevel.NONE
            elif overrides["mod"] and priv_level is commands.PrivilegeLevel.MOD:
                requires.privilege_level = commands.PrivilegeLevel.NONE

        if overrides["permissions"] and requires.user_perms:
            requires.user_perms = discord.Permissions.none()
        overriden_command.requires = requires

        if all_commands := getattr(overriden_command, "all_commands", None):
            all_commands = all_commands.copy()
            for name, child in all_commands.copy().items():
                all_commands[name] = cls.handle_overrides(child, overrides)
            overriden_command.all_commands = all_commands
        return overriden_command

    async def _get_roles(self, ctx: commands.Context, mentions: List[str]) -> List[discord.Role]:
        tasks: List[Coroutine[Any, Any, Optional[discord.Role]]] = [
            self._convert_roles_silently(ctx, argument) for argument in mentions
        ]
        converted: List[Optional[discord.Role]] = await asyncio.gather(*tasks)
        return [role for role in converted if role is not None]

    async def _convert_roles_silently(
        self, ctx: commands.Context, argument: str
    ) -> Optional[discord.Role]:
        with contextlib.suppress(commands.RoleNotFound):
            return await self.role_converter.convert(ctx, argument.strip("@"))
        return None

    async def validate_checks(self, ctx: commands.Context, actions: Dict[str, Any]) -> None:
        to_gather = []
        if requires := actions.get("requires"):
            to_gather.append(self.validate_requires(ctx, requires))
        if blacklist := actions.get("blacklist"):
            to_gather.append(self.validate_blacklist(ctx, blacklist))
        if to_gather:
            await asyncio.gather(*to_gather)

    @staticmethod
    def _author_roles(ctx: commands.Context) -> List[discord.Role]:
        # Tags are invokable in DMs, where ctx.author is a User with no `roles`.
        return getattr(ctx.author, "roles", [])

    async def validate_requires(self, ctx: commands.Context, requires: Dict[str, Any]) -> None:
        for argument in requires["items"]:
            role_or_channel = await self.role_or_channel_convert(ctx, argument)
            if not role_or_channel:
                continue
            if (
                isinstance(role_or_channel, discord.Role)
                and role_or_channel in self._author_roles(ctx)
                or not isinstance(role_or_channel, discord.Role)
                and role_or_channel == ctx.channel
            ):
                return
        raise WhitelistCheckFailure(requires["response"])

    async def validate_blacklist(self, ctx: commands.Context, blacklist: Dict[str, Any]) -> None:
        for argument in blacklist["items"]:
            role_or_channel = await self.role_or_channel_convert(ctx, argument)
            if not role_or_channel:
                continue
            if (
                isinstance(role_or_channel, discord.Role)
                and role_or_channel in self._author_roles(ctx)
                or not isinstance(role_or_channel, discord.Role)
                and role_or_channel == ctx.channel
            ):
                raise BlacklistCheckFailure(blacklist["response"])

    async def role_or_channel_convert(
        self, ctx: commands.Context, argument: str
    ) -> Optional[Union[discord.Role, discord.abc.GuildChannel, discord.Thread]]:
        with contextlib.suppress(commands.CommandError):
            return await self.role_converter.convert(ctx, argument)
        return self.find_channel(ctx.guild, argument)

    async def react_to_list(
        self, ctx: commands.Context, message: discord.Message, args: List[str]
    ) -> None:
        if not (message and args):
            return
        for arg in args:
            try:
                arg = await self.emoji_converter.convert(ctx, arg)
            except commands.BadArgument:
                pass
            try:
                await message.add_reaction(arg)
            except discord.HTTPException:
                pass

    @staticmethod
    async def delete_quietly(ctx: commands.Context) -> None:
        if ctx.channel.permissions_for(ctx.me).manage_messages:
            try:
                await ctx.message.delete()
            except discord.HTTPException:
                pass
