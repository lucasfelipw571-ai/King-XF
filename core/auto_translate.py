"""Global auto-translation for public bot messages.

- Ephemeral/private messages are kept as-is (PT/admin UI).
- Public messages are translated to the guild's selected language.
"""

from __future__ import annotations

import asyncio
import json
import re
import urllib.parse
import urllib.request
from typing import Any

import discord

from core.i18n import language_for

_CACHE: dict[tuple[str, str], str] = {}
_CACHE_MAX = 4000
_SKIP_LANGS = {"pt-BR", "pt-PT"}  # source content is mostly PT; no-op for PT targets
_CODE_FENCE_RE = re.compile(r"```[\s\S]*?```")
_INLINE_CODE_RE = re.compile(r"`[^`]+`")
_URL_RE = re.compile(r"https?://\S+")
_MENTION_RE = re.compile(r"<[@#&][^>]+>|<a?:\w+:\d+>|:[a-zA-Z0-9_]+:|t:\d+:[A-Za-z]?")
_TOKEN_RE = re.compile(
    r"(```[\s\S]*?```|`[^`]+`|https?://\S+|<[@#&][^>]+>|<a?:\w+:\d+>|:[a-zA-Z0-9_]+:|\{[^{}\n]+\})"
)


def _cache_get(key: tuple[str, str]) -> str | None:
    return _CACHE.get(key)


def _cache_set(key: tuple[str, str], value: str) -> None:
    if len(_CACHE) >= _CACHE_MAX:
        # drop oldest-ish chunk
        for old_key in list(_CACHE.keys())[:500]:
            _CACHE.pop(old_key, None)
    _CACHE[key] = value


def _chunk_text(text: str, limit: int = 3500) -> list[str]:
    if len(text) <= limit:
        return [text]
    parts: list[str] = []
    buf = ""
    for line in text.split("\n"):
        candidate = (buf + "\n" + line) if buf else line
        if len(candidate) > limit and buf:
            parts.append(buf)
            buf = line
        elif len(candidate) > limit:
            for i in range(0, len(line), limit):
                parts.append(line[i:i + limit])
            buf = ""
        else:
            buf = candidate
    if buf:
        parts.append(buf)
    return parts or [text[:limit]]


def _translate_raw(text: str, target: str) -> str:
    if not text or not text.strip():
        return text
    key = (target, text)
    cached = _cache_get(key)
    if cached is not None:
        return cached

    translated_parts: list[str] = []
    for chunk in _chunk_text(text):
        params = urllib.parse.urlencode(
            {
                "client": "gtx",
                "sl": "auto",
                "tl": target,
                "dt": "t",
                "q": chunk,
            }
        )
        url = "https://translate.googleapis.com/translate_a/single?" + params
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        translated_parts.append("".join(part[0] for part in data[0] if part and part[0]))
    result = "".join(translated_parts)
    _cache_set(key, result)
    return result


def _protect_and_translate(text: str, target: str) -> str:
    if not text or not text.strip():
        return text
    if target in _SKIP_LANGS:
        return text
    key = (target, text)
    cached = _cache_get(key)
    if cached is not None:
        return cached

    tokens: list[str] = []

    def repl(match: re.Match[str]) -> str:
        tokens.append(match.group(0))
        return f"[[[{len(tokens)-1}]]]"

    protected = _TOKEN_RE.sub(repl, text)
    try:
        translated = _translate_raw(protected, target)
    except Exception:
        return text

    for i, token in enumerate(tokens):
        translated = translated.replace(f"[[[{i}]]]", token)
        translated = translated.replace(f"[[[ {i} ]]]", token)
    _cache_set(key, translated)
    return translated


async def translate_text(text: str | None, target: str) -> str | None:
    if text is None:
        return None
    if not text.strip() or target in _SKIP_LANGS:
        return text
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, _protect_and_translate, text, target)


async def translate_embed(embed: discord.Embed | None, target: str) -> discord.Embed | None:
    if embed is None or target in _SKIP_LANGS:
        return embed
    e = embed.copy()
    if e.title:
        e.title = await translate_text(e.title, target)
    if e.description:
        e.description = await translate_text(e.description, target)
    if e.footer and e.footer.text:
        e.set_footer(text=await translate_text(e.footer.text, target) or e.footer.text, icon_url=e.footer.icon_url)
    if e.author and e.author.name:
        e.set_author(name=await translate_text(e.author.name, target) or e.author.name, url=e.author.url, icon_url=e.author.icon_url)
    for i, field in enumerate(list(e.fields)):
        name = await translate_text(field.name, target) or field.name
        value = await translate_text(field.value, target) or field.value
        e.set_field_at(i, name=name, value=value, inline=field.inline)
    return e


