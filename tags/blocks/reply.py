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


class ReplyBlock(Block):
    """
    Reply blocks are conditional components that trigger bot responses to be replied when the specified parameter is set to ``True``.
    If no parameter is provided ``{reply}``, it'll default to ``True``.

    **Usage:** ``{reply([bool])}``

    **Payload:** None

    **Parameter:** bool, None

    **Examples:** ::

        {reply}
        {reply(False)}
    """

    ACCEPTED_NAMES: ClassVar[Tuple[str, ...]] = ("reply", "respond")

    @classmethod
    def will_accept(cls, ctx: Context) -> bool:
        return super().will_accept(ctx)

    def process(self, ctx: Context) -> Optional[str]:
        if "reply" in ctx.response.actions.keys():
            # Consume the repeat; None leaks the raw block text into the output.
            return ""
        if ctx.verb.parameter is None:
            value = True
        else:
            # See DeleteBlock: keep the tri-state out of the action dict.
            value = helper_parse_if(ctx.verb.parameter) or False
        ctx.response.actions["reply"] = value
        return ""
