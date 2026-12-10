"""
MIT License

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

from __future__ import annotations

import asyncio
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

TagData = Dict[str, Any]

GLOBAL = 0

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tags (
    scope INTEGER NOT NULL,
    name TEXT NOT NULL,
    author INTEGER,
    data TEXT NOT NULL,
    PRIMARY KEY (scope, name)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS tags_author ON tags (author);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
) WITHOUT ROWID;
"""
_PUT = "INSERT OR REPLACE INTO tags (scope, name, author, data) VALUES (?, ?, ?, ?)"


def _row(scope: int, name: str, data: TagData) -> Tuple[int, str, Optional[int], str]:
    author = data.get("author_id") or data.get("author")
    return scope, name, author if isinstance(author, int) else None, json.dumps(data, separators=(",", ":"))


class TagStore:
    """
    Every tag in one SQLite file in the cog's data folder, one row per tag.

    Red Config's JSON driver rewrites the cog's whole file on every write, so a
    tag save took seconds on a bot with many servers. Here a save touches one
    row, on a worker thread of its own, never on the event loop.

    ``scope`` is the server ID, or 0 (``GLOBAL``) for global tags. ``data`` is
    the tag dict as JSON, the shape ``Tag.to_dict`` gives. ``meta`` records the
    one-time move out of Config.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tags-store")
        self._db: Optional[sqlite3.Connection] = None

    async def _call(self, fn: Callable[..., Any], *args: Any) -> Any:
        return await asyncio.get_running_loop().run_in_executor(self._pool, fn, *args)

    async def open(self) -> None:
        await self._call(self._open)

    def _open(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(str(self.path), check_same_thread=False)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        db.execute("PRAGMA busy_timeout=5000")
        db.executescript(_SCHEMA)
        self._db = db

    async def close(self) -> None:
        await self._call(self._close)
        self._pool.shutdown(wait=True)

    def _close(self) -> None:
        if self._db is not None:
            self._db.close()
            self._db = None

    async def moved(self) -> bool:
        return await self._call(
            lambda: self._db.execute("SELECT 1 FROM meta WHERE key = 'moved'").fetchone() is not None
        )

    async def mark_moved(self) -> None:
        def mark() -> None:
            with self._db:
                self._db.execute("INSERT OR REPLACE INTO meta VALUES ('moved', '1')")

        await self._call(mark)

    async def put(self, scope: int, name: str, data: TagData) -> None:
        def put() -> None:
            with self._db:
                self._db.execute(_PUT, _row(scope, name, data))

        await self._call(put)

    async def put_many(self, scope: int, tags: Dict[str, TagData], *, only_new: bool = False) -> int:
        """Store several tags in one transaction; ``only_new`` never replaces a stored one. Returns how many were written."""

        def put_many() -> int:
            sql = _PUT.replace("OR REPLACE", "OR IGNORE") if only_new else _PUT
            with self._db:
                before = self._db.total_changes
                self._db.executemany(sql, [_row(scope, n, d) for n, d in tags.items()])
                return self._db.total_changes - before

        return await self._call(put_many)

    async def import_all(self, held: Dict[int, Dict[str, TagData]]) -> None:
        """Store every scope's tags in one transaction, for the move out of Config."""

        def import_all() -> None:
            with self._db:
                self._db.executemany(
                    _PUT, (_row(scope, n, d) for scope, tags in held.items() for n, d in tags.items())
                )

        await self._call(import_all)

    async def rename(self, scope: int, old: str, new: str, data: TagData) -> None:
        def rename() -> None:
            with self._db:
                self._db.execute("DELETE FROM tags WHERE scope = ? AND name = ?", (scope, old))
                self._db.execute(_PUT, _row(scope, new, data))

        await self._call(rename)

    async def delete(self, scope: int, name: str) -> None:
        def delete() -> None:
            with self._db:
                self._db.execute("DELETE FROM tags WHERE scope = ? AND name = ?", (scope, name))

        await self._call(delete)

    async def delete_many(self, rows: Iterable[Tuple[int, str]]) -> None:
        rows = list(rows)

        def delete_many() -> None:
            with self._db:
                self._db.executemany("DELETE FROM tags WHERE scope = ? AND name = ?", rows)

        await self._call(delete_many)

    async def replace_scope(self, scope: int, tags: Dict[str, TagData]) -> None:
        """Make one server's (or the global) tags exactly ``tags``, in one transaction."""

        def replace() -> None:
            with self._db:
                self._db.execute("DELETE FROM tags WHERE scope = ?", (scope,))
                self._db.executemany(_PUT, [_row(scope, n, d) for n, d in tags.items()])

        await self._call(replace)

    async def scope_tags(self, scope: int) -> Dict[str, TagData]:
        def read() -> Dict[str, TagData]:
            rows = self._db.execute("SELECT name, data FROM tags WHERE scope = ? ORDER BY name", (scope,))
            return {name: json.loads(data) for name, data in rows}

        return await self._call(read)

    async def scopes(self) -> Set[int]:
        """Every server ID that has at least one tag (global tags not included)."""

        def read() -> Set[int]:
            return {scope for (scope,) in self._db.execute("SELECT DISTINCT scope FROM tags WHERE scope != 0")}

        return await self._call(read)

    async def by_author(self, author_id: int) -> List[Tuple[int, str]]:
        def read() -> List[Tuple[int, str]]:
            return self._db.execute("SELECT scope, name FROM tags WHERE author = ?", (author_id,)).fetchall()

        return await self._call(read)

    async def clear(self) -> None:
        def clear() -> None:
            with self._db:
                self._db.execute("DELETE FROM tags")

        await self._call(clear)

    async def mismatches(self, held: Dict[int, Dict[str, TagData]]) -> List[str]:
        """Compare the store with ``held`` ({scope: {name: data}}) exactly; one line per scope that differs."""

        def compare() -> List[str]:
            stored: Dict[int, Dict[str, TagData]] = {}
            for scope, name, data in self._db.execute("SELECT scope, name, data FROM tags"):
                stored.setdefault(scope, {})[name] = json.loads(data)
            problems = []
            for scope in sorted(set(stored) | set(held)):
                want, got = held.get(scope, {}), stored.get(scope, {})
                if want != got:
                    where = "global tags" if scope == GLOBAL else f"server {scope}"
                    problems.append(f"{where}: {len(want)} in Config, {len(got)} copied")
            return problems

        return await self._call(compare)