async def translate_embeds(embeds: list[discord.Embed] | None, target: str) -> list[discord.Embed] | None:
    if not embeds or target in _SKIP_LANGS:
        return embeds
    return [await translate_embed(e, target) or e for e in embeds]


def _guild_id_from_channel(channel: Any) -> int | None:
    guild = getattr(channel, "guild", None)
    gid = getattr(guild, "id", None)
    if gid:
        return gid
    # PartialMessageable / some webhook channels don't carry .guild
    return getattr(channel, "guild_id", None)


def _target_for_guild(guild_id: int | None) -> str | None:
    if not guild_id:
        return None
    lang = language_for(guild_id)
    if not lang or lang in _SKIP_LANGS:
        return None
    # map our codes to google translate codes
    mapping = {
        "pt-BR": "pt",
        "pt-PT": "pt",
        "es-419": "es",
        "zh-CN": "zh-CN",
        "zh-TW": "zh-TW",
        "he": "iw",
        "fil": "tl",
    }
    return mapping.get(lang, lang)


async def translate_send_kwargs(kwargs: dict[str, Any], *, guild_id: int | None, ephemeral: bool = False) -> dict[str, Any]:
    if ephemeral:
        return kwargs
    target = _target_for_guild(guild_id)
    if not target:
        return kwargs
    out = dict(kwargs)
    if isinstance(out.get("content"), str):
        out["content"] = await translate_text(out["content"], target)
    if isinstance(out.get("embed"), discord.Embed):
        out["embed"] = await translate_embed(out["embed"], target)
    if isinstance(out.get("embeds"), list):
        out["embeds"] = await translate_embeds(out["embeds"], target)
    return out


_installed = False


def install() -> None:
    global _installed
    if _installed:
        return
    _installed = True

    original_send = discord.abc.Messageable.send
    original_edit = discord.Message.edit
    original_response_send = discord.InteractionResponse.send_message
    original_response_edit = discord.InteractionResponse.edit_message
    original_followup_send = discord.Webhook.send

    async def patched_send(self, content=None, **kwargs):
        ephemeral = bool(kwargs.get("ephemeral", False))
        guild_id = _guild_id_from_channel(self)
        kwargs["content"] = content
        new_kwargs = await translate_send_kwargs(kwargs, guild_id=guild_id, ephemeral=ephemeral)
        content = new_kwargs.pop("content", None)
        return await original_send(self, content, **new_kwargs)

    async def patched_edit(self, **kwargs):
        guild_id = _guild_id_from_channel(getattr(self, "channel", None))
        # Public message edits should follow guild language.
        new_kwargs = await translate_send_kwargs(kwargs, guild_id=guild_id, ephemeral=False)
        return await original_edit(self, **new_kwargs)

    async def patched_response_send(self, content=None, **kwargs):
        ephemeral = bool(kwargs.get("ephemeral", False))
        interaction = getattr(self, "_parent", None)
        guild_id = getattr(interaction, "guild_id", None)
        kwargs["content"] = content
        new_kwargs = await translate_send_kwargs(kwargs, guild_id=guild_id, ephemeral=ephemeral)
        content = new_kwargs.pop("content", None)
        return await original_response_send(self, content, **new_kwargs)

    async def patched_response_edit(self, **kwargs):
        interaction = getattr(self, "_parent", None)
        guild_id = getattr(interaction, "guild_id", None)
        # Edits via interaction.response are commonly ephemeral dashboard updates; keep PT.
        message = getattr(interaction, "message", None)
        ephemeral = bool(getattr(getattr(message, "flags", None), "ephemeral", False))
        # If it's an ephemeral message or we can't prove it's public, do not translate.
        if message is None or ephemeral:
            return await original_response_edit(self, **kwargs)
        new_kwargs = await translate_send_kwargs(kwargs, guild_id=guild_id, ephemeral=False)
        return await original_response_edit(self, **new_kwargs)

    async def patched_followup_send(self, content=None, **kwargs):
        ephemeral = bool(kwargs.get("ephemeral", False))
        guild_id = getattr(self, "guild_id", None)
        if not guild_id:
            guild = getattr(self, "guild", None) or getattr(self, "source_guild", None)
            guild_id = getattr(guild, "id", None)
        if not guild_id:
            channel = getattr(self, "channel", None)
            if channel is not None:
                guild_id = _guild_id_from_channel(channel)
        kwargs["content"] = content
        new_kwargs = await translate_send_kwargs(kwargs, guild_id=guild_id, ephemeral=ephemeral)
        content = new_kwargs.pop("content", None)
        return await original_followup_send(self, content, **new_kwargs)

    discord.abc.Messageable.send = patched_send
    discord.Message.edit = patched_edit
    discord.InteractionResponse.send_message = patched_response_send
    discord.InteractionResponse.edit_message = patched_response_edit
    discord.Webhook.send = patched_followup_send
