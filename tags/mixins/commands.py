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

import logging
import re
import time
import types
from collections import Counter
from typing import Any, Dict, Final, List, Optional, Pattern, Tuple, Union

import discord
import orjson
import TagScriptEngine as tse
from redbot.core import commands
from redbot.core.utils.chat_formatting import box, humanize_list, inline, pagify, text_to_file
from tabulate import tabulate

from ..abc import MixinMeta
from ..converters import (
    GlobalTagConverter,
    GuildTagConverter,
    MessageConverter,
    PastebinConverter,
    TagConverter,
    TagName,
    TagScriptConverter,
)
from ..docs import BLOCKS
from ..errors import TagFeedbackError, TagWorkloadExceeded
from ..objects import Tag, dispatch_tag_change
from ..store import GLOBAL
from ..utils import MAX_TAGSCRIPT_WORKLOAD, chunks, menu
from ..views import ConfirmationView

TAG_RE: Pattern[str] = re.compile(r"(?i)(\[p\])?\btag'?s?\b")

DOCS_URL: Final[str] = "https://cool-cogs.readthedocs.io/en/latest/"

log: logging.Logger = logging.getLogger("red.coolaid.tags.commands")


def _sub(match: re.Match) -> str:
    if match.group(1):
        return "[p]tag global"

    repl = "global "
    name = match.group(0)
    repl += name
    if name.istitle():
        repl = repl.title()
    return repl


def copy_doc(original: Union[commands.Command, types.FunctionType]):
    def decorator(overriden: Union[commands.Command, types.FunctionType]):
        doc = original.help if isinstance(original, commands.Command) else original.__doc__
        doc = TAG_RE.sub(_sub, doc)

        if isinstance(overriden, commands.Command):
            overriden._help_override = doc
        else:
            overriden.__doc__ = doc
        return overriden

    return decorator


