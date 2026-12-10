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

from typing import ClassVar, Optional, Tuple

from TagScriptEngine import Block, Context, helper_parse_if


class DeleteBlock(Block):
    """
    Delete blocks will delete the invocation message if the given parameter is true. If there is no parameter i.e. ``{delete}`` it will default to true.

    Like the ``{sleep}`` block, the delete happens at the position it is written
    in, relative to the tag's command blocks: ``{delete}{c:ping}`` deletes the
    message before ``ping`` runs, while ``{c:ping}{delete}`` deletes it after.

    .. tip::
        Some commands need the invocation message to still exist while they run,
        e.g. ones that read its **attachments** or react to it. Place ``{delete}``
        **after** such commands.

    **Usage:** ``{delete([bool])``

    **Aliases:** ``delete``, ``del``

    **Payload:** None

    **Parameter:** bool, None

    **Examples:** ::

        {delete}
        {delete({args(1)}==delete)}
        {del}
    """

    ACCEPTED_NAMES: ClassVar[Tuple[str, ...]] = ("delete", "del")

    @classmethod
    def will_accept(cls, ctx: Context) -> bool:
        return super().will_accept(ctx)

    def process(self, ctx: Context) -> Optional[str]:
        if "delete" in ctx.response.actions.keys():
            # Consume the repeat; None leaks the raw block text into the output.
            return ""
        if ctx.verb.parameter is None:
            value = True
        else:
            # helper_parse_if returns None for empty/unparseable input; a real bool keeps the reactu gate working.
            value = helper_parse_if(ctx.verb.parameter) or False
        ctx.response.actions["delete"] = value
        # Record the position among command/sleep steps so the processor deletes in source order.
        actions = ctx.response.actions
        actions["delete_at"] = (len(actions.get("commands", [])), len(actions.get("sleeps", [])))
        return ""
