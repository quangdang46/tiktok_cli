"""Social-graph commands: reposts, stories, followers, following, highlights.

All ride TikTok's ``/api/*`` plane via ``core.social`` — no login, no yt-dlp.
Requests are sealed with X-Dynosaur/X-Gnarly signatures, so the gated
endpoints (followers/following included) answer like the web app's own calls.
"""

from __future__ import annotations

from collections.abc import Callable

import typer

from tiktok_cli.commands._table import (
    emit_json,
    render_collection_table,
    render_user_table,
    render_video_table,
    user_error_exit,
)
from tiktok_cli.core import social
from tiktok_cli.core.errors import UserError

_LIMIT = typer.Option(30, "-n", "--limit", help="Max items")
_JSON = typer.Option(False, "--json", help="Print raw JSON instead of a table")
_HANDLE = typer.Argument(..., help="@handle, bare handle, or profile URL")


def _run(
    fn: Callable[..., list[dict]],
    handle: str,
    limit: int,
    json_out: bool,
    render: Callable[[list[dict]], str],
) -> None:
    try:
        records = fn(handle, limit=limit)
    except UserError as exc:
        user_error_exit(exc)
    if json_out:
        emit_json(records)
    else:
        print(render(records))


def reposts(
    handle: str = _HANDLE,
    limit: int = _LIMIT,
    json_out: bool = _JSON,
) -> None:
    """Videos a user has reposted."""
    _run(social.user_reposts, handle, limit, json_out, render_video_table)


def stories(
    handle: str = _HANDLE,
    limit: int = _LIMIT,
    json_out: bool = _JSON,
) -> None:
    """A user's active stories (expire after ~24h)."""
    _run(social.user_stories, handle, limit, json_out, render_video_table)


def followers(
    handle: str = _HANDLE,
    limit: int = _LIMIT,
    json_out: bool = _JSON,
) -> None:
    """A user's followers."""
    _run(social.user_followers, handle, limit, json_out, render_user_table)


def following(
    handle: str = _HANDLE,
    limit: int = _LIMIT,
    json_out: bool = _JSON,
) -> None:
    """A user's following list."""
    _run(social.user_following, handle, limit, json_out, render_user_table)


def highlights(
    handle: str = _HANDLE,
    limit: int = _LIMIT,
    json_out: bool = _JSON,
) -> None:
    """A user's public collections/highlights."""
    _run(social.user_collections, handle, limit, json_out, render_collection_table)


def collection_items_cmd(
    collection_id: str = typer.Argument(
        ..., help="Numeric collection id from `tiktok highlights <handle>`"
    ),
    limit: int = _LIMIT,
    json_out: bool = _JSON,
) -> None:
    """Videos inside one public collection."""
    try:
        records = social.collection_items(collection_id, limit=limit)
    except UserError as exc:
        user_error_exit(exc)
    if json_out:
        emit_json(records)
    else:
        print(render_video_table(records))
