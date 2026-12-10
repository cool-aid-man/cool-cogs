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

import ast
import inspect
import logging
import re
import textwrap
import traceback
from types import CodeType
from typing import Dict, Iterator, List, Literal, Optional, Pattern

import discord
import TagScriptEngine as tse
from redbot.core import Config, commands
from redbot.core.utils import AsyncIter
from redbot.core.utils.chat_formatting import humanize_list, pagify

from ..abc import MixinMeta
from ..blocks import ContextVariableBlock, ConverterBlock
from ..errors import BlockCompileError
from ..objects import Tag, dispatch_tag_change
from ..store import GLOBAL
from ..utils import DEFAULT_COMMAND_LIMIT, MAX_COMMAND_LIMIT, menu
from ..views import ConfirmationView

log = logging.getLogger("red.coolaid.tags.owner")

START_CODE_BLOCK_RE: Pattern[str] = re.compile(r"^((```[\w.+\-]+\n+(?!```))|(```\n*))")


def _cleanup_code(content: str) -> str:
    if content.startswith("```") and content.endswith("```"):
        return START_CODE_BLOCK_RE.sub("", content)[:-3].rstrip("\n")

    return content.strip("` \n")


class OwnerCommands(MixinMeta):
    def __init__(self):
        self.custom_command_engine = tse.Interpreter([ContextVariableBlock(), ConverterBlock()])
        super().__init__()

    @staticmethod
    def _get_pages(message: str) -> Iterator[str]:
        return pagify(message, delims=["\n", " "], priority=True, shorten_by=10)

    @staticmethod
    def _async_compile(source: str, filename: str, mode: Literal["eval", "exec"]) -> CodeType:
        return compile(
            source,
            filename,
            mode,
            flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT,
            optimize=0,
            dont_inherit=True,
        )

    @staticmethod
    def _sanitize_output(ctx: commands.Context, to_sanitize: str) -> str:
        token = ctx.bot.http.token
        if token:
            return re.sub(re.escape(token), "[SANITIZED]", to_sanitize, flags=re.I)
        return to_sanitize

    async def compile_blocks(self, data: Optional[Dict] = None) -> List[tse.Block]:
        blocks = []
        failed = []
        blocks_data = data["blocks"] if data else await self.config.blocks()
        for name, block_code in blocks_data.items():
            # Isolate block registration so one broken block doesn't crash engine setup for all tags.
            try:
                blocks.append(self.compile_block(block_code))
            except Exception as exc:
                log.exception("Failed to compile the custom block %r.", name, exc_info=exc)
                failed.append(name)
        if failed:
            self.create_task(
                self.bot.send_to_owners(
                    "The Tags cog could not compile {} custom block(s) and loaded without "
                    "{}. Check your logs for the traceback.".format(
                        len(failed), humanize_list([f"`{name}`" for name in failed])
                    )
                )
            )
        return blocks

    def compile_block(self, code: str) -> tse.Block:
        to_compile = "def func():\n%s" % textwrap.indent(code, "  ")
        compiled = self._async_compile(to_compile, "<string>", "exec")
        env = globals().copy()
        env["bot"] = self.bot
        env["tags"] = self
        exec(compiled, env)
        result = env["func"]()
        if not (inspect.isclass(result) and issubclass(result, tse.Block)):
            raise BlockCompileError(f"code must return a {tse.Block}, not {type(result)}")
        log.debug("compiled block, result: %r", result)
        return result

    @staticmethod
    def test_block(block: tse.Block) -> None:
        interpreter = tse.Interpreter([block()])
        interpreter.process("{test}")

    @commands.is_owner()
    @commands.group(aliases=["tagset"])
    async def tagsettings(self, ctx: commands.Context):
        """Manage Tags cog settings."""

    @tagsettings.command("settings")
    async def tagsettings_settings(self, ctx: commands.Context):
        """
        View Tags settings.
        """
        data = await self.config.all()
        description = [
            f"**AsyncInterpreter**: `{data['async_enabled']}`",
            f"**Dot Parameter Parsing**: `{data['dot_parameter']}`",
            f"**Response Before Commands**: `{data['send_response_first']}`",
            f"**Command Block Limit**: `{data['command_limit']}`",
            f"**Custom Blocks**: `{len(data['blocks'])}`",
            f"**Global Limit**: `{data['max_tags_limit']}`",
        ]
        # Not guild_only: an owner can run every other tagset command in DMs, so
        # they can read the settings there too - just without the guild row.
        if ctx.guild is not None:
            guild_data = await self.config.guild(ctx.guild).all()
            description.append(
                f"**Guild Limit**: `{guild_data['max_tags_limit']} (ID: {ctx.guild.id})`"
            )
        embed = discord.Embed(
            title="Tags Settings",
            color=await ctx.embed_color(),
            description="\n".join(description),
        )
        await ctx.send(embed=embed)

    @tagsettings.group("block")
    async def tagsettings_block(self, ctx: commands.Context):
        """
        Manage custom TagScript blocks.
        """

    @tagsettings_block.command("add")
    async def tagsettings_block_add(
        self, ctx: commands.Context, name: str, *, code: _cleanup_code
    ):
        """
        Add a custom block to the TagScript interpreter.

        The passed code must return a block class that inherits from `TagScriptEngine.Block`.
        """
        try:
            block = self.compile_block(code)
            self.test_block(block)
        except SyntaxError as e:
            if e.text is None:
                error = self._get_pages("{0.__class__.__name__}: {0}".format(e))
            else:
                error = self._get_pages(
                    "{0.text}\n{1:>{0.offset}}\n{2}: {0}".format(e, "^", type(e).__name__)
                )
            return await ctx.send_interactive(error)
        except Exception as e:
            exc = "".join(traceback.format_exception(e.__class__, e, e.__traceback__))
            response = self._sanitize_output(ctx, exc)
            return await ctx.send_interactive(self._get_pages(response), box_lang="py")

        async with self.config.blocks() as b:
            b[name] = code
        await self.initialize_interpreter()
        await ctx.send(f"Added block `{block.__name__}` to the Tags interpreter.")

    @tagsettings_block.command("remove", aliases=["delete"])
    async def tagsettings_block_remove(self, ctx: commands.Context, name: str):
        """
        Remove a custom block from the TagScript interpreter.
        """
        if name not in await self.config.blocks():
            return await ctx.send("That block doesn't exist.")

        msg = f"Are you sure you want to permanently delete the custom block `{name}`?"
        if not await ConfirmationView.confirm(ctx, msg, cancel_message="Block deletion cancelled."):
            return

        async with self.config.blocks() as b:
            if name not in b:
                return await ctx.send("That block doesn't exist.")
            del b[name]
        await self.initialize_interpreter()
        await ctx.send(f"Deleted block `{name}`.")

    @tagsettings_block.command("list")
    async def tagsettings_block_list(self, ctx: commands.Context):
        """
        List all custom blocks in the TagScript interpreter.
        """
        blocks = await self.config.blocks()
        if not blocks:
            return await ctx.send("No custom blocks found.")
        description = [f"`{name}` - {len(code)} characters" for name, code in blocks.items()]
        embed = discord.Embed(
            title="Custom TagScript Blocks",
            color=await ctx.embed_color(),
            description="\n".join(description),
        )
        await menu(ctx, [embed])

    @tagsettings_block.command("show")
    async def tagsettings_block_show(self, ctx: commands.Context, name: str):
        """
        Show the code of a custom block.
        """
        blocks = await self.config.blocks()
        if not blocks:
            return await ctx.send("No custom blocks found.")
        try:
            code = blocks[name]
        except KeyError:
            return await ctx.send("That block doesn't exist.")
        await ctx.send_interactive(self._get_pages(code), box_lang="py")

    @tagsettings.command("async")
    async def tagsettings_async(self, ctx: commands.Context, true_or_false: bool = None):
        """
        Toggle using the asynchronous TagScript interpreter.

        If you aren't a developer or don't know what this is, there's no reason for you to change it.
        """
        target_state = true_or_false if true_or_false is not None else not self.async_enabled
        await self.config.async_enabled.set(target_state)
        await self.initialize_interpreter()
        asynchronous = "asynchronous" if target_state else "synchronous"
        await ctx.send(f"The TagScript interpreter is now {asynchronous}.")

    @tagsettings.command("dotparam")
    async def tagsettings_dotparam(self, ctx: commands.Context, true_or_false: bool = None):
        """
        Toggle the TagScript parsing style.

        If `dot_parameter` is enabled, TagScript blocks will parse like this:
        `{declaration.parameter:payload}`
        instead of:
        `{declaration(parameter):payload}`
        """
        target_state = true_or_false if true_or_false is not None else not self.dot_parameter
        await self.config.dot_parameter.set(target_state)
        await self.initialize_interpreter()
        enabled = "enabled" if target_state else "disabled"
        parameter = ".parameter" if target_state else "(parameter)"
        await ctx.send(
            f"`dot parameter` parsing has been {enabled}.\n"
            "Blocks will be parsed like this: `{declaration%s:payload}`." % parameter
        )

    @tagsettings.command("responsefirst")
    async def tagsettings_responsefirst(
        self, ctx: commands.Context, true_or_false: bool = None
    ):
        """
        Toggle whether a tag posts its response before or after its commands.

        A tag's `{command}`/`{c}` blocks always run one after another in the
        order they appear. This setting controls where the tag's own response
        (text/embed/component) lands relative to them.

        When enabled, the response is sent **before** the commands run.
        When disabled (the default), the commands run **first** and the response
        is sent **after** them.
        """
        target_state = (
            true_or_false if true_or_false is not None else not self.send_response_first
        )
        await self.config.send_response_first.set(target_state)
        self.send_response_first = target_state
        placement = "before" if target_state else "after"
        await ctx.send(f"A tag's response will now be sent {placement} its commands run.")

    @tagsettings.command("commandlimit", aliases=["cmdlimit"])
    async def tagsettings_commandlimit(self, ctx: commands.Context, amount: str = None):
        """
        Change how many `{command}` blocks a single tag may use.

        Run without an argument to see the default and the current value.
        Pass `default` (or `reset`) to go back to the default.

        Everyone who invokes a tag runs every command block inside it, so
        raising this increases how much a single tag invocation can do.

        **Examples:**
        `[p]tagset commandlimit`
        `[p]tagset commandlimit 5`
        `[p]tagset commandlimit default`
        """
        current = self.command_limit
        if amount is None:
            await ctx.send(
                "**Command block limit**\n"
                f"Default: `{DEFAULT_COMMAND_LIMIT}`\n"
                f"Current: `{current}`\n"
                f"Pass a value between `1` and `{MAX_COMMAND_LIMIT}`, or `default` to reset."
            )
            return

        if amount.lower() in ("default", "reset"):
            target = DEFAULT_COMMAND_LIMIT
        else:
            try:
                target = int(amount)
            except ValueError:
                return await ctx.send(
                    f"`{amount}` isn't a number. Pass a value between `1` and "
                    f"`{MAX_COMMAND_LIMIT}`, or `default` to reset."
                )
            if not 1 <= target <= MAX_COMMAND_LIMIT:
                return await ctx.send(
                    f"The command block limit must be between `1` and `{MAX_COMMAND_LIMIT}`."
                )

        if target == current:
            return await ctx.send(f"The command block limit is already `{current}`.")

        if target > current:
            msg = (
                f"Raise the command block limit from `{current}` to `{target}`?\n\n"
                "Every command block in a tag runs each time **anyone** invokes that tag, and "
                "many people can invoke it at once. A higher limit means one tag can fire more "
                "commands per use, which can spam the API, hit Discord's rate limits and slow "
                "your bot down."
            )
            if not await ConfirmationView.confirm(
                ctx, msg, cancel_message="Command block limit unchanged."
            ):
                return

        await self.config.command_limit.set(target)
        await self.initialize_interpreter()
        suffix = " (the default)" if target == DEFAULT_COMMAND_LIMIT else ""
        await ctx.send(f"Tags may now use up to `{target}` command block(s){suffix}.")

    @tagsettings.group("limit")
    async def tagsettings_limit(self, ctx: commands.Context):
        """
        Change the global and guild limit for tags.
        """

    @commands.guild_only()
    @tagsettings_limit.command("guild")
    async def tagsettings_limit_guild(
        self,
        ctx: commands.Context,
        amount: commands.Range[int, 150, 500],
        guild: Optional[discord.Guild] = None,
    ):
        """
        Change the guild limit for tags.
        """
        if guild is None:
            guild: discord.Guild = ctx.guild
        await self.config.guild(guild).max_tags_limit.set(amount)
        await ctx.send(f"Changed the guild limit to {amount}.")

    @tagsettings_limit.command("global")
    async def tagsettings_limit_global(
        self, ctx: commands.Context, amount: commands.Range[int, 150, 500]
    ):
        """
        Change the global limit for tags.
        """
        await self.config.max_tags_limit.set(amount)
        await ctx.send(f"Changed the global limit to {amount}.")

    @commands.is_owner()
    @commands.command()
    async def migratealias(self, ctx: commands.Context):
        """
        Migrate the Alias cog's global and server aliases into tags.

        This converts all aliases created with the Alias cog into tags with command blocks.
        This action cannot be undone.

        **Example:**
        `[p]migratealias`
        """
        msg = "Are you sure you want to migrate Alias data to tags?"
        if not await ConfirmationView.confirm(ctx, msg, cancel_message="Migration cancelled."):
            return

        migrated_guilds = 0
        migrated_guild_alias = 0
        alias_config = Config.get_conf(
            None, 8927348724, cog_name="Alias"  # core cog doesn't use force_registration=True smh
        )  # Red can't change these values without breaking data
        # so while this is sus it is technically safe to use
        alias_config.register_global(entries=[])
        all_guild_data: dict = await alias_config.all_guilds()

        async for guild_id, guild_data in AsyncIter(all_guild_data.items(), steps=100):
            if not guild_data.get("entries"):
                continue
            migrated_guilds += 1
            await self.ensure_loaded(guild_id)
            # One store transaction per guild, not one per alias.
            tags = []
            for alias in guild_data["entries"]:
                tagscript = "{c:%s {args}}" % alias["command"]
                tag = Tag(
                    self,
                    alias["name"],
                    tagscript,
                    author_id=alias["creator"],
                    guild_id=guild_id,
                    uses=alias["uses"],
                )
                tag.add_to_cache()
                tags.append(tag)
            await self._import_tags(ctx, guild_id, tags)
            migrated_guild_alias += len(tags)
        await ctx.send(
            f"Migrated {migrated_guild_alias} aliases from {migrated_guilds} "
            "servers to tags. Moving on to global aliases.."
        )

        global_tags = []
        async for entry in AsyncIter(await alias_config.entries(), steps=50):
            tagscript = "{c:%s {args}}" % entry["command"]
            global_tag = Tag(
                self,
                entry["name"],
                tagscript,
                author_id=entry["creator"],
                uses=entry["uses"],
            )
            global_tag.add_to_cache()
            global_tags.append(global_tag)
        if global_tags:
            await self._import_tags(ctx, GLOBAL, global_tags)
        await ctx.send(f"Migrated {len(global_tags)} global aliases to tags.")

    async def _import_tags(self, ctx: commands.Context, scope: int, tags: List[Tag]) -> None:
        after = {tag.name: tag.to_dict() for tag in tags}
        stored = await self.store.scope_tags(scope)
        before = {name: stored[name] for name in after if name in stored}
        await self.store.put_many(scope, after)
        dispatch_tag_change(self.bot, "import", scope or None, ctx.author, before, after)

    def parse_cc_text(self, content: str) -> str:
        output = self.custom_command_engine.process(content)
        return output.body

    def convert_customcommand(self, guild_id: int, name: str, custom_command: dict) -> Tag:
        author_id = custom_command.get("author", {"id": None})["id"]
        response = custom_command["response"]
        if isinstance(response, str):
            tagscript = self.parse_cc_text(response)
        else:
            tag_lines = []
            indices = []
            for index, response_text in enumerate(response, 1):
                script = self.parse_cc_text(response_text)
                # `choice_N`, not `choice.N` - a dot in the variable name breaks
                # the lookup when the owner has [p]tagset dotparam enabled.
                tag_lines.append("{=(choice_%s):%s}" % (index, script))
                indices.append(index)
            random_block = "{#:%s}" % ",".join(str(i) for i in indices)
            tag_lines.append("{=(chosen):%s}" % random_block)
            tag_lines.append("{choice_{chosen}}")
            tagscript = "\n".join(tag_lines)
        return Tag(self, name, tagscript, guild_id=guild_id, author_id=author_id)

    @commands.is_owner()
    @commands.command(aliases=["migratecustomcommands"])
    async def migratecustomcom(self, ctx: commands.Context):
        """
        Migrate the CustomCommand cog's server commands into tags.

        This converts all custom commands created into tags with the command text as TagScript.
        Randomized commands are converted into random blocks.
        Commands with converters are converted into indexed args blocks.
        This action cannot be undone.

        **Example:**
        `[p]migratecustomcom`
        """
        msg = "Are you sure you want to migrate CustomCommands data to tags?"
        if not await ConfirmationView.confirm(ctx, msg, cancel_message="Migration cancelled."):
            return

        cc_config = Config.get_conf(None, 414589031223512, cog_name="CustomCommands")
        migrated_guilds = 0
        migrated_ccs = 0
        all_guild_data: dict = await cc_config.all_guilds()

        failed = []
        async for guild_id, guild_data in AsyncIter(all_guild_data.items(), steps=100):
            if not guild_data.get("commands"):
                continue
            migrated_guilds += 1
            await self.ensure_loaded(guild_id)
            tags = []
            for name, command in guild_data["commands"].items():
                if not command:
                    continue  # some keys in custom commands config are None instead of being deleted
                try:
                    tag = self.convert_customcommand(guild_id, name, command)
                except Exception as exc:
                    # Skip and report at the end rather than aborting the run
                    # half-done with no way to resume.
                    log.exception(
                        "An exception occured while converting custom command %s (%r) from guild %s",
                        name,
                        command,
                        guild_id,
                        exc_info=exc,
                    )
                    failed.append(f"`{name}` (server {guild_id})")
                    continue
                tag.add_to_cache()
                tags.append(tag)
            # One store transaction per guild, not one per command.
            await self._import_tags(ctx, guild_id, tags)
            migrated_ccs += len(tags)
        message = f"Migrated {migrated_ccs} custom commands from {migrated_guilds} servers to tags."
        if failed:
            message += (
                f"\n{len(failed)} could not be converted and were skipped: "
                f"{humanize_list(failed[:10])}. Check your logs and report this to the cog author."
            )
        await ctx.send(message)
