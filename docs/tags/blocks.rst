====
Tags
====

Tags come with the ability to create powerful custom commands through the usage of tag blocks.
The basic block begins with a ``{`` and ends with an ``}``.
More advanced blocks may contain after the block declaration ``()`` to specify a parameter or a ``:`` to specify a payload.

Block Syntax
------------

``{block(parameter):payload}``

``[arg]`` = Optional

``<arg>`` = Required

Writing TagScript In Discord
----------------------------

Discord turns ``:word:`` into an emoji when the word is an emoji name, so
``{=(log):c:botutils elog}`` arrives as ``{=(log)©botutils elog}``. Wrap the
TagScript in a code block, with or without a language, or in inline code when
you run ``[p]tag add``, ``edit`` or ``append``. The bot saves what's inside:

.. code-block:: none

    [p]tag add elog ```py
    {=(log):c:botutils elog}
    {{log}}
    ```

Only one wrapper around the whole TagScript is removed, so to save a tag whose
reply is nothing but a code block, add any text outside it or use the dashboard.

.. _Declining Blocks:

When A Block Cannot Handle Its Input
------------------------------------

A block that cannot handle what it was given does not raise an error - it **declines**,
and a declined block leaves its literal text in the message. So a block that shows up
verbatim in the output is usually telling you it could not use its input:

.. code-block:: yaml

    {math:1/0}          # -> {math:1/0}    division by zero is not a number
    {range:10}          # -> {range:10}    "10" is a number, not a lowest-highest range

This is deliberate, and it is the same mechanism that lets a **variable named after a
block** be read. A block always gets first refusal on its own name, so a variable with
that name is only reachable through a form the block itself declines:

.. code-block:: yaml

    {=(math):hi}
    {math}              # -> hi     the math block needs an expression, so it declines
    {math:1+1}          # -> 2.0    the math block handles this, and wins

.. tip::
    If a block is appearing literally in your tag's output, check its documented
    parameter and payload first - the block is refusing the input, not erroring.
    See the caution in the :ref:`Assignment Block` for the variable-naming side of this.

Usage
-----
.. note:: ``[p]`` is your prefix.

Add a tag using the following command::

    [p]tag add mytag Hello world!

Invoke the tag with your bot prefix and the tag's name as if it were a command::

    [p]mytag

The bot will then respond with the stored tag content::

    Hello world!

^^^^^^^^^^^^^^^^^^^^^
Default Tag Variables
^^^^^^^^^^^^^^^^^^^^^

Tags come with built-in variable blocks you can access for more information about the invocation context.
These are:

*   ``args``
*   ``uses``
*   ``author`` | ``user``
*   ``target`` | ``member``
*   ``channel``
*   ``guild`` | ``server``
*   ``bot``

You can see attributes available using these blocks in :doc:`default_variables`.

Below is an example tag that returns info related to the tag author. ::

    [p]tag add authorinfo Username: **{author}**
    ID: **{author(id)}**
    Creation Date: **{author(created_at)}**
    Bot: **{author(bot)}**

The ``args`` block can be useful for customizing tags and works well with the :ref:`Command Block`.
Simple echo command that validates if args were provided::

    [p]tag add echo {if({args}==):You must provide text to echo.|{args}}

Here's a tag that uses the default variable blocks as well as the :ref:`If Block`::

    [p]tag add startertag Hi, this is an example of a tag.
    This tag will now invoke a ping command.
    {c:ping}
    {delete({args(0)}==delete)}
    {embed({
        "title":"The server this was invoked on was {server}.",
        "description":"{if({args}==):You did not provide any arguments for this tag|The arguments provided were: `{args}`}",
        "thumbnail":{"url":"{guild(icon)}"},
        "author":{"name":"{author} invoked this tag.","icon_url":"{author(avatar)}"},
        "color":2105893,
        "footer":{"icon_url":"{author(avatar)}","text":"{target} is the target of this tag."}
    })}
