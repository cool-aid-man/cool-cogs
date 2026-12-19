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

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Dict, Final, List, Optional, Tuple

import discord
import TagScriptEngine as tse
from redbot.core import Config, commands
from redbot.core.bot import Red
from redbot.core.utils import can_user_react_in
from redbot.core.utils.chat_formatting import box, humanize_list, humanize_number, inline, pagify

from .errors import TagAliasError
from .utils import MAX_TAGSCRIPT_WORKLOAD

if TYPE_CHECKING:
    from .core import Tags

hn = humanize_number
ALIAS_LIMIT: Final[int] = 10


@dataclass(frozen=True)
class TagChange:
    """
    One change to tags, sent as ``bot.dispatch("tag_change", change)``.

    ``action`` is one of add, edit, append, rename, alias, unalias, remove,
    restore or import. ``before`` and ``after`` map each affected name to its
    stored data (``Tag.to_dict()``): a name only in ``before`` was removed, a
    name only in ``after`` was added. ``guild_id`` is None for global tags, and
    ``actor`` is None when the caller didn't say who made the change.
    """

    action: str
    guild_id: Optional[int]
    actor: Optional[discord.abc.User]
    before: Dict[str, Dict[str, Any]]
    after: Dict[str, Dict[str, Any]]


def dispatch_tag_change(
    bot: Red,
    action: str,
    guild_id: Optional[int],
    actor: Optional[discord.abc.User],
    before: Dict[str, Dict[str, Any]],
    after: Dict[str, Dict[str, Any]],
) -> None:
    """Send `tag_change` with only the names that differ, and nothing if none do."""
    changed_before = {name: data for name, data in before.items() if after.get(name) != data}
    changed_after = {name: data for name, data in after.items() if before.get(name) != data}
    if changed_before or changed_after:
        bot.dispatch(
            "tag_change", TagChange(action, guild_id, actor, changed_before, changed_after)
        )


