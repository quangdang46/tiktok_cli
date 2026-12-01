"""`tiktok music <id-or-url>` — sound metadata via /api/music/detail/."""

from __future__ import annotations

import typer

from tiktok_cli.commands._table import emit_json, user_error_exit
from tiktok_cli.core import social
from tiktok_cli.core.errors import UserError


def _render_music(record: dict) -> str:
    lines = [
        f"Title:    {record.get('title') or ''}",
        f"Artist:   {record.get('author') or ''}",
        f"Handle:   @{record.get('author_handle')}" if record.get("author_handle") else "",
        f"Album:    {record.get('album') or ''}",
        f"ID:       {record.get('id') or ''}",
    ]
    lines = [line for line in lines if line]
    if record.get("duration"):
        lines.append(f"Duration: {record['duration']}s")
    if record.get("play_count") is not None:
        lines.append(f"Plays:    {record['play_count']:,}")
    if record.get("video_count") is not None:
        lines.append(f"Videos:   {record['video_count']:,}")
    if record.get("url"):
        lines.append(f"URL:      {record['url']}")
    return "\n".join(lines)


def music(
    ref: str = typer.Argument(..., help="Music id or tiktok.com/music/... URL"),
    json_out: bool = typer.Option(False, "--json", help="Print raw JSON instead of text"),
) -> None:
    try:
        record = social.music_info(ref)
    except UserError as exc:
        user_error_exit(exc)
    if json_out:
        emit_json(record)
    else:
        print(_render_music(record))
