"""Main parse pipeline for captured channel messages."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from mudae.channel_cache import remember_settings
from mudae.commands import ResolvedCommand, normalize_command, resolve_command
from mudae.parsers.bonus import parse_bonus
from mudae.parsers.classify import classify_message
from mudae.parsers.embed import is_character_embed, parse_character_embed, parse_ownership_update
from mudae.parsers.force_divorce import parse_force_divorce
from mudae.parsers.harem import parse_harem
from mudae.parsers.kakeraloot import parse_kakeraloot
from mudae.parsers.claim_interval import parse_claim_interval
from mudae.parsers.kakera import parse_kakera_claim
from mudae.parsers.claim import is_marriage_claim, parse_claim
from mudae.parsers.marriage import parse_marriage
from mudae.parsers.settings import parse_settings
from mudae.parsers.shop import parse_shop, parse_shop_snapshot
from mudae.parsers.sphere import is_sphere_click_message, parse_sphere_click
from mudae.parsers.wishlist import parse_wishlist_result, parse_wishlist_text_result
from mudae.parsers.disablelist import parse_disablelist
from mudae.parsers.antidisablelist import parse_antidisablelist
from mudae.parsers.list_prompts import is_list_prompt, parse_list_prompt
from mudae.parsers.transfers import is_transfer_message, parse_transfer
from mudae.parsers.serverdisablelist import parse_serverdisablelist
from mudae.parsers.roll_limit import is_roll_limit_message, parse_roll_limit
from mudae.parsers.roll import parse_roll, parse_roll_ownership
from mudae.parsers.maintenance import is_maintenance_message, parse_maintenance
from mudae.parsers.minigame import parse_minigame_board
from mudae.parsers.minigame_exhausted import (
    is_minigame_exhausted_message,
    parse_minigame_exhausted,
)
from mudae.parsers.ohu import parse_ohu
from mudae.parsers.ohu8 import parse_ohu8
from mudae.parsers.invest import invest_kind, parse_invest
from mudae.parsers.limroul import parse_limroul
from mudae.parsers.ov import parse_ov
from mudae.parsers.dk import parse_dk
from mudae.parsers.reaction_power import parse_kakera_react_denied, parse_ku
from mudae.parsers.tu import parse_tu
from mudae.parsers.us import parse_us
from mudae.parsers.p_daily import parse_daily, parse_p
from mudae.types import MessageKind, MudaeMessageSnapshot, ParseResult

_COMMAND_PARSERS: dict[str, Callable[[str], ParseResult]] = {
    "tu": parse_tu,
    "ku": parse_ku,
    "settings": parse_settings,
    "ov": parse_ov,
    "limroul": parse_limroul,
    "us": parse_us,
    "ohu": parse_ohu,
    "ohu8": parse_ohu8,
    "p": parse_p,
    "daily": parse_daily,
    "kakeraloot": parse_kakeraloot,
}
_KNOWN_PARSERS = frozenset(
    {
        *_COMMAND_PARSERS.keys(),
        "bonus",
        "roll",
        "shop",
        "wishlist",
        "harem",
        "disablelist",
        "antidisablelist",
        "serverdisablelist",
    }
)

# GUI kind column — human-readable names for non-command message types.
_KIND_DISPLAY: dict[MessageKind, str] = {
    MessageKind.KAKERA_CLAIM: "kakera claim",
    MessageKind.DK_CLAIM: "daily kakera ($dk)",
    MessageKind.KAKERA_REACT_DENIED: "kakera react denied",
    MessageKind.SPHERE_CLICK: "sphere click",
    MessageKind.CLAIM: "claim",
    MessageKind.CLAIM_INTERVAL: "claim interval",
    MessageKind.ROLL_LIMIT: "roll limit",
    MessageKind.MINIGAME_EXHAUSTED: "minigame exhausted",
    MessageKind.MINIGAME_BOARD: "minigame board",
    MessageKind.MAINTENANCE: "maintenance",
    MessageKind.ROLL_OWNERSHIP: "roll ownership",
    MessageKind.OWNERSHIP_UPDATE: "ownership update",
    MessageKind.OV: "$ov",
    MessageKind.LIMROUL: "$limroul",
    MessageKind.KAKERA_BADGES: "$k",
    MessageKind.KAKERA_TOWER: "$kt",
    MessageKind.LOOT_PROFILE: "$lk",
    MessageKind.SHOP: "$shop",
    MessageKind.WISHLIST: "$wl",
    MessageKind.DISABLELIST: "$dl",
    MessageKind.ANTIDISABLELIST: "$adl",
    MessageKind.SERVERDISABLELIST: "$sdl",
    MessageKind.LIST_PROMPT: "list confirm",
    MessageKind.P: "$p",
    MessageKind.DAILY: "$daily",
    MessageKind.KAKERALOOT_PROMPT: "$kl confirm",
    MessageKind.KAKERALOOT_RESULT: "$kl",
    MessageKind.TRANSFER_PROMPT: "transfer confirm",
    MessageKind.TRANSFER_RESULT: "transfer",
}


def _store_settings_cache(snapshot: MudaeMessageSnapshot, result: ParseResult) -> None:
    if result.fields.get("setrolls") is not None:
        remember_settings(snapshot.channel_id, result.fields)


def _run_command_parser(
    parser_id: str,
    content: str,
    *,
    snapshot: MudaeMessageSnapshot | None = None,
    part: int = 1,
    parts: int = 1,
    channel_id: int | None = None,
) -> ParseResult:
    if parser_id == "roll":
        if snapshot is None:
            raise ValueError("roll parser requires message snapshot")
        if part == 2:
            return parse_roll_ownership(snapshot)
        return parse_roll(snapshot, part=part, parts=parts)
    if parser_id == "bonus":
        return parse_bonus(
            content,
            part=part,
            parts=parts,
            channel_id=channel_id,
        )
    if parser_id == "shop":
        if snapshot is not None:
            return parse_shop_snapshot(snapshot)
        return parse_shop(content)
    if parser_id == "wishlist":
        if snapshot is not None:
            return parse_wishlist_result(snapshot)
        return parse_wishlist_text_result(content)
    if parser_id in {"disablelist", "antidisablelist", "serverdisablelist"}:
        # Embed-only replies, like the harem: the visible text is the page.
        text = content
        if snapshot is not None:
            from mudae.parsers.classify import snapshot_text

            text = snapshot_text(snapshot)
        if parser_id == "disablelist":
            return parse_disablelist(text)
        if parser_id == "serverdisablelist":
            return parse_serverdisablelist(text)
        return parse_antidisablelist(text)
    if parser_id == "harem":
        # The listing lives entirely in the embed, so the plain content is
        # empty and the visible text is the only thing worth parsing.
        if snapshot is not None:
            from mudae.parsers.classify import snapshot_text

            return parse_harem(snapshot_text(snapshot))
        return parse_harem(content)
    if parser_id in {"p", "daily"}:
        text = content
        if snapshot is not None:
            from mudae.parsers.classify import snapshot_text

            visible = snapshot_text(snapshot)
            if visible:
                text = visible
        parser = _COMMAND_PARSERS[parser_id]
        return parser(text)
    parser = _COMMAND_PARSERS.get(parser_id)
    if parser is None:
        raise KeyError(parser_id)
    return parser(content)


def _parse_buttons(snapshot: MudaeMessageSnapshot, kind: MessageKind) -> ParseResult:
    labels = [btn.get("label") or btn.get("emoji") or "?" for btn in snapshot.buttons]
    summary = f"{kind.value.replace('_', ' ').title()} · {', '.join(labels) or 'buttons'}"
    return ParseResult(
        kind=kind,
        summary=summary,
        fields={"buttons": snapshot.buttons},
        warnings=[],
    )


def parse_channel_message(snapshot: MudaeMessageSnapshot) -> ParseResult:
    preview = (snapshot.content or "").strip()
    if not preview and snapshot.embeds:
        preview = snapshot.embeds[0].get("author") or snapshot.embeds[0].get("title") or "(embed)"
    if len(preview) > 80:
        preview = preview[:77] + "..."
    summary = f"{snapshot.author_name}: {preview or '(empty)'}"
    return ParseResult(
        kind=MessageKind.CHANNEL,
        summary=summary,
        fields={
            "author_id": snapshot.author_id,
            "author_name": snapshot.author_name,
            "content": snapshot.content,
            "embed_count": len(snapshot.embeds),
            "button_count": len(snapshot.buttons),
        },
        warnings=[],
    )


def parse_mudae_message(
    snapshot: MudaeMessageSnapshot,
    *,
    reply_to_command: str | None = None,
    reply_part: int = 1,
    reply_parts: int = 1,
) -> ParseResult:
    content = snapshot.content or ""
    # Before anything that pairs the reply with the command that was sent:
    # while Mudae is rebooting this one text answers every command, so pairing
    # it with ``$tu`` would run ``parse_tu`` on it and yield a blank but
    # otherwise valid sheet.
    if is_maintenance_message(content):
        return parse_maintenance(content)
    # The kakera investor's sheets: embeds full of bold names, which the claim
    # heuristics below would take ($k read as a claim).
    from mudae.message_text import snapshot_visible_text

    if invest_kind(snapshot_visible_text(snapshot)) is not None:
        return parse_invest(snapshot_visible_text(snapshot))
    if is_roll_limit_message(content):
        return parse_roll_limit(content)
    if is_minigame_exhausted_message(content):
        return parse_minigame_exhausted(content)

    # A list clear / starwish-limit question answers the command just sent
    # (`$eall`, `$sw …`), so pairing would hand it to that command's parser —
    # `$sw` is not a list parser, and the question must be seen as one.
    if is_list_prompt(snapshot_visible_text(snapshot)):
        return parse_list_prompt(snapshot_visible_text(snapshot))
    # Same for $give / $givek / $givesp: the question and the result answer
    # a command no parser covers, and must never fall to the claim heuristics.
    if is_transfer_message(snapshot.content):
        return parse_transfer(snapshot.content)

    # "X and Y are now married" answers a click, never a command. Paired with
    # the alt's own ``$wa`` it became a plain command response, so the claim was
    # never seen and the character never given to the main (2026-12-26).
    if is_marriage_claim(content):
        return parse_marriage(content)

    from mudae.parsers.classify import snapshot_is_kakera_claim, snapshot_text

    visible = snapshot_text(snapshot)
    # Chaos kakera claims can include "rolls stacked" (kakeraloot) and must not
    # be treated as a bare ``$us`` reply.
    if snapshot_is_kakera_claim(snapshot):
        return parse_kakera_claim(visible)
    # Dark/light roll buttons print two sphere emojis on adjacent lines
    # (``spD turns into spW`` then the payout). That matches the $p grid
    # heuristic, so take sphere clicks before command detection.
    if is_sphere_click_message(visible):
        return parse_sphere_click(visible)

    resolved = resolve_command(
        reply_to_command,
        snapshot.content,
        known_parsers=_KNOWN_PARSERS,
        snapshot=snapshot,
    )
    if resolved is not None:
        resolved = replace(resolved, part=reply_part, parts=reply_parts)
    if resolved is not None and resolved.parser in _KNOWN_PARSERS:
        # Two custom emojis in a roll embed match the $p grid heuristic.
        steal_p_daily = (
            resolved.user_input is None
            and resolved.parser in {"p", "daily"}
            and snapshot.embeds
            and is_character_embed(snapshot.embeds[0])
        )
        if not steal_p_daily:
            return _parse_command_response(snapshot, resolved)

    kind = classify_message(snapshot)

    if kind == MessageKind.BONUS:
        return parse_bonus(
            snapshot.content,
            part=reply_part,
            parts=max(reply_parts, 2),
            channel_id=snapshot.channel_id,
        )
    if kind == MessageKind.SHOP:
        return parse_shop_snapshot(snapshot)
    if kind == MessageKind.WISHLIST:
        return parse_wishlist_result(snapshot)
    if kind == MessageKind.LIST_PROMPT:
        return parse_list_prompt(visible or snapshot.content)
    if kind == MessageKind.SERVERDISABLELIST:
        return parse_serverdisablelist(visible or snapshot.content)
    if kind == MessageKind.DISABLELIST:
        return parse_disablelist(visible or snapshot.content)
    if kind == MessageKind.ANTIDISABLELIST:
        return parse_antidisablelist(visible or snapshot.content)
    if kind == MessageKind.HAREM:
        return parse_harem(visible or snapshot.content)
    if kind in {MessageKind.FORCE_DIVORCE_PROMPT, MessageKind.FORCE_DIVORCE_RESULT}:
        return parse_force_divorce(snapshot.content)
    if kind in {MessageKind.KAKERALOOT_PROMPT, MessageKind.KAKERALOOT_RESULT}:
        return parse_kakeraloot(visible or snapshot.content)
    if kind == MessageKind.SETTINGS:
        result = parse_settings(snapshot.content)
        _store_settings_cache(snapshot, result)
        return result
    if kind == MessageKind.OV:
        return parse_ov(snapshot.content)
    if kind == MessageKind.LIMROUL:
        return parse_limroul(snapshot.content)
    if kind == MessageKind.TU:
        return parse_tu(snapshot.content)
    if kind == MessageKind.P:
        from mudae.parsers.classify import snapshot_text

        return parse_p(snapshot_text(snapshot))
    if kind == MessageKind.DAILY:
        from mudae.parsers.classify import snapshot_text

        return parse_daily(snapshot_text(snapshot))
    if kind == MessageKind.KAKERA_REACT_DENIED:
        return parse_kakera_react_denied(snapshot.content)
    if kind == MessageKind.DK_CLAIM:
        return parse_dk(snapshot.content)
    if kind == MessageKind.KAKERA_CLAIM:
        return parse_kakera_claim(snapshot.content)
    if kind == MessageKind.SPHERE_CLICK:
        return parse_sphere_click(visible or snapshot.content)
    if kind == MessageKind.MARRIAGE:
        return parse_marriage(snapshot.content)
    if kind == MessageKind.CLAIM:
        return parse_claim(snapshot.content)
    if kind == MessageKind.ROLL_OWNERSHIP:
        return parse_roll_ownership(snapshot)
    if kind == MessageKind.CLAIM_INTERVAL:
        return parse_claim_interval(snapshot.content)
    if kind == MessageKind.ROLL_LIMIT:
        return parse_roll_limit(snapshot.content)
    if kind == MessageKind.MINIGAME_EXHAUSTED:
        return parse_minigame_exhausted(snapshot.content)
    if kind == MessageKind.MINIGAME_BOARD:
        return parse_minigame_board(snapshot)
    if kind == MessageKind.MAINTENANCE:
        return parse_maintenance(snapshot.content)
    if kind == MessageKind.OWNERSHIP_UPDATE:
        return parse_ownership_update(snapshot)
    if kind == MessageKind.CHARACTER_EMBED and snapshot.embeds:
        return parse_character_embed(snapshot)
    if kind in {MessageKind.KAKERA_BUTTONS, MessageKind.CLAIM_BUTTONS}:
        if snapshot.embeds and is_character_embed(snapshot.embeds[0]):
            embed_result = parse_character_embed(snapshot)
            return ParseResult(
                kind=kind,
                summary=embed_result.summary,
                fields=embed_result.fields,
                warnings=embed_result.warnings,
            )
        return _parse_buttons(snapshot, kind)

    # User sent a $command we do not parse yet, but have no content match.
    if resolved is not None:
        return _parse_command_response(snapshot, resolved)

    warnings = []
    if snapshot.content:
        warnings.append("Plain text present but message type unknown")
    if snapshot.embeds:
        warnings.append("Embed present but not classified as character roll")
    return ParseResult(
        kind=MessageKind.UNKNOWN,
        summary="Unknown Mudae message",
        fields={
            "content": snapshot.content,
            "embed_count": len(snapshot.embeds),
            "button_count": len(snapshot.buttons),
        },
        warnings=warnings,
    )


def _parse_command_response(
    snapshot: MudaeMessageSnapshot,
    resolved: ResolvedCommand,
) -> ParseResult:
    label = resolved.response_label
    parser_id = resolved.parser or ""

    if parser_id in _KNOWN_PARSERS:
        result = _run_command_parser(
            parser_id,
            snapshot.content,
            snapshot=snapshot,
            part=resolved.part,
            parts=resolved.parts,
            channel_id=snapshot.channel_id,
        )
        if parser_id == "settings":
            _store_settings_cache(snapshot, result)
    else:
        kind = classify_message(snapshot)
        if kind == MessageKind.BONUS:
            result = parse_bonus(
                snapshot.content,
                part=resolved.part,
                parts=resolved.parts,
                channel_id=snapshot.channel_id,
            )
        elif kind == MessageKind.SHOP:
            result = parse_shop_snapshot(snapshot)
        elif kind == MessageKind.OV:
            result = parse_ov(snapshot.content)
        elif kind == MessageKind.LIMROUL:
            result = parse_limroul(snapshot.content)
        elif kind == MessageKind.SETTINGS:
            result = parse_settings(snapshot.content)
            _store_settings_cache(snapshot, result)
        elif kind == MessageKind.TU:
            result = parse_tu(snapshot.content)
        elif kind == MessageKind.P:
            from mudae.parsers.classify import snapshot_text

            result = parse_p(snapshot_text(snapshot))
        elif kind == MessageKind.DAILY:
            from mudae.parsers.classify import snapshot_text

            result = parse_daily(snapshot_text(snapshot))
        elif kind == MessageKind.KAKERA_CLAIM:
            result = parse_kakera_claim(snapshot.content)
        elif kind == MessageKind.SPHERE_CLICK:
            from mudae.parsers.classify import snapshot_text as _visible

            result = parse_sphere_click(_visible(snapshot) or snapshot.content)
        elif kind == MessageKind.MARRIAGE:
            result = parse_marriage(snapshot.content)
        elif kind == MessageKind.CLAIM:
            result = parse_claim(snapshot.content)
        elif kind == MessageKind.MINIGAME_BOARD:
            result = parse_minigame_board(snapshot)
        elif kind == MessageKind.ROLL_OWNERSHIP:
            result = parse_roll_ownership(snapshot)
        elif kind == MessageKind.CLAIM_INTERVAL:
            result = parse_claim_interval(snapshot.content)
        elif kind in {MessageKind.CHARACTER_EMBED, MessageKind.KAKERA_BUTTONS, MessageKind.CLAIM_BUTTONS}:
            result = parse_roll(snapshot)
        else:
            result = ParseResult(
                kind=MessageKind.UNKNOWN,
                summary="Unknown Mudae message",
                fields={"content": snapshot.content},
                warnings=["No parser for this command yet"],
            )

    fields = dict(result.fields)
    fields["command"] = resolved.display
    fields["response_label"] = label
    if resolved.parts > 1:
        fields["part"] = resolved.part
        fields["parts"] = resolved.parts
    if resolved.parser and resolved.parser != resolved.display:
        fields["parser_command"] = resolved.parser
    if resolved.detected and resolved.detected != resolved.display:
        fields["detected_command"] = resolved.detected
    if resolved.user_input and normalize_command(resolved.user_input) != resolved.user_input:
        fields["command_alias"] = resolved.user_input

    inner = result.summary
    display_prefix = f"${resolved.display}"
    parser_prefix = f"${resolved.parser}" if resolved.parser else None

    if inner.startswith(display_prefix):
        tail = inner[len(display_prefix) :].lstrip(" ·")
        summary = f"{label} · {tail}" if tail else label
    elif parser_prefix and inner.startswith(parser_prefix):
        tail = inner[len(parser_prefix) :].lstrip(" ·")
        summary = f"{label} · {tail}" if tail else label
    elif inner.startswith("$"):
        summary = inner
    else:
        summary = f"{label} · {inner}"

    warnings = list(result.warnings)
    if resolved.user_input and resolved.detected and resolved.parser == resolved.detected:
        if normalize_command(resolved.user_input) != resolved.detected:
            warnings.append(
                f"Typed ${resolved.user_input} but response matches ${resolved.detected}"
            )

    return ParseResult(
        kind=MessageKind.COMMAND_RESPONSE,
        summary=summary,
        fields=fields,
        warnings=warnings,
    )


def parse_message(
    snapshot: MudaeMessageSnapshot,
    *,
    reply_to_command: str | None = None,
    reply_part: int = 1,
    reply_parts: int = 1,
) -> ParseResult:
    from mudae.command_context import extract_command

    if not snapshot.is_mudae:
        command = extract_command(snapshot.content)
        if command:
            canonical = normalize_command(command)
            fields: dict[str, Any] = {"command": command, "content": snapshot.content}
            if canonical != command:
                fields["parser_command"] = canonical
            return ParseResult(
                kind=MessageKind.COMMAND,
                summary=f"${command}",
                fields=fields,
                warnings=[],
            )
        return parse_channel_message(snapshot)

    return parse_mudae_message(
        snapshot,
        reply_to_command=reply_to_command,
        reply_part=reply_part,
        reply_parts=reply_parts,
    )


def format_entry_for_gui(
    snapshot: MudaeMessageSnapshot,
    parsed: ParseResult,
) -> dict[str, Any]:
    author_tag = "Mudae" if snapshot.is_mudae else snapshot.author_name
    kind_display = (
        parsed.fields.get("response_label")
        or _KIND_DISPLAY.get(parsed.kind)
        or parsed.kind.value
    )
    return {
        "id": str(snapshot.message_id),
        "time": snapshot.created_at,
        "channel": snapshot.channel_name,
        "author": author_tag,
        "kind": kind_display,
        "summary": parsed.summary,
        "edited": snapshot.edited,
        "rawContent": snapshot.content or "(no plain text)",
        "rawEmbeds": json.dumps(snapshot.embeds, indent=2) if snapshot.embeds else "(none)",
        "rawButtons": json.dumps(snapshot.buttons, indent=2) if snapshot.buttons else "(none)",
        "rawComponents": (
            json.dumps(snapshot.components, indent=2) if snapshot.components else "(none)"
        ),
        "parsedFields": json.dumps(parsed.fields, indent=2, default=str),
        "warnings": "\n".join(parsed.warnings) if parsed.warnings else "(none)",
    }