class Tag:
    __slots__: Tuple[str, ...] = (
        "cog",
        "config",
        "bot",
        "name",
        "_aliases",
        "tagscript",
        "guild_id",
        "author_id",
        "uses",
        "created_at",
        "_real_tag",
    )

    def __init__(
        self,
        cog: commands.Cog,
        name: str,
        tagscript: str,
        *,
        guild_id: Optional[int] = None,
        author_id: Optional[int] = None,
        uses: Optional[int] = 0,
        real: Optional[bool] = True,
        aliases: Optional[List[str]] = None,
        created_at: Optional[datetime] = None,
    ):
        self.cog = cog
        self.config: Config = cog.config
        self.bot: Red = cog.bot
        self.name: str = name
        self._aliases = aliases or []
        self.tagscript: str = tagscript

        self.guild_id: Optional[int] = guild_id
        self.author_id: int = author_id
        self.uses: int = uses
        if created_at is None:
            created_at = datetime.now(timezone.utc)
        elif created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        elif created_at.tzinfo != timezone.utc:
            raise ValueError(f"created_at must be {timezone.utc}")
        self.created_at: datetime = created_at

        self._real_tag: bool = real

    def __str__(self) -> str:
        return self.name

    def __len__(self) -> int:
        return len(self.tagscript)

    def __hash__(self) -> int:
        return hash(self.name)

    def __repr__(self) -> str:
        return f"<Tag name={self.name!r} guild_id={self.guild_id} length={len(self)} aliases={self.aliases!r}>"

    @property
    def cache_path(self) -> Dict:
        return (
            self.cog.guild_tag_cache[self.guild_id] if self.guild_id else self.cog.global_tag_cache
        )

    @property
    def scope(self) -> int:
        return self.guild_id or 0

    @property
    def guild(self) -> Optional[discord.Guild]:
        return self.bot.get_guild(self.guild_id)

    @property
    def author(self) -> Optional[discord.User]:
        return self.bot.get_user(self.author_id)

    @property
    def name_prefix(self) -> str:
        return "Tag" if self.guild_id else "Global tag"

    @property
    def aliases(self) -> List[str]:
        return self._aliases.copy()

    @property
    def cooldown_key(self) -> str:
        return f"{self.guild_id}:{self.name}"

    async def run(self, seed_variables: dict, **kwargs) -> tse.Response:
        self.uses += 1
        seed_variables["uses"] = tse.IntAdapter(self.uses)
        cog: "Tags" = self.cog
        output = cog.engine.process(
            self.tagscript,
            seed_variables,
            charlimit=MAX_TAGSCRIPT_WORKLOAD,
            dot_parameter=cog.dot_parameter,
            cooldown_key=self.cooldown_key,
            **kwargs,
        )
        return await output if cog.async_enabled else output

    async def save(self) -> None:
        if self._real_tag:
            await self.cog.store.put(self.scope, self.name, self.to_dict())

    def _changed(
        self, action: str, actor: Optional[discord.abc.User], before: Dict[str, Dict[str, Any]]
    ) -> None:
        if self._real_tag:
            after = {self.name: self.to_dict()} if action != "remove" else {}
            dispatch_tag_change(self.cog.bot, action, self.guild_id, actor, before, after)

    async def initialize(self, *, actor: Optional[discord.abc.User] = None) -> str:
        await self.cog.ensure_loaded(self.guild_id)
        self.add_to_cache()
        await self.save()
        self._changed("add", actor, {})
        return f"{self.name_prefix} `{self}` added."

    def add_to_cache(self) -> None:
        path = self.cache_path
        path[self.name] = self
        for alias in self.aliases:
            path[alias] = self
        if self.guild_id:
            self.cog._tag_scopes.add(self.guild_id)
            self.cog._touch(self.guild_id)

    def remove_from_cache(self) -> None:
        path = self.cache_path
        # `pop()` instead of `del` so missing cache keys don't raise KeyError and abort cleanup.
        path.pop(self.name, None)
        for alias in self.aliases:
            try:
                del path[alias]
            except KeyError:
                pass
        try:
            del tse.CooldownBlock.COOLDOWNS[self.cooldown_key]
        except KeyError:
            pass

    @classmethod
    def from_dict(
        cls,
        cog: commands.Cog,
        name: str,
        data: dict,
        *,
        guild_id: Optional[int] = None,
        real_tag: bool = True,
    ) -> "Tag":
        kwargs = {
            "guild_id": guild_id,
            "author_id": data.get("author_id") or data.get("author"),
            "real": real_tag,
        }
        for key in ("aliases", "uses"):
            if key in data:
                kwargs[key] = data[key]
        if timestamp := data.get("created_at"):
            kwargs["created_at"] = datetime.fromtimestamp(timestamp, timezone.utc)
        return cls(cog, name, data["tag"], **kwargs)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "author_id": self.author_id,
            "uses": self.uses,
            "tag": self.tagscript,
            "aliases": self.aliases,
            "created_at": self.created_at.timestamp(),
        }

    async def delete(self, *, actor: Optional[discord.abc.User] = None) -> str:
        await self.cog.store.delete(self.scope, self.name)
        self.remove_from_cache()
        if self.guild_id and not self.cache_path:
            self.cog._tag_scopes.discard(self.guild_id)
        self._changed("remove", actor, {self.name: self.to_dict()})
        return f"{self.name_prefix} `{self}` deleted."

    async def add_alias(self, alias: str, *, actor: Optional[discord.abc.User] = None) -> str:
        if len(self.aliases) >= ALIAS_LIMIT:
            raise TagAliasError(
                f"This {self.name_prefix.lower()} already has the maximum of {ALIAS_LIMIT} aliases."
            )
        elif alias in self.aliases:
            raise TagAliasError(f"`{alias}` is already an alias for `{self}`.")
        elif aliased_tag := self.cache_path.get(alias):
            raise TagAliasError(f"`{alias}` is already an alias for `{aliased_tag}`.")

        before = {self.name: self.to_dict()}
        self._aliases.append(alias)
        self.cache_path[alias] = self
        await self.save()
        self._changed("alias", actor, before)
        return f"`{alias}` has been added as an alias to {self.name_prefix.lower()} `{self}`."

    async def remove_alias(self, alias: str, *, actor: Optional[discord.abc.User] = None) -> str:
        if alias not in self.aliases:
            raise TagAliasError(f"`{alias}` is not a valid alias for `{self}`.")

        before = {self.name: self.to_dict()}
        self._aliases.remove(alias)
        del self.cache_path[alias]
        await self.save()
        self._changed("unalias", actor, before)
        return f"Alias `{alias}` removed from {self.name_prefix.lower()} `{self}`."

    async def rename(self, new_name: str, *, actor: Optional[discord.abc.User] = None) -> str:
        old_name, old_cooldown_key = self.name, self.cooldown_key
        before = {old_name: self.to_dict()}
        self.name = new_name
        # Re-key store and cache in-place to preserve tag attributes and alias pointers without recreating the object.
        if self._real_tag:
            await self.cog.store.rename(self.scope, old_name, new_name, self.to_dict())
        path = self.cache_path
        path.pop(old_name, None)
        path[new_name] = self
        cooldown = tse.CooldownBlock.COOLDOWNS.pop(old_cooldown_key, None)
        if cooldown is not None:
            tse.CooldownBlock.COOLDOWNS[self.cooldown_key] = cooldown
        self._changed("rename", actor, before)
        return f"{self.name_prefix} `{old_name}` renamed to `{new_name}`."

    async def edit_tagscript(
        self, tagscript: str, *, actor: Optional[discord.abc.User] = None
    ) -> str:
        old_tagscript = len(self.tagscript)
        before = {self.name: self.to_dict()}
        self.tagscript = tagscript
        await self.save()
        self._changed("edit", actor, before)
        return f"Edited `{self}`'s tagscript from **{hn(old_tagscript)}** to **{hn(len(self.tagscript))}** characters."

    async def append_tagscript(
        self, tagscript: str, *, actor: Optional[discord.abc.User] = None
    ) -> str:
        old_tagscript = len(self.tagscript)
        before = {self.name: self.to_dict()}
        self.tagscript += f"\n{tagscript}"
        await self.save()
        self._changed("append", actor, before)
        return f"Edited `{self}`'s tagscript from **{hn(old_tagscript)}** to **{hn(len(self.tagscript))}** characters."

    async def get_info(self, ctx: commands.Context) -> discord.Embed:
        desc = [
            f"Author: {self.author.mention if self.author else self.author_id}",
            f"Uses: **{self.uses}**",
            f"Length: **{hn(len(self))}**",
        ]
        if self.aliases:
            desc.append(humanize_list([inline(alias) for alias in self.aliases]))
        e = discord.Embed(
            color=await ctx.embed_color(),
            title=f"{self.name_prefix} `{self}` Info",
            description="\n".join(desc),
            timestamp=self.created_at,
        ).set_footer(text="Created at")
        if self.guild_id:
            # `icon` is None for a guild without one - don't chain to `.url`.
            e.set_author(name=ctx.guild, icon_url=getattr(ctx.guild.icon, "url", None))
        else:
            e.set_author(name=ctx.me, icon_url=ctx.me.display_avatar.url)
        return e

    async def send_info(self, ctx: commands.Context) -> discord.Message:
        return await ctx.send(embed=await self.get_info(ctx))

    async def send_raw_tagscript(self, ctx: commands.Context):
        for page in pagify(self.tagscript):
            await ctx.send(box(page), allowed_mentions=discord.AllowedMentions.none())