class Commands(MixinMeta):
    def __init__(self):
        super().__init__()

    @staticmethod
    def generate_tag_list(tags: List[Tag]) -> Dict[str, List[str]]:
        aliases = []
        description = []

        for tag in tags:
            aliases.extend(tag.aliases)
            tagscript = tag.tagscript.replace("\n", " ")
            if len(tagscript) > 23:
                tagscript = tagscript[:20] + "..."
            tagscript = discord.utils.escape_markdown(tagscript)
            description.append(f"`{tag}` - {tagscript}")

        return {"aliases": aliases, "description": description}

    @staticmethod
    async def show_tag_list(
        ctx, data: Dict[str, List[str]], name: str, icon_url: Optional[str] = None
    ) -> None:
        aliases = data["aliases"]
        description = data["description"]
        e = discord.Embed(color=await ctx.embed_color())
        e.set_author(name=name, icon_url=icon_url)

        embeds = []
        pages = list(pagify("\n".join(description)))
        footer = f"{len(description)} tags | {len(aliases)} aliases"
        for index, page in enumerate(pages, 1):
            embed = e.copy()
            embed.description = page
            embed.set_footer(text=f"{index}/{len(pages)} | {footer}")
            embeds.append(embed)
        await menu(ctx, embeds)

    @commands.command(usage="<tag_name> [args]")
    async def invoketag(
        self,
        ctx: commands.Context,
        response: Optional[bool],
        tag_name: str,
        *,
        args: Optional[str] = "",
    ):
        """
        Manually invoke a tag with its name and arguments.

        Everything after the tag name is passed to the tag as its
        `{args}` variable. For example, `[p]invoketag searchitem trophy`
        runs the `searchitem` tag with `{args}` set to `trophy`.

        The optional `response` flag (`True`/`False`) before the tag name
        controls whether a "tag not found" error is sent back to the
        channel; it defaults to `True`.

        Restricting this command with permissions in servers will restrict all members from invoking tags.

        **Examples:**
        `[p]invoketag searchitem trophy`
        `[p]invoketag donate`
        `[p]invoketag False maybetag some args`
        """
        response = True if response is None else response
        try:
            _tag = await TagConverter(check_global=True).convert(ctx, tag_name)
        except commands.BadArgument as e:
            if response is True:
                await ctx.send(e)
        else:
            seed = {"args": tse.StringAdapter(args)}
            await self.process_tag(ctx, _tag, seed_variables=seed)

    @commands.bot_has_permissions(embed_links=True)
    @commands.command()
    async def tags(self, ctx: commands.Context):
        """
        View all tags and aliases.

        This command will show global tags if run in DMs.

        **Example:**
        `[p]tags`
        """
        guild = ctx.guild
        await self.ensure_loaded(guild)
        path = self.guild_tag_cache.get(guild.id, {}) if guild else self.global_tag_cache
        if not path:
            return await ctx.send(
                "This server has no tags." if guild else "No global tags have been added."
            )

        tags = path.keys()
        title = f"Tags in {guild}" if guild else "Global Tags"
        embed = discord.Embed(color=await ctx.embed_color(), title=title)
        footer = f"{len(tags)} tags"
        embeds = []

        description = humanize_list([inline(tag) for tag in tags])
        pages = list(pagify(description))
        for index, page in enumerate(pages, 1):
            e = embed.copy()
            e.description = page
            e.set_footer(text=f"{index}/{len(pages)} | {footer}")
            embeds.append(e)
        await menu(ctx, embeds)

    async def validate_tag_count(self, guild: discord.Guild, *, adding: int = 1) -> None:
        global_max_limit: int = await self.config.max_tags_limit()
        # `adding` checks tag limits once per batch upfront rather than per-tag mid-write.
        tag_count = len(self.get_unique_tags(guild)) + adding
        if guild:
            guild_max_limit: int = await self.config.guild(guild).max_tags_limit()
            if tag_count > guild_max_limit:
                raise TagFeedbackError(
                    f"This server has reached the limit of **{guild_max_limit}** tags."
                )
        elif tag_count > global_max_limit:
            raise TagFeedbackError(
                f"You have reached the limit of **{global_max_limit}** global tags."
            )

    async def create_tag(
        self, ctx: commands.Context, tag_name: str, tagscript: str, *, global_tag: bool = False
    ):
        kwargs = {"author_id": ctx.author.id, "created_at": ctx.message.created_at}
        await self.ensure_loaded(ctx.guild)

        if global_tag:
            guild = None
            tag = self.get_tag(None, tag_name, global_priority=True)
        else:
            guild = ctx.guild
            tag = self.get_tag(guild, tag_name, check_global=False)
            kwargs["guild_id"] = guild.id
        # Only enforce the tag limit when adding new tags, not when editing existing ones.
        if not tag:
            await self.validate_tag_count(guild)

        if tag:
            tag_prefix = tag.name_prefix
            msg = f"`{tag_name}` is already a registered {tag_prefix.lower()}. Would you like to overwrite it?"
            confirmed = await ConfirmationView.confirm(
                ctx, msg, cancel_message=f"{tag_prefix} edit cancelled."
            )
            if not confirmed:
                return
            await ctx.send(await tag.edit_tagscript(tagscript, actor=ctx.author))
            return

        tag = Tag(self, tag_name, tagscript, **kwargs)
        await ctx.send(await tag.initialize(actor=ctx.author))

    @staticmethod
    def _validate_backup(data: Any, *, allowed_keys: Tuple[str, ...]) -> Dict[str, Any]:
        """
        Sanity-check a restore payload before it replaces the server's stored tags.

        Only the attachment *filename* gates a restore, and anyone can fake it.
        Unchecked, a malformed entry would be stored, then skipped with a warning
        on every load.
        """
        if not isinstance(data, dict):
            raise commands.UserFeedbackCheckFailure(
                "That backup file isn't a JSON object, so nothing was restored."
            )
        if unknown := set(data) - set(allowed_keys):
            raise commands.UserFeedbackCheckFailure(
                "That backup file has unexpected keys ({}), so nothing was restored.".format(
                    humanize_list([inline(str(key)) for key in sorted(unknown)])
                )
            )
        tags = data.get("tags", {})
        if not isinstance(tags, dict):
            raise commands.UserFeedbackCheckFailure(
                "The `tags` entry in that backup isn't an object, so nothing was restored."
            )
        for name, tag in tags.items():
            if not isinstance(tag, dict) or not isinstance(tag.get("tag"), str):
                raise commands.UserFeedbackCheckFailure(
                    f"The backup entry for `{name}` is malformed, so nothing was restored."
                )
            created_at = tag.get("created_at")
            if created_at is not None and (
                isinstance(created_at, bool) or not isinstance(created_at, (int, float))
            ):
                raise commands.UserFeedbackCheckFailure(
                    f"The backup entry for `{name}` has an invalid `created_at`, "
                    "so nothing was restored."
                )
            aliases = tag.get("aliases")
            if aliases is not None and (
                not isinstance(aliases, list)
                or not all(isinstance(alias, str) for alias in aliases)
            ):
                raise commands.UserFeedbackCheckFailure(
                    f"The backup entry for `{name}` has invalid `aliases`, "
                    "so nothing was restored."
                )
        return data

    async def rename_tag(self, ctx: commands.Context, tag: Tag, new_name: str) -> None:
        prefix = tag.name_prefix
        msg = (
            f"Are you sure you want to rename {prefix.lower()} `{tag}` to `{new_name}`?\n"
            f"It keeps its **{tag.uses}** uses, its aliases and its creation date - "
            "only the name it is invoked by changes."
        )
        confirmed = await ConfirmationView.confirm(
            ctx, msg, cancel_message=f"{prefix} rename cancelled."
        )
        if not confirmed:
            return
        await ctx.send(await tag.rename(new_name, actor=ctx.author))

    async def delete_tag(self, ctx: commands.Context, tag: Tag) -> None:
        prefix = tag.name_prefix
        msg = f"Are you sure you want to permanently delete {prefix.lower()} `{tag}`?"
        confirmed = await ConfirmationView.confirm(
            ctx, msg, cancel_message=f"{prefix} deletion cancelled."
        )
        if not confirmed:
            return
        await ctx.send(await tag.delete(actor=ctx.author))

    @commands.guild_only()
    @commands.group(aliases=["customcom", "cc", "alias"])
    async def tag(self, ctx: commands.Context):
        """
        Tag management with TagScript.

        These commands use TagScriptEngine.
        Read the [TagScript documentation](https://cool-cogs.readthedocs.io/en/latest/) to learn how to use TagScript blocks.
        """

    @commands.mod_or_permissions(manage_guild=True)
    @tag.command("add", aliases=["create", "+"])
    async def tag_add(
        self,
        ctx: commands.Context,
        tag_name: TagName(allow_named_tags=True),
        *,
        tagscript: TagScriptConverter,
    ):
        """
        Add a tag with TagScript.

        [Tag usage guide](https://cool-cogs.readthedocs.io/en/latest/)

        Wrap the TagScript in a code block or inline code so Discord leaves `:c:` and other `:emoji:` text alone; the wrapper isn't saved.

        **Example:**
        `[p]tag add lawsofmotion {embed(title):Newton's Laws of motion}
        {embed(description): According to all known laws of aviation, there is no way a bee should be able to fly.}`
        """
        await self.create_tag(ctx, tag_name, tagscript)

    @commands.mod_or_permissions(manage_guild=True)
    @tag.command("pastebin", aliases=["++"])
    async def tag_pastebin(
        self,
        ctx: commands.Context,
        tag_name: TagName(allow_named_tags=True),
        *,
        link: PastebinConverter,
    ):
        """
        Add a tag with a Pastebin link.

        **Example:**
        `[p]tag pastebin starwarsopeningcrawl https://pastebin.com/CKjn6uYv`
        """
        await self.create_tag(ctx, tag_name, link)

    @commands.mod_or_permissions(manage_guild=True)
    @tag.command("alias")
    async def tag_alias(self, ctx: commands.Context, tag: GuildTagConverter, alias: TagName):
        """
                Add an alias for a tag.

                Adding an alias to the tag will make the tag invokable using the alias or the tag name.
                In the example below, running `[p]donation` will invoke the `donate` tag.
        ​
                **Example:**
                `[p]tag alias donate donation`
        """
        await ctx.send(await tag.add_alias(alias, actor=ctx.author))

    @commands.mod_or_permissions(manage_guild=True)
    @tag.command("unalias")
    async def tag_unalias(
        self, ctx: commands.Context, tag: GuildTagConverter, alias: TagName(allow_named_tags=True)
    ):
        """
        Remove an alias for a tag.

        ​The tag will still be able to be used under its original name.
        You can delete the original tag with the `[p]tag remove` command.

        **Example:**
        `tag unalias donate donation`
        """
        await ctx.send(await tag.remove_alias(alias, actor=ctx.author))

    @commands.mod_or_permissions(manage_guild=True)
    @tag.command("rename")
    async def tag_rename(
        self,
        ctx: commands.Context,
        tag: GuildTagConverter,
        new_name: TagName(check_global=False),
    ):
        """
        Rename a tag.

        The tag keeps its uses, aliases, author and creation date - only the name
        it is invoked by changes. Use `[p]tag alias` instead if you want the tag
        to answer to both names.

        The new name is rejected if it is already a command, or an existing tag
        or alias.

        **Example:**
        `[p]tag rename donate donation`
        """
        await self.rename_tag(ctx, tag, new_name)

    @commands.mod_or_permissions(manage_guild=True)
    @tag.command("edit", aliases=["e"])
    async def tag_edit(
        self, ctx: commands.Context, tag: GuildTagConverter, *, tagscript: TagScriptConverter
    ):
        """
        Edit a tag's TagScript.

        The passed tagscript will replace the tag's current tagscript.
        View the [TagScript docs](https://cool-cogs.readthedocs.io/en/latest/) to find information on how to write valid tagscript.
        Wrap the TagScript in a code block or inline code so Discord leaves `:c:` and other `:emoji:` text alone; the wrapper isn't saved.

        **Example:**
        `[p]tag edit rickroll Never gonna give you up!`
        """
        await ctx.send(await tag.edit_tagscript(tagscript, actor=ctx.author))

    @commands.mod_or_permissions(manage_guild=True)
    @tag.command("append")
    async def tag_append(
        self, ctx: commands.Context, tag: GuildTagConverter, *, tagscript: TagScriptConverter
    ):
        """
        Add text to a tag's TagScript.

        **Example:**
        `[p]tag append rickroll Never gonna let you down!`
        """
        await ctx.send(await tag.append_tagscript(tagscript, actor=ctx.author))

    @commands.mod_or_permissions(manage_guild=True)
    @tag.command("remove", aliases=["delete", "-"])
    async def tag_remove(self, ctx: commands.Context, tag: GuildTagConverter):
        """
        Permanently delete a tag.

        If you want to remove a tag's alias, use `[p]tag unalias`.

        **Example:**
        `[p]tag remove RickRoll`
        """
        await self.delete_tag(ctx, tag)

    @tag.command("info")
    async def tag_info(self, ctx: commands.Context, tag: TagConverter):
        """
        Show information about a tag.

        You can view meta information for a tag on this server or a global tag.
        If a tag on this server has the same name as a global tag, it will show the server tag.

        **Example:**
        `[p]tag info notsupport`
        """
        assert isinstance(tag, Tag)
        await tag.send_info(ctx)

    @tag.command("raw")
    async def tag_raw(self, ctx: commands.Context, tag: GuildTagConverter):
        """
        Get a tag's raw content.

        The sent TagScript will be escaped from Discord style formatting characters.

        **Example:**
        `[p]tag raw noping`
        """
        await tag.send_raw_tagscript(ctx)

    @tag.command("search")
    async def tag_search(self, ctx: commands.Context, *, keyword: str):
        """
        Search for tags by name.

        **Example:**
        `[p]tag search notsupport`
        """
        await self.ensure_loaded(ctx.guild)
        tags = self.search_tag(keyword, guild=ctx.guild)
        if not tags:
            return await ctx.send(f"There are no close matches for '{keyword}'.")
        data = self.generate_tag_list(tags)
        await self.show_tag_list(ctx, data, "Search Results", getattr(ctx.guild.icon, "url", None))

    @tag.command("list")
    async def tag_list(self, ctx: commands.Context):
        """
        View all stored tags on this server.

        To view info on a specific tag, use `[p]tag info`.

        **Example:**
        `[p]tag list`
        """
        await self.ensure_loaded(ctx.guild)
        tags = self.get_unique_tags(ctx.guild)
        if not tags:
            return await ctx.send("There are no stored tags on this server.")
        data = self.generate_tag_list(tags)
        await self.show_tag_list(ctx, data, "Stored Tags", getattr(ctx.guild.icon, "url", None))

    async def show_tag_usage(
        self, ctx: commands.Context, guild: Optional[discord.Guild] = None
    ) -> None:
        await self.ensure_loaded(guild)
        tags = self.get_unique_tags(guild)
        if not tags:
            message = "This server has no tags" if guild else "There are no global tags."
            await ctx.send(message)
            return
        counter = Counter({tag.name: tag.uses for tag in tags})
        e = discord.Embed(title="Tag Stats", color=await ctx.embed_color())
        embeds = []
        for usage_data in chunks(counter.most_common(), 10):
            usage_chart = box(tabulate(usage_data, headers=("Tag", "Uses")), "prolog")
            embed = e.copy()
            embed.description = usage_chart
            embeds.append(embed)
        await menu(ctx, embeds)

    @tag.command("usage", aliases=["stats"])
    async def tag_usage(self, ctx: commands.Context):
        """
        See tag usage stats.

        **Example:**
        `[p]tag usage`
        """
        await self.show_tag_usage(ctx, ctx.guild)

    @tag.command("docs")
    async def tag_docs(self, ctx: commands.Context, keyword: str = None, exp: bool = False):
        """
        Search the TagScript documentation for a block.

        https://cool-cogs.readthedocs.io/en/latest/

        **Example:**
        `[p]tag docs embed`
        """
        embed: Dict[str, Union[str, discord.Color]] = {
            "title": "Tags Documentation",
            "url": DOCS_URL,
            "color": await ctx.embed_color(),
        }

        # If no keyword is provided, send the base documentation page.
        if not keyword:
            await ctx.send(
                embed=discord.Embed(
                    **embed,
                    description=f"- Here's the [`Tags Documentation`]({DOCS_URL}), browse as you prefer.",
                )
            )
            return

        if exp:
            await ctx.send(
                embed=discord.Embed(
                    **embed,
                    description="Searched for [`{0}`](https://advancedtagscript.readthedocs.io/en/latest/search.html?q={0})!".format(
                        keyword
                    ),
                ).set_footer(
                    text="This method is experimental and may not show the right documentation."
                )
            )
            return

        try:
            block: str = BLOCKS[keyword.lower()]
        except KeyError:
            # Paginate across menu pages to prevent exceeding Discord's embed description limit.
            header: str = "Could not find a block with that name `{}`".format(keyword.lower())
            items = sorted(BLOCKS.items())
            embeds = []
            for page in chunks(items, 15):
                page_embed = discord.Embed(**embed)
                page_embed.description = "{header}\n\n**Available Blocks**\n{blocks}".format(
                    header=header,
                    blocks="\n".join(
                        "- [{name}]({url})".format(name=name, url=url) for name, url in page
                    ),
                )
                embeds.append(page_embed)
            await menu(ctx, embeds)
            return

        await ctx.send(
            embed=discord.Embed(
                **embed,
                description="Searched for -\n- [`{} block`]({})".format(keyword.lower(), block),
            )
        )

    @commands.is_owner()
    @tag.command("run", aliases=["execute"])
    async def tag_run(self, ctx: commands.Context, *, tagscript: str):
        """
        Execute TagScript without storing.

        The variables and actions fields display debugging information.

        **Example:**
        `[p]tag run {#:yes,no}`
        """
        start = time.monotonic()
        seed = self.get_seed_from_context(ctx)
        # Enforce charlimit to ensure script testing matches stored tag limits (`Tag.run`, `validate_tagscript`).
        try:
            output = self.engine.process(
                tagscript,
                seed_variables=seed,
                charlimit=MAX_TAGSCRIPT_WORKLOAD,
                dot_parameter=self.dot_parameter,
            )
            if self.async_enabled:
                output = await output
        except tse.WorkloadExceededError:
            await ctx.send(str(TagWorkloadExceeded(MAX_TAGSCRIPT_WORKLOAD)))
            return
        end = time.monotonic()
        actions = output.actions

        content = output.body[:2000] if output.body else None
        await self.send_tag_response(ctx, actions, content, tagscript=tagscript)

        e = discord.Embed(
            color=await ctx.embed_color(),
            title="AdvancedTagScript",
            description=f"Executed in **{round((end - start) * 1000, 3)}** ms",
        )
        for page in pagify(tagscript, page_length=1024):
            e.add_field(name="Input", value=page, inline=False)
        if actions:
            for page in pagify(str(actions), page_length=1024):
                e.add_field(name="Actions", value=page, inline=False)
        if output.variables:
            variables = "\n".join(
                f"`{name}`: {type(adapter).__name__}" for name, adapter in output.variables.items()
            )
            for page in pagify(variables, page_length=1024):
                e.add_field(name="Variables", value=page, inline=False)

        await ctx.send(embed=e)

    @commands.is_owner()
    @tag.command("process")
    async def tag_process(self, ctx: commands.Context, *, tagscript: str):
        """
        Process a temporary Tag without storing.

        This differs from `[p]tag run` as it creates a fake tag and properly handles actions for all blocks.
        The `{args}` block is not supported.

        **Example:**
        `[p]tag run {require(Admin):You must be admin to use this tag.} Congrats on being an admin!`
        """
        tag = Tag(
            self,
            "processed_tag",
            tagscript,
            author_id=ctx.author.id,
            real=False,
        )
        await self.process_tag(ctx, tag)
        await ctx.tick()

    @commands.admin_or_permissions(manage_guild=True)
    @tag.command("backup")
    async def tag_backup(self, ctx: commands.Context):
        """
        Backup all the tag data for your server.
        """
        assert isinstance(ctx.guild, discord.Guild)
        async with ctx.typing():
            guild_data: Dict[str, Any] = {
                "tags": await self.store.scope_tags(ctx.guild.id),
                "max_tags_limit": await self.config.guild(ctx.guild).max_tags_limit(),
            }
            file: discord.File = text_to_file(
                orjson.dumps(guild_data, option=orjson.OPT_INDENT_2).decode("UTF-8"),
                filename="tag-backup-{}.json".format(ctx.guild.id),
            )
        await ctx.tick()
        await ctx.send(files=[file])

    @commands.admin_or_permissions(manage_guild=True)
    @tag.command("restore")
    async def tag_restore(self, ctx: commands.Context, message: MessageConverter):
        """
        Restore all tag data for your server.

        This command will restore all data from the backup file.
        This command will also delete all the previously made tags if
        not present in the backup file.

        You can pass a message ID, a ChannelID-MessageID pair, or a message link
        to the `message` argument.
        Alternatively, if you want to reply to a message, pass anything to the
        message argument while replying to a message.
        """
        msg: discord.Message = message
        assert isinstance(ctx.guild, discord.Guild)
        await ctx.typing()
        if not msg.attachments or msg.attachments[0].filename != "tag-backup-{}.json".format(
            ctx.guild.id
        ):
            raise commands.UserFeedbackCheckFailure(
                "You must pass a message that has a backup file attachment sent by me.",
            )
        try:
            data = orjson.loads(await msg.attachments[0].read())
        except orjson.JSONDecodeError:
            raise commands.UserFeedbackCheckFailure(
                "That backup file is not valid JSON, so nothing was restored.",
            )
        data = self._validate_backup(data, allowed_keys=("tags", "max_tags_limit"))
        before = await self.store.scope_tags(ctx.guild.id)
        await self.store.replace_scope(ctx.guild.id, data.get("tags", {}))
        if "max_tags_limit" in data:
            await self.config.guild(ctx.guild).max_tags_limit.set(data["max_tags_limit"])
        else:
            await self.config.guild(ctx.guild).max_tags_limit.clear()
        await self.load_scope(ctx.guild.id)
        dispatch_tag_change(
            self.bot, "restore", ctx.guild.id, ctx.author, before, data.get("tags", {})
        )
        await ctx.tick()
        await ctx.send("Backup restored!")

    @commands.is_owner()
    @tag.group("global")
    @copy_doc(tag)
    async def tag_global(self, ctx: commands.Context):
        pass

    @tag_global.command("add", aliases=["create", "+"])
    @copy_doc(tag_add)
    async def tag_global_add(
        self,
        ctx: commands.Context,
        tag_name: TagName(allow_named_tags=True, global_priority=True),
        *,
        tagscript: TagScriptConverter,
    ):
        await self.create_tag(ctx, tag_name, tagscript, global_tag=True)

    @tag_global.command("pastebin", aliases=["++"])
    @copy_doc(tag_pastebin)
    async def tag_global_pastebin(
        self,
        ctx: commands.Context,
        tag_name: TagName(allow_named_tags=True, global_priority=True),
        *,
        link: PastebinConverter,
    ):
        await self.create_tag(ctx, tag_name, link, global_tag=True)

    @tag_global.command("alias")
    @copy_doc(tag_alias)
    async def tag_global_alias(
        self, ctx: commands.Context, tag: GlobalTagConverter, alias: TagName
    ):
        await ctx.send(await tag.add_alias(alias, actor=ctx.author))

    @tag_global.command("unalias")
    @copy_doc(tag_unalias)
    async def tag_global_unalias(
        self, ctx: commands.Context, tag: GlobalTagConverter, alias: TagName(allow_named_tags=True)
    ):
        await ctx.send(await tag.remove_alias(alias, actor=ctx.author))

    @tag_global.command("rename")
    @copy_doc(tag_rename)
    async def tag_global_rename(
        self,
        ctx: commands.Context,
        tag: GlobalTagConverter,
        new_name: TagName(global_priority=True),
    ):
        await self.rename_tag(ctx, tag, new_name)

    @tag_global.command("edit", aliases=["e"])
    @copy_doc(tag_edit)
    async def tag_global_edit(
        self,
        ctx: commands.Context,
        tag: GlobalTagConverter,
        *,
        tagscript: TagScriptConverter,
    ):
        await ctx.send(await tag.edit_tagscript(tagscript, actor=ctx.author))

    @tag_global.command("append")
    @copy_doc(tag_append)
    async def tag_global_append(
        self, ctx: commands.Context, tag: GlobalTagConverter, *, tagscript: TagScriptConverter
    ):
        await ctx.send(await tag.append_tagscript(tagscript, actor=ctx.author))

    @tag_global.command("remove", aliases=["delete", "-"])
    @copy_doc(tag_remove)
    async def tag_global_remove(self, ctx: commands.Context, tag: GlobalTagConverter):
        await self.delete_tag(ctx, tag)

    @tag_global.command("raw")
    @copy_doc(tag_raw)
    async def tag_global_raw(self, ctx: commands.Context, tag: GlobalTagConverter):
        await tag.send_raw_tagscript(ctx)

    @tag_global.command("search")
    @copy_doc(tag_search)
    async def tag_global_search(self, ctx: commands.Context, *, keyword: str):
        tags = self.search_tag(keyword)
        if not tags:
            return await ctx.send(f"There are no close matches for '{keyword}'.")
        data = self.generate_tag_list(tags)
        await self.show_tag_list(ctx, data, "Search Results", ctx.me.display_avatar.url)

    @tag_global.command("list")
    @copy_doc(tag_list)
    async def tag_global_list(self, ctx: commands.Context):
        tags = self.get_unique_tags()
        if not tags:
            return await ctx.send("There are no global tags.")
        data = self.generate_tag_list(tags)
        await self.show_tag_list(ctx, data, "Global Tags", ctx.me.display_avatar.url)

    @tag_global.command("usage", aliases=["stats"])
    @copy_doc(tag_usage)
    async def tag_global_usage(self, ctx: commands.Context):
        await self.show_tag_usage(ctx)

    @tag_global.command("backup")
    async def tag_global_backup(self, ctx: commands.Context):
        """
        Backup all the global tag data.
        """
        global_data: Dict[str, Any] = {**await self.config.all(), "tags": await self.store.scope_tags(GLOBAL)}
        file: discord.File = text_to_file(
            orjson.dumps(global_data, option=orjson.OPT_INDENT_2).decode("UTF-8"),
            filename="global-tag-backup.json",
        )
        await ctx.tick()
        await ctx.send(files=[file])

    @tag_global.command("restore")
    async def tag_global_restore(self, ctx: commands.Context, message: MessageConverter):
        """
        Restore all global tag data.

        This command will restore all data from the backup file.
        This command will also delete all the previously made global tags if
        not present in the backup file.

        You can pass a message ID, a ChannelID-MessageID pair, or a message link
        to the `message` argument.
        Alternatively, if you want to reply to a message, pass anything to the
        message argument while replying to a message.
        """
        msg: discord.Message = message
        if not msg.attachments or msg.attachments[0].filename != "global-tag-backup.json":
            raise commands.UserFeedbackCheckFailure(
                "You must pass a message that has a backup file attachment sent by me.",
            )
        try:
            data = orjson.loads(await msg.attachments[0].read())
        except orjson.JSONDecodeError:
            raise commands.UserFeedbackCheckFailure(
                "That backup file is not valid JSON, so nothing was restored.",
            )
        data = self._validate_backup(
            data,
            allowed_keys=(
                "tags",
                "blocks",
                "async_enabled",
                "dot_parameter",
                "send_response_first",
                "command_limit",
                "max_tags_limit",
            ),
        )
        before = await self.store.scope_tags(GLOBAL)
        await self.store.replace_scope(GLOBAL, data.get("tags", {}))
        await self.config.set({key: value for key, value in data.items() if key != "tags"})
        await self.initialize_interpreter()
        await self.load_scope(GLOBAL)
        dispatch_tag_change(self.bot, "restore", None, ctx.author, before, data.get("tags", {}))
        await ctx.tick()
        await ctx.send("Backup restored!")
