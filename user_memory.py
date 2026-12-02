"""Per-user individual memory for King XF AI.

Independent memory per Discord user (user_id). Persistent SQLite at MEMORY_DB.
Isolated per user; never mixed. Sensitive secrets are filtered. Bounded storage.
Does not touch ai_facts (server-level) or conversation_memory (chat log) tables.
"""

from __future__ import annotations

import asyncio
import logging
import re
import sqlite3
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from ai_tools import MEMORY_DB

logger = logging.getLogger("kingxf.user_memory")

MAX_USER_MEMORIES = 200          # cap per user
MAX_MEMORY_CHARS = 1000          # cap per entry
MAX_RECALL = 10                  # recall for retrieval

# requirement 12: never store secrets
SENSITIVE_RE = re.compile(
    r"""(?ix)
    \b(api[ _-]?key|access[ _-]?token|refresh[ _-]?token|secret[ _-]?key|
       secret[ _-]?token|bearer\s+\S+|password|senha|passwd|\bpin\b|\btoken\b|\bsecret\b|
       nvapi-[A-Za-z0-9_\-]{8,}|sk-[A-Za-z0-9]{16,}|xox[baprs]-[A-Za-z0-9-]+)\b
    """,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS user_memory (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    content TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'manual',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_user_memory_user ON user_memory(user_id, id);
"""


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(MEMORY_DB)
    conn.row_factory = sqlite3.Row
    return conn


def init_memory() -> None:
    with _connect() as conn:
        conn.executescript(SCHEMA)


def is_sensitive(text: str) -> bool:
    return bool(SENSITIVE_RE.search(text or ""))


def _prune(conn: sqlite3.Connection, user_id: int) -> None:
    conn.execute(
        """DELETE FROM user_memory WHERE user_id=? AND id NOT IN (
               SELECT id FROM user_memory WHERE user_id=? ORDER BY id DESC LIMIT ?)""",
        (user_id, user_id, MAX_USER_MEMORIES),
    )


def add_user_memory(user_id: int, content: str, source: str = "manual") -> Optional[int]:
    """Add a per-user memory. Returns id, or None if rejected (empty/sensitive/error)."""
    content = (content or "").strip()
    if not content:
        return None
    if is_sensitive(content):
        logger.info("user_memory: rejected sensitive content for user_id=%s", user_id)
        return None
    content = content[:MAX_MEMORY_CHARS]
    source = source[:16]
    try:
        init_memory()
        with _connect() as conn:
            cur = conn.execute(
                "INSERT INTO user_memory (user_id, content, source) VALUES (?,?,?)",
                (user_id, content, source),
            )
            _prune(conn, user_id)
            return int(cur.lastrowid)
    except sqlite3.Error as exc:
        logger.exception("user_memory add failed user_id=%s: %s", user_id, exc)
        return None


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-zà-ÿ0-9]+", (text or "").lower()) if len(w) > 2}


def get_user_memories(user_id: int, limit: int = MAX_RECALL, query: Optional[str] = None) -> list[str]:
    """Relevant memories for retrieval before responding (per-user only).

    If `query` is given, rank by keyword relevance then recency; otherwise most recent.
    """
    try:
        init_memory()
        with _connect() as conn:
            rows = conn.execute(
                "SELECT content FROM user_memory WHERE user_id=? ORDER BY id DESC",
                (user_id,),
            ).fetchall()
        contents = [r["content"] for r in rows]
        if query:
            q = _tokens(query)
            if q:
                scored = sorted(
                    enumerate(contents),
                    key=lambda pair: (
                        len(q & _tokens(pair[1])),
                        -pair[0],                      # recency tiebreak
                    ),
                    reverse=True,
                )
                ranked = [c for _, c in scored if q & _tokens(c)]
                # fall back to recent if nothing overlaps, but still cap
                ordered = ranked + [c for _, c in scored if not (q & _tokens(c))]
                return ordered[: int(limit)]
        return contents[: int(limit)]
    except sqlite3.Error as exc:
        logger.exception("user_memory get failed user_id=%s: %s", user_id, exc)
        return []


def list_user_memories(user_id: int, limit: int = MAX_USER_MEMORIES) -> list[sqlite3.Row]:
    try:
        init_memory()
        with _connect() as conn:
            return list(conn.execute(
                "SELECT id, content, source, created_at FROM user_memory WHERE user_id=? ORDER BY id DESC LIMIT ?",
                (user_id, int(limit)),
            ).fetchall())
    except sqlite3.Error as exc:
        logger.exception("user_memory list failed user_id=%s: %s", user_id, exc)
        return []


def delete_user_memory(user_id: int, memory_id: int) -> bool:
    """Delete own memory only (user_id + id match -> can't touch others)."""
    try:
        init_memory()
        with _connect() as conn:
            cur = conn.execute(
                "DELETE FROM user_memory WHERE user_id=? AND id=?",
                (user_id, int(memory_id)),
            )
        return cur.rowcount > 0
    except sqlite3.Error as exc:
        logger.exception("user_memory delete failed user_id=%s id=%s: %s", user_id, memory_id, exc)
        return False


def clear_user_memories(user_id: int) -> int:
    try:
        init_memory()
        with _connect() as conn:
            cur = conn.execute("DELETE FROM user_memory WHERE user_id=?", (user_id,))
        return cur.rowcount
    except sqlite3.Error as exc:
        logger.exception("user_memory clear failed user_id=%s: %s", user_id, exc)
        return 0


def user_memory_count(user_id: int) -> int:
    try:
        init_memory()
        with _connect() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM user_memory WHERE user_id=?", (user_id,)).fetchone()[0])
    except sqlite3.Error:
        return 0


class UserMemoryCog(commands.Cog):
    """Commands for a member to manage their own per-user memory."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        init_memory()

    @app_commands.command(name="memory-add", description="Save something to your private AI memory.")
    @app_commands.describe(text="What should the AI remember about you?")
    async def memory_add(self, interaction: discord.Interaction, text: app_commands.Range[str, 1, 1000]) -> None:
        if is_sensitive(text):
            await interaction.response.send_message(
                "I didn't save that. Don't share passwords, tokens, keys or sensitive secrets.", ephemeral=True)
            return
        mid = await asyncio.to_thread(add_user_memory, interaction.user.id, text, "manual")
        if mid is None:
            await interaction.response.send_message("Couldn't save that memory.", ephemeral=True)
        else:
            await interaction.response.send_message(f"Saved memory `#{mid}`.", ephemeral=True)

    @app_commands.command(name="memory-list", description="View your own AI memories.")
    async def memory_list(self, interaction: discord.Interaction) -> None:
        rows = await asyncio.to_thread(list_user_memories, interaction.user.id)
        embed = discord.Embed(title="Your AI memories", color=discord.Color.blurple())
        embed.description = (
            "\n".join(f"`#{r['id']}` {r['content'][:180]}" for r in rows) if rows
            else "No memories saved. Use `/memory-add`."
        )
        embed.set_footer(text=f"{len(rows)} memory item(s) · only you can see this")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="memory-view", description="View one of your own memories.")
    @app_commands.describe(memory_id="Memory ID from /memory-list")
    async def memory_view(self, interaction: discord.Interaction, memory_id: int) -> None:
        rows = await asyncio.to_thread(list_user_memories, interaction.user.id)
        match = next((r for r in rows if int(r["id"]) == memory_id), None)
        if match is None:
            await interaction.response.send_message("Memory not found.", ephemeral=True)
            return
        await interaction.response.send_message(f"`#{match['id']}` {match['content']}", ephemeral=True)

    @app_commands.command(name="memory-delete", description="Delete one of your own memories.")
    @app_commands.describe(memory_id="Memory ID from /memory-list")
    async def memory_delete(self, interaction: discord.Interaction, memory_id: int) -> None:
        ok = await asyncio.to_thread(delete_user_memory, interaction.user.id, memory_id)
        await interaction.response.send_message("Deleted." if ok else "Memory not found.", ephemeral=True)

    @app_commands.command(name="memory-clear", description="Delete ALL of your own AI memories.")
    async def memory_clear(self, interaction: discord.Interaction) -> None:
        n = await asyncio.to_thread(clear_user_memories, interaction.user.id)
        await interaction.response.send_message(f"Cleared {n} memory item(s).", ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(UserMemoryCog(bot))