class SilentContext(commands.Context):
    """Modified Context class to prevent command output to users."""

    async def send(self, *args: Any, **kwargs: Any) -> None:
        pass

    async def reply(self, *args: Any, **kwargs: Any) -> None:
        pass


class MovedContext(commands.Context):
    """Context for a ``{c(#channel):...}`` command: it runs and posts in that
    channel, while its message stays the one the tag was used with."""

    async def send(self, *args: Any, **kwargs: Any) -> Optional[discord.Message]:
        reference = kwargs.get("reference")
        if reference is not None:
            channel_id = getattr(reference, "channel_id", None) or getattr(
                getattr(reference, "channel", None), "id", None
            )
            # Discord can't reply across channels, so a reply to the tag's message posts plainly.
            if channel_id != self.channel.id:
                kwargs.pop("reference")
                kwargs.pop("mention_author", None)
        return await super().send(*args, **kwargs)

    async def react_quietly(self, reaction: Any, *, message: Optional[str] = None) -> bool:
        # Red checks ctx.channel, but the reaction goes on the message, which stayed where the tag was used.
        try:
            if not can_user_react_in(self.me, self.message.channel):
                raise RuntimeError
            await self.message.add_reaction(reaction)
        except (RuntimeError, discord.HTTPException):
            if message is not None:
                await self.send(message)
            return False
        return True


class SilentMovedContext(SilentContext, MovedContext):
    """A ``{silent}`` tag's ``{c(#channel):...}`` command."""


class ReplyContext(commands.Context):
    """Modified Context class to patch send to reference to users."""

    async def send(self, *args: Any, **kwargs: Any) -> discord.Message:
        return await super().send(
            *args,
            reference=self.message.to_reference(fail_if_not_exists=False),
            **kwargs,
        )

    async def reply(self, *args: Any, **kwargs: Any) -> discord.Message:
        return await super().send(
            *args,
            reference=self.message.to_reference(fail_if_not_exists=False),
            **kwargs,
        )
