"""
Storage layer for Raw Archive.

This is extracted from a larger SQLite-based chat storage system.
Adapt the message-reading methods to match your own storage schema.

Dependencies: aiosqlite (pip install aiosqlite)

Key assumptions about YOUR message storage:
  - Messages have: id, conversation_id, role, content, created_at
  - Content is either a plain string or a list of {type, text} blocks
  - Messages are ordered by creation time (or rowid)
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import aiosqlite


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _new_id(prefix: str = "") -> str:
    short = uuid.uuid4().hex[:16]
    return f"{prefix}{short}" if prefix else short


def _row_to_dict(row: aiosqlite.Row | None) -> Optional[dict[str, Any]]:
    if row is None:
        return None
    d = dict(row)
    for key in ("content",):
        if key in d and isinstance(d[key], str) and d[key]:
            try:
                d[key] = json.loads(d[key])
            except json.JSONDecodeError:
                pass
    return d


class RawArchiveStorage:
    """Raw Archive storage operations on top of an aiosqlite connection.

    In production this would be methods on your main Storage class.
    Separated here for clarity.
    """

    def __init__(self, conn: aiosqlite.Connection) -> None:
        self._conn = conn

    # ── Helpers ──────────────────────────────────────────────

    def _content_to_plain_text(self, content: Any) -> str:
        """Extract plain text from message content (string or block list)."""
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts: list[str] = []
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    parts.append(str(block.get("text") or ""))
            return "".join(parts)
        return str(content or "")

    def _make_indexed_text(self, content: Any, max_chars: int) -> str:
        """Normalize and optionally truncate message content for indexing."""
        text = self._content_to_plain_text(content)
        text = " ".join(text.replace("\x00", " ").split())
        if max_chars > 0 and len(text) > max_chars:
            half = max(1, (max_chars - len(" [...truncated...] ")) // 2)
            text = text[:half].rstrip() + " [...truncated...] " + text[-half:].lstrip()
        return text.strip()

    def _quote_fts_query(self, query: str) -> str:
        """Quote each word for FTS5 phrase matching."""
        parts = (query or "").split()
        if not parts:
            return ""
        return " ".join(
            '"' + part.replace('"', '""') + '"'
            for part in parts
        )

    def _build_exchanges(
        self, messages: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Group consecutive user/assistant messages into exchanges (turns)."""
        exchanges: list[dict[str, Any]] = []
        cur: Optional[dict[str, Any]] = None
        for msg in messages:
            role = msg.get("role")
            if role == "user":
                if cur is not None:
                    exchanges.append(cur)
                cur = {
                    "time": msg.get("created_at"),
                    "message_ids": [msg.get("id")],
                    "messages": [msg],
                }
            elif role == "assistant":
                if cur is None:
                    cur = {
                        "time": msg.get("created_at"),
                        "message_ids": [msg.get("id")],
                        "messages": [msg],
                    }
                else:
                    cur["messages"].append(msg)
                    cur["message_ids"].append(msg.get("id"))
            else:
                continue
        if cur is not None:
            exchanges.append(cur)
        return exchanges

    # ── Index Write ──────────────────────────────────────────

    async def get_message(self, message_id: str) -> Optional[dict[str, Any]]:
        """Fetch a single message by ID.

        >>> ADAPT THIS to your own message storage schema. <<<
        """
        async with self._conn.execute(
            "SELECT rowid, * FROM messages WHERE id = ?", (message_id,)
        ) as cur:
            row = await cur.fetchone()
        return _row_to_dict(row)

    async def append_for_message_ids(
        self,
        message_ids: list[str],
        max_indexed_chars: int = 4000,
    ) -> int:
        """Index user/assistant messages into raw_archive_index + FTS.

        Idempotent: INSERT OR IGNORE prevents duplicates.
        Only text content is indexed — attachments, system messages,
        and tool traces are skipped.
        """
        written = 0
        for mid in message_ids:
            msg = await self.get_message(mid)
            if not msg or msg.get("role") not in ("user", "assistant"):
                continue
            indexed_text = self._make_indexed_text(
                msg.get("content"), max_indexed_chars
            )
            if not indexed_text:
                continue
            now = _now_iso()
            cur = await self._conn.execute(
                "INSERT OR IGNORE INTO raw_archive_index"
                "(message_id, conversation_id, channel_id, role, indexed_text, "
                "timestamp, r2_path, created_at) VALUES(?,?,?,?,?,?,?,?)",
                (
                    msg["id"],
                    msg["conversation_id"],
                    msg.get("channel_id"),
                    msg["role"],
                    indexed_text,
                    msg.get("created_at") or now,
                    None,
                    now,
                ),
            )
            if cur.rowcount <= 0:
                continue
            async with self._conn.execute(
                "SELECT rowid FROM raw_archive_index WHERE message_id = ?",
                (msg["id"],),
            ) as row_cur:
                row = await row_cur.fetchone()
            if row is None:
                continue
            await self._conn.execute(
                "INSERT INTO raw_archive_fts(rowid, indexed_text) VALUES(?,?)",
                (int(row["rowid"]), indexed_text),
            )
            written += 1
        if written:
            await self._conn.commit()
        return written

    # ── FTS Search ───────────────────────────────────────────

    async def search(
        self,
        query: str,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Full-text search over the archive index using FTS5 trigram."""
        match = self._quote_fts_query(query)
        if not match:
            return []
        sql = (
            "SELECT rai.rowid AS rowid, rai.message_id, rai.conversation_id, "
            "rai.channel_id, rai.role, rai.indexed_text, rai.timestamp, "
            "rai.r2_path, bm25(raw_archive_fts) AS rank "
            "FROM raw_archive_fts "
            "JOIN raw_archive_index rai ON raw_archive_fts.rowid = rai.rowid "
            "WHERE raw_archive_fts MATCH ? "
            "ORDER BY rank ASC LIMIT ?"
        )
        async with self._conn.execute(sql, (match, int(limit))) as cur:
            rows = await cur.fetchall()
        return [_row_to_dict(r) for r in rows if r is not None]

    # ── Centered Context ─────────────────────────────────────

    async def get_centered_context(
        self,
        message_id: str,
        turns_before: int = 5,
        turns_after: int = 5,
    ) -> Optional[dict[str, Any]]:
        """Read the conversation exchanges surrounding a matched message.

        Returns the center exchange plus up to `turns_before` exchanges
        before it and `turns_after` exchanges after it (max 11 total).
        Each exchange is a user message + its assistant reply grouped
        together.

        >>> ADAPT the message query to your schema. <<<
        """
        center = await self.get_message(message_id)
        if not center:
            return None
        async with self._conn.execute(
            "SELECT rowid, * FROM messages WHERE conversation_id = ? "
            "AND role IN ('user','assistant') ORDER BY rowid ASC",
            (center["conversation_id"],),
        ) as cur:
            rows = await cur.fetchall()
        messages = [_row_to_dict(r) for r in rows if r is not None]
        exchanges = self._build_exchanges(messages)
        center_idx = -1
        for idx, ex in enumerate(exchanges):
            if message_id in set(ex.get("message_ids") or []):
                center_idx = idx
                break
        if center_idx < 0:
            return None
        start = max(0, center_idx - int(turns_before))
        end = min(len(exchanges), center_idx + int(turns_after) + 1)
        selected: list[dict[str, Any]] = []
        for idx, ex in enumerate(exchanges[start:end], start=start):
            ex2 = dict(ex)
            ex2["is_center"] = idx == center_idx
            selected.append(ex2)
        return {
            "center_message_id": message_id,
            "conversation_id": center["conversation_id"],
            "center_exchange": exchanges[center_idx],
            "exchanges": selected,
        }

    # ── Debug Log ────────────────────────────────────────────

    async def append_debug(
        self,
        conversation_id: str,
        message_id: str,
        trace: dict[str, Any],
        prompt_version: Optional[str] = None,
        retain_days: int = 7,
    ) -> None:
        """Write a compact debug trace and lazily prune old rows."""
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat(timespec="milliseconds")
        router = trace.get("router") or {}
        query_plan = trace.get("query_plan") or {}
        hits = []
        for item in trace.get("kept") or []:
            if not isinstance(item, dict):
                continue
            hits.append({
                "message_id": item.get("message_id"),
                "conversation_id": item.get("conversation_id"),
                "score": item.get("score"),
                "reason": item.get("reason"),
            })
        await self._conn.execute(
            "INSERT INTO raw_archive_debug_log"
            "(id, conversation_id, message_id, prompt_version, route, triggered, "
            "injected, skip_reason, trigger_type, trigger_reason, query, "
            "candidate_count, kept_count, hits, context_chars, created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                _new_id("radl_"),
                conversation_id,
                message_id,
                prompt_version,
                router.get("route") or trace.get("route") or "raw_archive",
                1 if trace.get("triggered") else 0,
                1 if trace.get("injected") else 0,
                trace.get("skip_reason"),
                router.get("trigger_type"),
                router.get("reason"),
                query_plan.get("query"),
                int(trace.get("candidate_count") or 0),
                int(trace.get("kept_count") or 0),
                json.dumps(hits, ensure_ascii=False),
                int(trace.get("context_chars") or 0),
                now,
            ),
        )
        cutoff = (now_dt - timedelta(days=retain_days)).isoformat(
            timespec="milliseconds"
        )
        await self._conn.execute(
            "DELETE FROM raw_archive_debug_log WHERE created_at < ?",
            (cutoff,),
        )
        await self._conn.commit()
