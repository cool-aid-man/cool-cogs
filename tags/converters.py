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
from typing import Any, Match, Optional, Pattern

import discord
from discord.utils import escape_mentions
from redbot.core import commands

from .errors import TagError
from .objects import Tag
from .utils import MAX_TAG_NAME_LENGTH

PASTEBIN_RE: Pattern[str] = re.compile(
    r"(?:https?://(?:www\.)?)?pastebin\.com/(?:raw/)?([a-zA-Z0-9]+)"
)
# Like Discord, a fence's first line is a language only when it's one word followed by a newline.
CODE_FENCE_RE: Pattern[str] = re.compile(r"```(?:[\w+#.-]*[ \t]*\n)?(.*?)\n?```", re.DOTALL)
DOUBLE_TICK_RE: Pattern[str] = re.compile(r"``(?!`)(.+?)(?<!`)``", re.DOTALL)
SINGLE_TICK_RE: Pattern[str] = re.compile(r"`([^`]+)`")


def unwrap_code(text: str) -> str:
    """
    The script inside one code block or inline code wrapped around all of ``text``.

    Discord leaves text in code alone, so ``{c:ping}`` isn't turned into ``{©ping}``
    there. Anything else, including two code blocks, is returned unchanged.
    """
    stripped = text.strip()
    if match := CODE_FENCE_RE.fullmatch(stripped):
        inner = match.group(1)
        if "```" in inner:
            return text
    elif match := DOUBLE_TICK_RE.fullmatch(stripped):
        inner = match.group(1)
        if "``" in inner:
            return text
        # Discord drops one space on each side, which lets inline code start or end with a backtick.
        if len(inner) > 2 and inner.startswith(" ") and inner.endswith(" "):
            inner = inner[1:-1]
    elif match := SINGLE_TICK_RE.fullmatch(stripped):
        inner = match.group(1)
    else:
        return text
    return inner if inner.strip() else text


class TagSearcher:
    def __init__(self, **search_kwargs: Any) -> None:
        self.search_kwargs = search_kwargs

    def get_tag(self, ctx: commands.Context, argument: str):
        return ctx.cog.get_tag(ctx.guild, argument, **self.search_kwargs)


class TagName(TagSearcher, commands.Converter[str]):
    def __init__(self, *, allow_named_tags: bool = False, **kwargs):
        self.allow_named_tags: bool = allow_named_tags
        super().__init__(**kwargs)

    async def convert(self, ctx: commands.Context, argument: str) -> str:
        # Normalise first so validation checks run against the final stored tag name.
        argument = "".join(argument.split())

        if len(argument) > MAX_TAG_NAME_LENGTH:
            raise commands.BadArgument(
                f"Tag names cannot be longer than {MAX_TAG_NAME_LENGTH} characters "
                f"(**{len(argument)}**)."
            )

        command = ctx.bot.get_command(argument)
        if command:
            raise commands.BadArgument(f"`{argument}` is already a registered command.")

        if not self.allow_named_tags:
            await ctx.cog.ensure_loaded(ctx.guild)
            tag = self.get_tag(ctx, argument)
            if tag:
                raise commands.BadArgument(f"`{argument}` is already a registered tag or alias.")

        return argument


class TagConverter(TagSearcher, commands.Converter[Tag]):
    async def convert(self, ctx: commands.Context, argument: str) -> Tag:
        if not ctx.guild and not await ctx.bot.is_owner(ctx.author):
            raise commands.BadArgument("Tags can only be used in guilds.")

        await ctx.cog.ensure_loaded(ctx.guild)
        tag = self.get_tag(ctx, argument)
        if tag:
            return tag
        else:
            raise commands.BadArgument(f'Tag "{escape_mentions(argument)}" not found.')


GlobalTagConverter: TagConverter = TagConverter(check_global=True, global_priority=True)
GuildTagConverter: TagConverter = TagConverter(check_global=False, global_priority=False)


class TagScriptConverter(commands.Converter[str]):
    async def convert(self, ctx: commands.Context, argument: str) -> str:
        return await self.validate(ctx, unwrap_code(argument))

    @staticmethod
    async def validate(ctx: commands.Context, tagscript: str) -> str:
        try:
            await ctx.cog.validate_tagscript(ctx, tagscript)
        except TagError as e:
            raise commands.BadArgument(str(e))
        return tagscript


class PastebinConverter(TagScriptConverter):
    async def convert(self, ctx: commands.Context, argument: str) -> str:
        match: Optional[Match[str]] = PASTEBIN_RE.match(argument)
        if not match:
            raise commands.BadArgument(f"`{argument}` is not a valid Pastebin link.")
        paste_id: Any = match.group(1)
        async with ctx.cog.session.get(f"https://pastebin.com/raw/{paste_id}") as resp:
            if resp.status != 200:
                raise commands.BadArgument(f"`{argument}` is not a valid Pastebin link.")
            tagscript = await resp.text()
        # A paste is raw text, never Discord markdown, so it's saved as written.
        return await self.validate(ctx, tagscript)


class MessageConverter(commands.MessageConverter):
    async def convert(self, ctx: commands.Context, argument: str = None) -> discord.Message:
        try:
            return await super().convert(ctx, argument)
        except Exception:
            if (
                hasattr(ctx.message, "reference")
                and ctx.message.reference is not None
                and isinstance(ctx.message.reference.resolved, discord.Message)
            ):
                return ctx.message.reference.resolved
            raise commands.BadArgument(
                "Could not find a message with the ID.",
            )
