==============
Parsing Blocks
==============

Parsing blocks interact with the tag invocation and affect the tag's
output in Discord.

------------------
Restriction Blocks
------------------

The following blocks allow for restriction of tags behind roles or
channels, or setting tag cooldowns.

^^^^^^^^^^^^^
Require Block
^^^^^^^^^^^^^

.. autoclass:: TagScriptEngine.RequireBlock

^^^^^^^^^^^^^^^
Blacklist Block
^^^^^^^^^^^^^^^

.. autoclass:: TagScriptEngine.BlacklistBlock

^^^^^^^^^^^^^^
Cooldown Block
^^^^^^^^^^^^^^

.. autoclass:: TagScriptEngine.CooldownBlock

--------------
Message Blocks
--------------

Message blocks modify the tag's output.

^^^^^^^^^^^
Embed Block
^^^^^^^^^^^

.. autoclass:: TagScriptEngine.EmbedBlock

^^^^^^^^^^^^^^^
Component Block
^^^^^^^^^^^^^^^

.. autoclass:: TagScriptEngine.ComponentBlock

^^^^^^^^^^^^^^
Redirect Block
^^^^^^^^^^^^^^

.. autoclass:: TagScriptEngine.RedirectBlock

.. note::
    ``{redirect}`` moves only the tag's own message, never the output of its
    ``{c:}`` commands. Commands always run in the channel the tag was used in,
    as if typed there: their replies post in that channel, and a command that
    acts on "this channel" acts on that one.

    - ``{redirect(reply)}`` sends only the tag's message as a reply; ``{reply}``
      also makes each command answer as a reply.
    - ``{silent}`` hides what the commands send.

^^^^^^^^^^^^
Delete Block
^^^^^^^^^^^^

.. autoclass:: tags.blocks.DeleteBlock

^^^^^^^^^^^^^^
React Block
^^^^^^^^^^^^^^

.. autoclass:: tags.blocks.ReactBlock

--------------
Utility Blocks
--------------

The following utility blocks extend the power of tags that interface
with bot commands.

^^^^^^^^^^^^^
Command Block
^^^^^^^^^^^^^

.. autoclass:: TagScriptEngine.CommandBlock

.. note::
    A command always runs in the channel the tag was used in, even when the tag
    has a ``{redirect}``. See the note under :ref:`Redirect Block`.

^^^^^^^^^^^
Sleep Block
^^^^^^^^^^^

.. autoclass:: TagScriptEngine.SleepBlock

^^^^^^^^^^^^^^^^^^
Command Info Block
^^^^^^^^^^^^^^^^^^

.. autoclass:: TagScriptEngine.RedCommandAdapter

^^^^^^^^^^^^^^
Override Block
^^^^^^^^^^^^^^

.. autoclass:: TagScriptEngine.OverrideBlock

^^^^^^^^^^^^
Silent Block
^^^^^^^^^^^^

.. autoclass:: tags.blocks.SilentBlock

^^^^^^^^^^^
Reply Block
^^^^^^^^^^^

.. autoclass:: tags.blocks.ReplyBlock

^^^^^^^^^^^^^^^^^^^^^^
Allowed Mentions Block
^^^^^^^^^^^^^^^^^^^^^^

.. Lives in the engine, not the cog - the cog's duplicate copy was removed.
.. autoclass:: TagScriptEngine.AllowedMentionsBlock
