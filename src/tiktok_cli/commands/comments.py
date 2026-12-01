"""`tiktok comments` / `tiktok replies` — native signed /api/comment/list/."""

from __future__ import annotations

import typer

from tiktok_cli.commands._table import (
    emit_json,
    render_comment_table,
    render_comment_tree,
    user_error_exit,
)
from tiktok_cli.core import social
from tiktok_cli.core.errors import UserError


def comments(
    video: str = typer.Argument(..., help="Video URL or numeric id"),
    limit: int = typer.Option(50, "-n", "--limit", help="Max comments"),
    replies: bool = typer.Option(
        False, "--replies", help="Expand every thread inline (one level of replies)"
    ),
    tree: bool = typer.Option(
        False, "--tree", help="Render as an indented tree (implies --replies)"
    ),
    json_out: bool = typer.Option(False, "--json", help="Print raw JSON instead"),
) -> None:
    try:
        records = social.video_comments(video, limit=limit, replies=replies or tree)
    except UserError as exc:
        user_error_exit(exc)
    if json_out:
        emit_json(records)
    elif tree:
        print(render_comment_tree(records))
    else:
        print(render_comment_table(records))


def replies(
    video: str = typer.Argument(..., help="Video URL or numeric id"),
    comment_id: str = typer.Argument(..., help="Parent comment id"),
    limit: int = typer.Option(50, "-n", "--limit", help="Max replies"),
    json_out: bool = typer.Option(False, "--json", help="Print raw JSON instead"),
) -> None:
    try:
        records = social.comment_replies(video, comment_id, limit=limit)
    except UserError as exc:
        user_error_exit(exc)
    if json_out:
        emit_json(records)
    else:
        print(render_comment_table(records))
