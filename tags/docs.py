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
from typing import Dict, Final

_BASE: Final[str] = "https://cool-cogs.readthedocs.io/en/latest/tags/"
_TSE: Final[str] = _BASE + "tse_blocks.html#"
_PARSING: Final[str] = _BASE + "parsing_blocks.html#"
_VARS: Final[str] = _BASE + "default_variables.html#"

# Canonical block name -> docs anchor.
_SECTIONS: Dict[str, str] = {
    "assignment": _TSE + "assignment-block",
    "random": _TSE + "random-block",
    "math": _TSE + "math-block",
    "range": _TSE + "range-block",
    "if": _TSE + "if-block",
    "any": _TSE + "any-block",
    "all": _TSE + "all-block",
    "break": _TSE + "break-block",
    "fiftyfifty": _TSE + "fifty-fifty-block",
    "stop": _TSE + "stop-block",
    "replace": _TSE + "replace-block",
    "python": _TSE + "in-contains-index-block",
    "urlencode": _TSE + "urlencode-block",
    "strftime": _TSE + "strftime-block",
    "substring": _TSE + "substring-block",
    "upper": _TSE + "upper-block",
    "lower": _TSE + "lower-block",
    "count": _TSE + "count-block",
    "length": _TSE + "length-block",
    "join": _TSE + "join-block",
    "list": _TSE + "list-block",
    "cycle": _TSE + "cycle-block",
    "ordinal": _TSE + "ordinal-block",
    "require": _PARSING + "require-block",
    "blacklist": _PARSING + "blacklist-block",
    "cooldown": _PARSING + "cooldown-block",
    "embed": _PARSING + "embed-block",
    "component": _PARSING + "component-block",
    "redirect": _PARSING + "redirect-block",
    "delete": _PARSING + "delete-block",
    "react": _PARSING + "react-block",
    "command": _PARSING + "command-block",
    "commandinfo": _PARSING + "command-info-block",
    "sleep": _PARSING + "sleep-block",
    "override": _PARSING + "override-block",
    "allowedmentions": _PARSING + "allowed-mentions-block",
    "silent": _PARSING + "silent-block",
    "reply": _PARSING + "reply-block",
    # default_variables.html has no per-variable Args section, so this lands on
    # the page rather than a dead anchor.
    "args": _BASE + "default_variables.html",
    "uses": _VARS + "uses-block",
    "author": _VARS + "author-block",
    "target": _VARS + "target-block",
    "channel": _VARS + "channel-block",
    "server": _VARS + "server-block",
    "bot": _VARS + "bot-block",
}

# Every accepted name/alias -> its canonical section. Kept here rather than
# duplicating URLs so `[p]tag docs del` resolves like `[p]tag docs delete`.
_ALIASES: Dict[str, str] = {
    "=": "assignment",
    "assign": "assignment",
    "let": "assignment",
    "var": "assignment",
    "rand": "random",
    "#": "random",
    "m": "math",
    "calc": "math",
    "+": "math",
    "rangef": "range",
    "or": "any",
    "and": "all",
    "short": "break",
    "shortcircuit": "break",
    "5050": "fiftyfifty",
    "50": "fiftyfifty",
    "?": "fiftyfifty",
    "halt": "stop",
    "error": "stop",
    "in": "python",
    "contains": "python",
    "index": "python",
    "strf": "strftime",
    "unix": "strftime",
    "substr": "substring",
    "uppercase": "upper",
    "lowercase": "lower",
    "len": "length",
    "ord": "ordinal",
    "whitelist": "require",
    "comp": "component",
    "cv2": "component",
    "c2": "component",
    "del": "delete",
    "reactu": "react",
    "c": "command",
    "com": "command",
    "pause": "sleep",
    "wait": "sleep",
    "mentions": "allowedmentions",
    "allowedmention": "allowedmentions",
    "silence": "silent",
    "respond": "reply",
    "user": "author",
    "member": "target",
    "guild": "server",
}

BLOCKS: Dict[str, str] = {
    **_SECTIONS,
    **{alias: _SECTIONS[canonical] for alias, canonical in _ALIASES.items()},
}
