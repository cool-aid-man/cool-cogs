import datetime
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urlencode

import discord
from redbot.core import commands
from redbot.core.utils.chat_formatting import humanize_list, inline

from ..abc import MixinMeta
from ..converters import TagScriptConverter
from ..errors import TagError
from ..objects import Tag
from .utils import (
    WEB_CONTENT,
    Page,
    SaveResult,
    dashboard_page,
    first_duplicate,
    get_tags_cog,
    paginate,
    search_tags,
)


class DashboardMixin(MixinMeta):
    @commands.Cog.listener()
    async def on_dashboard_cog_add(self, dashboard_cog: commands.Cog):
        dashboard_cog.rpc.third_parties_handler.add_third_party(self)

    def tag_name_conflict(self, guild: Optional[discord.Guild], tag_name: str) -> Optional[str]:
        """
        Repeat the `TagName` converter's checks for a name the dashboard is about
        to claim - the dashboard builds its own form and never runs converters.
        Scope matches the commands: guild pages ignore global tags, the global
        page ignores guild tags.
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

    async def save_dashboard_tags(
        self,
        user: discord.User,
        guild: Optional[discord.Guild],
        tags_form: Any,
        existing_tags: Dict[str, Tag],
    ) -> SaveResult:
        """
        Resolve and check the whole submission, then apply it.

        Two passes on purpose: a check that runs mid-write isn't a check. The old
        single loop wrote tags to config one at a time and returned on the first
        failure, leaving the save half-applied and skipping the deletions entirely.
        """
        rows: List[Tuple[Optional[str], str, str]] = [
            (row.original_name.data or None, row.tag_name.data, row.tagscript.data)
            for row in tags_form.tags
        ]
        renames: List[Tuple[Tag, str]] = []
        edits: List[Tuple[Tag, str]] = []
        creations: List[Tuple[str, str]] = []
        handled: Set[str] = set()
        for original_name, tag_name, tagscript in rows:
            tag = existing_tags.get(original_name) if original_name else None
            if tag is None:
                creations.append((tag_name, tagscript))
                continue
            handled.add(original_name)
            if tag_name != original_name:
                if conflict := self.tag_name_conflict(guild, tag_name):
                    return SaveResult(
                        warning=(
                            f"{conflict} `{original_name}` was not renamed, and nothing was saved."
                        )
                    )
                renames.append((tag, tag_name))
            if tagscript != tag.tagscript:
                edits.append((tag, tagscript))
        # Only delete rows rendered on this page to avoid removing items from other pages or new creations.
        rendered: List[str] = (tags_form.rendered_names.data or "").split()
        deletions: List[Tag] = [
            existing_tags[name]
            for name in rendered
            if name in existing_tags and name not in handled
        ]

        # Check conflicts after the loop to report duplicate tag names instead of silently dropping them.
        for values, message in (
            ([name for _, name, _ in rows], "Two rows are named `{}`, so nothing was saved."),
            (
                [old for old, _, _ in rows if old],
                "`{}` was submitted in two rows, so nothing was saved.",
            ),
        ):
            if duplicate := first_duplicate(values):
                return SaveResult(warning=message.format(duplicate))

        # The global page is owner-only; the guild page also admits mods, who don't
        # necessarily have Manage Server.
        member = guild.get_member(user.id) if guild is not None else None
        manage_guild = (
            guild is None
            or user.id in self.bot.owner_ids
            or (member is not None and member.guild_permissions.manage_guild)
        )
        try:
            if (adding := len(creations) - len(deletions)) > 0:
                await self.validate_tag_count(guild, adding=adding)
            for tagscript in [script for _, script in creations] + [script for _, script in edits]:
                actions = await self.check_tagscript(tagscript)
                self.check_tagscript_permissions(actions, manage_guild=manage_guild)
        except TagError as error:
            return SaveResult(warning=f"{error} Nothing was saved.")

        # Nothing above this line writes anything.
        for tag, new_name in renames:
            await tag.rename(new_name)
        for tag, tagscript in edits:
            await tag.edit_tagscript(tagscript)
        # Deletions before creations, so a name freed by either a rename or a
        # deletion is available to a new row in the same save.
        for tag in deletions:
            await tag.delete()
        for tag_name, tagscript in creations:
            tag = get_tags_cog(
                self.bot,
                tag_name,
                tagscript,
                guild_id=guild.id if guild is not None else None,
                author_id=user.id,
                created_at=datetime.datetime.now(tz=datetime.timezone.utc),
            )
            await tag.initialize()
        return SaveResult(summary=self.describe_save(renames, edits, creations, deletions))

    @staticmethod
    def describe_save(
        renames: List[Tuple[Tag, str]],
        edits: List[Tuple[Tag, str]],
        creations: List[Tuple[str, str]],
        deletions: List[Tag],
    ) -> str:
        """Say what the save did - deleting a row is destructive and used to be silent."""
        done: List[str] = []
        for count, verb in (
            (len(renames), "renamed"),
            (len(edits), "edited"),
            (len(creations), "created"),
        ):
            if count:
                done.append(f"{verb} {count}")
        if deletions:
            names = humanize_list([inline(tag.name) for tag in deletions])
            done.append(f"**deleted {len(deletions)}** ({names})")
        if not done:
            return "No changes to save."
        return f"Saved: {humanize_list(done)}."

    @staticmethod
    def page_url(page: int, per_page: int, query: str) -> str:
        """Query-only, so links keep whatever path we're on and carry the search along."""
        params: Dict[str, Any] = {"page": page, "per_page": per_page}
        if query:
            params["q"] = query
        return "?" + urlencode(params)

    def render_pagination(self, current: Page, query: str) -> List[str]:
        """
        The counter always renders - it is the only place the tag total is shown, and
        a one-page server getting nothing at all read as broken. Past one page the
        page number itself becomes the jump control, so 1 -> 100 is one action.
        """
        tags = "{} tag{}".format(current.total, "" if current.total == 1 else "s")
        if current.pages <= 1:
            return [
                "<div class='d-flex justify-content-center align-items-center mt-3'>",
                f"    <small class='text-muted'>Page 1 of 1 &middot; {tags}</small>",
                "</div>",
            ]
        # Use a number input (select2 corrupts <select> values) and `&amp;` for valid HTML attribute encoding.
        suffix = "&amp;" + urlencode({"q": query}) if query else ""
        jump = (
            "        <input type='number' min='1' max='{pages}' value='{page}'"
            " onchange='window.location.search ="
            ' "?page=" + this.value + "&amp;per_page={per_page}{suffix}";\''
            " class='form-control form-control-sm text-center' style='width: 5rem;'"
            " aria-label='Jump to page' />"
        ).format(pages=current.pages, page=current.page, per_page=current.per_page, suffix=suffix)
        step = "    <a href='{}' class='text-primary'>{}</a>"
        return [
            "<div class='d-flex justify-content-between align-items-center mt-3'>",
            (
                step.format(
                    self.page_url(current.page - 1, current.per_page, query), "&laquo; Previous"
                )
                if current.has_prev
                else "    <span class='text-muted'>&laquo; Previous</span>"
            ),
            "    <small class='text-muted d-flex align-items-center'>",
            "        <span class='me-2 mr-2'>Page</span>",
            jump,
            f"        <span class='ms-2 ml-2'>of {current.pages} &middot; {tags}</span>",
            "    </small>",
            (
                step.format(
                    self.page_url(current.page + 1, current.per_page, query), "Next &raquo;"
                )
                if current.has_next
                else "    <span class='text-muted'>Next &raquo;</span>"
            ),
            "</div>",
        ]

    @staticmethod
    def render_search(query: str, per_page: int, matches: int, total: int) -> List[str]:
        """
        Its own GET form, outside the POST one - nested forms are invalid, and typing
        here must never be able to trigger a save.
        """
        from markupsafe import escape

        # ms-*/me-*, not ml-*/mr-*: the theme is Bootstrap 5 (its own markup uses
        # `form-switch` and `ms-0`), where the BS4 names render no margin at all.
        html: List[str] = [
            "<form action='' method='GET' role='search' class='d-flex align-items-center mb-3'>",
            f"    <input type='hidden' name='per_page' value='{per_page}' />",
            "    <input type='search' name='q' class='form-control form-control-default'"
            f" value='{escape(query)}' placeholder='Search tags by name or content' />",
            "    <button type='submit' class='btn btn-sm bg-gradient-primary mb-0 ms-2 ml-2'>"
            "Search</button>",
        ]
        if query:
            html.append(
                "    <a href='?per_page={}' class='btn btn-sm bg-gradient-secondary mb-0 ms-2 ml-2'>"
                "Clear</a>".format(per_page)
            )
        html.append("</form>")
        if query:
            html.append(
                "<small class='text-muted'>{} of {} tag{} match &quot;{}&quot;.</small>".format(
                    matches, total, "" if total == 1 else "s", escape(query)
                )
            )
        return html

    @staticmethod
    def describe_tag(tag: Optional[Tag]) -> str:
        """The row's read-only facts - deleting it destroys these, and they were invisible."""
        from markupsafe import escape

        if tag is None:
            return ""
        parts = [f"{tag.uses} uses", f"created {tag.created_at:%Y-%m-%d}"]
        if tag.aliases:
            parts.append("aliases: {}".format(", ".join(str(escape(a)) for a in tag.aliases)))
        return " &middot; ".join(parts)

    async def get_dashboard_page(
        self, user: discord.User, guild: Optional[discord.Guild], **kwargs: Any
    ) -> Dict[str, Any]:
        import wtforms
        from markupsafe import Markup

        from ..core import TAGSCRIPT_LIMIT
        from ..utils import MAX_TAG_NAME_LENGTH

        class MarkdownTextAreaField(wtforms.TextAreaField):
            def __call__(
                self,
                disable_toolbar: bool = False,
                **kwargs: Any,
            ) -> Markup:
                # Merge classes manually because WTForms call kwargs overwrite `render_kw` theme classes.
                classes = [
                    (self.render_kw or {}).get("class", ""),
                    kwargs.pop("class", ""),
                    "markdown-text-area-field",
                ]
                if disable_toolbar:
                    classes.append("markdown-text-area-field-toolbar-disabled")
                kwargs["class"] = " ".join(part for part in classes if part)
                return super().__call__(**kwargs)

        class TagForm(kwargs["Form"]):
            # Rendered by `hidden_tag()` to track original tag identity for renames.
            original_name: wtforms.HiddenField = wtforms.HiddenField()
            tag_name: wtforms.StringField = wtforms.StringField(
                "Name",
                validators=[
                    wtforms.validators.InputRequired(),
                    # \A..\Z, not ^..$: `$` also matches before a trailing newline,
                    # so `^[^\s]+$` accepts "name\n" and stores an uninvokable tag.
                    wtforms.validators.Regexp(r"\A[^\s]+\Z"),
                    wtforms.validators.Length(max=MAX_TAG_NAME_LENGTH),
                ],
            )
            tagscript: MarkdownTextAreaField = MarkdownTextAreaField(
                "Script",
                validators=[
                    wtforms.validators.InputRequired(),
                    wtforms.validators.Length(max=TAGSCRIPT_LIMIT),
                    kwargs["DpyObjectConverter"](TagScriptConverter),
                ],
            )

        class TagsForm(kwargs["Form"]):
            rendered_names: wtforms.HiddenField = wtforms.HiddenField()
            tags = wtforms.FieldList(wtforms.FormField(TagForm))
            submit: wtforms.SubmitField = wtforms.SubmitField("Save Modifications")

            def __init__(self, tags: Dict[str, str]) -> None:
                super().__init__(prefix="tags_form_")
                for name, tagscript in tags.items():
                    self.tags.append_entry(
                        {
                            "original_name": name,
                            "tag_name": name,
                            "tagscript": tagscript,
                        }
                    )
                self.tags.default = [
                    entry for entry in self.tags.entries if entry.csrf_token.data is None
                ]
                self.tags.entries = [
                    entry for entry in self.tags.entries if entry.csrf_token.data is not None
                ]

        # Key by `tag.name` only (excluding aliases) so missing alias keys aren't mistaken for deleted tags.
        if guild is not None:
            # .get, not [] - guild_tag_cache is a defaultdict, and indexing it on
            # a read creates an empty entry for every guild whose page is opened.
            cache = self.guild_tag_cache.get(guild.id, {})
        else:
            cache = self.global_tag_cache
        existing_tags: Dict[str, Tag] = {tag.name: tag for tag in cache.values()}
        extra: Dict[str, Any] = kwargs.get("extra_kwargs") or {}
        query: str = str(extra.get("q") or "").strip()
        all_tags: List[Tag] = sorted(existing_tags.values(), key=lambda tag: tag.name)
        matching: List[Tag] = search_tags(all_tags, query) if query else all_tags
        current: Page = paginate(
            matching,
            page=extra.get("page"),
            per_page=extra.get("per_page"),
        )
        tags_form: TagsForm = TagsForm({tag.name: tag.tagscript for tag in current.items})
        submitted_names: str = tags_form.rendered_names.data or ""

        notifications: List[Dict[str, str]] = []
        if tags_form.validate_on_submit() and await tags_form.validate_dpy_converters():
            result: SaveResult = await self.save_dashboard_tags(
                user, guild, tags_form, existing_tags
            )
            if result.warning is None:
                return {
                    "status": 0,
                    "notifications": [
                        {
                            "message": result.summary,
                            "category": "success",
                        }
                    ],
                    "redirect_url": kwargs["request_url"],
                }
            notifications.append({"message": result.warning, "category": "warning"})

        # Re-render submitted input after a failed save so users don't lose their edits.
        rendered_rows = tags_form.tags.entries if notifications else tags_form.tags.default
        tags_form.rendered_names.data = submitted_names or " ".join(
            tag.name for tag in current.items
        )

        html_form: List[str] = self.render_search(
            query, current.per_page, current.total, len(all_tags)
        )
        html_form.extend(
            [
                "<form action='' method='POST' role='form' enctype='multipart/form-data'>",
                f"    {tags_form.hidden_tag()}",
            ]
        )

        for i, tag_form in enumerate(rendered_rows):
            html_form.append("    <div class='row mb-3'>")
            if i > 0:
                html_form.append("        <hr class='horizontal dark' />")
            # maxlength on the script field too, so an existing row gives the
            # browser the same limit the JS-built row and the validator use.
            tag_form.tag_name.render_kw, tag_form.tagscript.render_kw = {
                "class": "form-control form-control-default",
            }, {
                "class": "form-control form-control-default",
                "maxlength": TAGSCRIPT_LIMIT,
            }
            html_form.extend(
                [
                    f"        {tag_form.hidden_tag()}",
                    "        <div class='col-md-5'>",
                    "            <div class='form-group'>",
                    f"                {tag_form.tag_name(placeholder='Name')}",
                    "            </div>",
                    "        </div>",
                    "        <div class='col-md-7'>",
                    "            <div class='form-group'>",
                    f"                {tag_form.tagscript(rows=4, disable_toolbar=True, placeholder='Script')}",
                    "            </div>",
                    "        </div>",
                    "        <div class='col-md-12 d-flex justify-content-between align-items-center'>",
                    f"            <small class='text-muted'>{self.describe_tag(existing_tags.get(tag_form.original_name.data))}</small>",
                    "            <a href='javascript:void(0);' onclick='this.parentElement.parentNode.remove();' class='text-danger me-3 mr-3'><i class='fa fa-minus-circle'></i> Delete Tag</a>",
                    "        </div>",
                    "    </div>",
                ]
            )
        tags_form.submit.render_kw = {
            "class": "btn mb-0 bg-gradient-success btn-md w-100 my-4 mb-2"
        }
        html_form.extend(
            [
                "    <a href='javascript:void(0);' onclick='createTag(this);' class='text-success me-3 mr-3'><i class='fa fa-plus-circle'></i> Create Tag</a>",
                "    <div class='text-center'>",
                f"        {tags_form.submit()}",
                "    </div>",
                "</form>",
            ]
        )
        html_form.extend(self.render_pagination(current, query))
        tags_form_str: Markup = Markup("\n".join(html_form))

        return {
            "status": 0,
            "notifications": notifications,
            "web_content": {
                "source": WEB_CONTENT,
                "tags_form": tags_form_str,
                "tags_form_length": max(
                    (int(row.name.rsplit("-", 1)[-1]) + 1 for row in rendered_rows), default=0
                ),
                "tagscript_limit": TAGSCRIPT_LIMIT,
                "tag_name_limit": MAX_TAG_NAME_LENGTH,
            },
        }

    @dashboard_page(
        name=None,
        description="Manage Global Tags.",
        is_owner=True,
        methods=("GET", "POST"),
    )
    async def dashboard_global_page(self, user: discord.User, **kwargs: Any) -> Dict[str, Any]:
        if user.id not in self.bot.owner_ids:
            # error_code/error_message, or there is nothing for the webserver to
            # render and it returns the raw result dict to the browser.
            return {
                "status": 1,
                "error_code": 403,
                "error_message": "You must be the owner of the bot to manage global tags.",
            }
        return await self.get_dashboard_page(user=user, guild=None, **kwargs)

    @dashboard_page(
        name="guild",
        description="Manage Guild Tags.",
        methods=("GET", "POST"),
    )
    async def dashboard_guild_page(
        self, user: discord.User, guild: discord.Guild, **kwargs: Any
    ) -> Dict[str, Any]:
        member: Optional[discord.Member] = guild.get_member(user.id)
        if user.id not in self.bot.owner_ids and (
            member is None
            or not (await self.bot.is_mod(member) or member.guild_permissions.manage_guild)
        ):
            return {
                "status": 1,
                "error_code": 403,
                "error_message": "You must be a moderator of this server to manage its tags.",
            }
        return await self.get_dashboard_page(user=user, guild=guild, **kwargs)
