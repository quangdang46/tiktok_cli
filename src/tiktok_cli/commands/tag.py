"""`tiktok tag <tag>` — hashtag metadata, and `--videos` for its posts."""

from __future__ import annotations

import typer

from tiktok_cli.commands._table import (
    emit_json,
    emit_records,
    render_tag,
    user_error_exit,
)
from tiktok_cli.core import social
from tiktok_cli.core.discovery import tag_info
from tiktok_cli.core.errors import UserError


def tag(
    name: str = typer.Argument(..., help="#tag, bare tag, or tiktok.com/tag/ URL"),
    videos: bool = typer.Option(
        False, "--videos", help="List videos under the hashtag instead of metadata"
    ),
    limit: int = typer.Option(30, "-n", "--limit", help="Max videos (with --videos)"),
    json_out: bool = typer.Option(False, "--json", help="Print raw JSON instead of a table"),
) -> None:
    if videos:
        try:
            records = social.challenge_videos(name, limit=limit)
        except UserError as exc:
            user_error_exit(exc)
        emit_records(records, as_json=json_out)
        return
    try:
        record = tag_info(name)
    except UserError as exc:
        user_error_exit(exc)
    if json_out:
        emit_json(record)
    else:
        print(render_tag(record))
