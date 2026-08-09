import datetime
from typing import Any, Callable, Final, List, NamedTuple, Optional, Set

from redbot.core import commands
from redbot.core.bot import Red

from ..objects import Tag

# Each row is a 4-line editor, so a page is about one screenful. Raise it per
# request with `?per_page=`, up to MAX.
TAGS_PER_PAGE: Final[int] = 3
MAX_TAGS_PER_PAGE: Final[int] = 100


class SaveResult(NamedTuple):
    """Outcome of a dashboard save: a warning to show, or a summary of what changed."""

    warning: Optional[str] = None
    summary: str = ""


class Page(NamedTuple):
    """One page of tags, plus what the controls need to draw themselves."""

    items: List[Any]
    page: int
    pages: int
    total: int
    per_page: int

    @property
    def has_prev(self) -> bool:
        return self.page > 1

    @property
    def has_next(self) -> bool:
        return self.page < self.pages


def _bounded_int(value: Any, default: int, *, maximum: Optional[int] = None) -> int:
    """Query-string values arrive as untrusted strings, or missing entirely."""
    if isinstance(value, str) and value.isdigit():
        value = int(value)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        return default
    return value if maximum is None else min(value, maximum)


def paginate(
    items: List[Any],
    *,
    page: Any = None,
    per_page: Any = None,
    default_per_page: int = TAGS_PER_PAGE,
) -> Page:
    """
    Slice `items` for one page.

    An empty list is page 1 of 1, not 0 of 0, and an out-of-range page clamps to
    the last one - the page number comes from the URL, so it is whatever someone
    typed.
    """
    per_page = _bounded_int(per_page, default_per_page, maximum=MAX_TAGS_PER_PAGE)
    total = len(items)
    pages = max(1, -(-total // per_page))
    page = min(_bounded_int(page, 1), pages)
    start = (page - 1) * per_page
    return Page(items[start : start + per_page], page, pages, total, per_page)


def search_tags(tags: List[Tag], query: str) -> List[Tag]:
    """Case-insensitive substring match over name, aliases and script."""
    needle = query.casefold()
    return [
        tag
        for tag in tags
        if needle in tag.name.casefold()
        or needle in tag.tagscript.casefold()
        or any(needle in alias.casefold() for alias in tag.aliases)
    ]


def dashboard_page(*args: Any, **kwargs: Any) -> Callable[[Any], Any]:
    def decorator(func: Callable) -> Callable[[Any], Any]:
        func.__dashboard_decorator_params__ = (args, kwargs)
        return func

    return decorator


def first_duplicate(values: List[str]) -> Optional[str]:
    seen: Set[str] = set()
    for value in values:
        if value in seen:
            return value
        seen.add(value)
    return None


def get_tags_cog(
    bot: Red,
    name: str,
    tagscript: str,
    *,
    guild_id: Optional[int],
    author_id: int,
    created_at: datetime.datetime,
) -> Tag:
    cog: Optional[commands.Cog] = bot.get_cog("Tags")
    return Tag(
        cog,
        name,
        tagscript,
        guild_id=guild_id,
        author_id=author_id,
        created_at=created_at,
    )


WEB_CONTENT: Final[
    str
] = """
    {{ tags_form|safe }}

    <script>
        var tag_index = {{ tags_form_length }} - 1;
        function createTag(element) {
            var newRow = document.createElement("div");
            newRow.classList.add("row", "mb-3");
            tag_index += 1;
            if (document.querySelectorAll("#third-party-content .row").length != 0) {
                var horizontal = '<hr class="horizontal dark" />\\n';
            } else {
                var horizontal = "";
            }
            newRow.innerHTML = horizontal + `
                <input id="tags_form_tags-${tag_index}-csrf_token" name="tags_form_tags-${tag_index}-csrf_token" type="hidden" value="{{ csrf_token() }}">
                <input id="tags_form_tags-${tag_index}-original_name" name="tags_form_tags-${tag_index}-original_name" type="hidden" value="">
                <div class="col-md-5">
                    <div class="form-group">
                        <input class="form-control form-control-default" id="tags_form_tags-${tag_index}-tag_name" maxlength="{{ tag_name_limit }}" name="tags_form_tags-${tag_index}-tag_name" required type="text" value="" placeholder="Name">
                    </div>
                </div>
                <div class="col-md-7">
                    <div class="form-group">
                        <textarea class="form-control form-control-default markdown-text-area-field markdown-text-area-field-toolbar-disabled" id="tags_form_tags-${tag_index}-tagscript" maxlength="{{ tagscript_limit }}" name="tags_form_tags-${tag_index}-tagscript" required rows="4" placeholder="Script"></textarea>
                    </div>
                </div>
                <div class="col-md-12 d-flex justify-content-end align-items-center">
                    <a href="javascript:void(0);" onclick="this.parentElement.parentNode.remove();" class="text-danger me-3 mr-3"><i class="fa fa-minus-circle"></i> Delete Tag</a>
                </div>
            `
            element.parentNode.insertBefore(newRow, element);
            MarkdownField(document.getElementById(`tags_form_tags-${tag_index}-tagscript`));
            document.getElementById(`tags_form_tags-${tag_index}-tag_name`).focus();
        }
    </script>
"""
