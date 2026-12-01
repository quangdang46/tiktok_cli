"""Shared rendering helpers for the discovery commands.

tt emits flat JSONL records: videos carry ``id``/``desc``/``author``/
``play_count``/... while discover nodes carry ``kind``/``name``/``metric``/
``score``/... Extractors below are deliberately tolerant — every lookup tries
several key spellings and nested shapes so a schema tweak upstream degrades to
an empty cell instead of a crash.
"""

from __future__ import annotations

import io
import json
import time
from typing import Any, NoReturn

import typer
from rich.console import Console
from rich.table import Table

from tiktok_cli.core.errors import UserError

_DESC_MAX = 60


def _dig(record: dict, *paths: str) -> Any:
    """First non-None value across dotted paths ('author.nickname', 'play_count')."""
    for path in paths:
        cur: Any = record
        for part in path.split("."):
            if not isinstance(cur, dict):
                cur = None
                break
            cur = cur.get(part)
        if cur is not None:
            return cur
    return None


def _author(record: dict) -> str:
    author = _dig(record, "author", "author.nickname", "author.unique_id", "uploader")
    if isinstance(author, dict):
        return str(author.get("nickname") or author.get("unique_id") or "")
    return str(author or "")


def _desc(record: dict) -> str:
    desc = _dig(record, "desc", "title", "name", "signature")
    if desc is None:
        return ""
    text = str(desc).replace("\n", " ")
    if len(text) > _DESC_MAX:
        return text[: _DESC_MAX - 3] + "..."
    return text


def _plays(record: dict) -> Any:
    return _dig(record, "play_count", "stats.play_count", "view_count", "views", "metric")


def _score(record: dict) -> Any:
    return _dig(record, "score", "rank_score")


def _url(record: dict) -> str:
    url = _dig(record, "url", "webpage_url")
    if url:
        return str(url)
    author, vid = _author(record), _dig(record, "id", "video_id")
    if author and vid:
        return f"https://www.tiktok.com/@{author.lstrip('@')}/video/{vid}"
    return ""


def _fmt_count(value: Any) -> str:
    if isinstance(value, bool):
        return ""
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float) and value.is_integer():
        return f"{int(value):,}"
    return str(value) if value is not None else ""


def _fmt_score(value: Any) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{value:.3f}"
    return str(value) if value is not None else ""


def render_video_table(records: list[dict]) -> str:
    """Ranked table for video/search/discover records. Returns a string."""
    if not records:
        return "no results"
    buf = io.StringIO()
    console = Console(file=buf, width=100, highlight=False)
    show_score = any(_score(r) is not None for r in records)
    table = Table(box=None, pad_edge=False, show_edge=False)
    table.add_column("#", justify="right", style="dim")
    if show_score:
        table.add_column("Score", justify="right")
    table.add_column("ID")
    table.add_column("Author")
    table.add_column("Plays", justify="right")
    table.add_column("Desc", overflow="ellipsis", max_width=_DESC_MAX)
    table.add_column("URL", style="dim", overflow="ellipsis")
    for i, rec in enumerate(records, 1):
        row = [
            str(i),
            _fmt_score(_score(rec)),
            str(_dig(rec, "id", "video_id") or ""),
            _author(rec),
            _fmt_count(_plays(rec)),
            _desc(rec),
            _url(rec),
        ]
        if not show_score:
            row.pop(1)
        table.add_row(*row)
    console.print(table)
    return buf.getvalue().rstrip()


def render_info(record: dict) -> str:
    """Compact key/value table for a single video record (`tiktok info`)."""
    buf = io.StringIO()
    console = Console(file=buf, width=100, highlight=False)
    table = Table(box=None, pad_edge=False, show_header=False)
    table.add_column(style="bold")
    table.add_column(overflow="fold")
    music_title = _dig(record, "music_title")
    music_author = _dig(record, "music_author")
    music = " — ".join(str(p) for p in (music_title, music_author) if p) or ""
    challenges = _dig(record, "challenges", "hashtags")
    tags = ", ".join(f"#{t}" for t in challenges) if isinstance(challenges, list) else ""
    duration = _dig(record, "duration")
    created = _dig(record, "create_time", "upload_date", "timestamp")
    if isinstance(created, (int, float)) and not isinstance(created, bool):
        created = time.strftime("%Y-%m-%d", time.gmtime(created))
    elif isinstance(created, str) and created.isdigit() and len(created) == 8:
        created = f"{created[:4]}-{created[4:6]}-{created[6:]}"
    pairs = [
        ("Title", _dig(record, "desc", "title") or ""),
        ("Author", _author(record)),
        ("ID", _dig(record, "id", "video_id") or ""),
        ("Plays", _fmt_count(_plays(record))),
        ("Likes", _fmt_count(_dig(record, "digg_count", "like_count", "likes"))),
        ("Comments", _fmt_count(_dig(record, "comment_count", "comments"))),
        ("Shares", _fmt_count(_dig(record, "share_count", "shares"))),
        (
            "Favorites",
            _fmt_count(_dig(record, "collect_count", "favorite_count", "save_count", "favorites")),
        ),
        ("Music", music),
        (
            "Duration",
            f"{int(duration)}s" if isinstance(duration, (int, float)) else str(duration or ""),
        ),
        ("Created", str(created or "")),
        ("Tags", tags),
        ("URL", _url(record)),
    ]
    for label, value in pairs:
        if value != "" and value is not None:
            table.add_row(label, str(value))
    console.print(table)
    return buf.getvalue().rstrip()


def render_profile(record: dict) -> str:
    """Compact key/value table for a user profile (`tiktok user`)."""
    buf = io.StringIO()
    console = Console(file=buf, width=100, highlight=False)
    table = Table(box=None, pad_edge=False, show_header=False)
    table.add_column(style="bold")
    table.add_column(overflow="fold")
    verified = "yes" if record.get("verified") else ""
    private = "yes" if record.get("private") else ""
    pairs = [
        ("Handle", record.get("handle") or ""),
        ("Nickname", record.get("nickname") or ""),
        ("ID", record.get("id") or ""),
        ("Bio", record.get("signature") or ""),
        ("Verified", verified),
        ("Private", private),
        ("Followers", _fmt_count(record.get("follower_count"))),
        ("Following", _fmt_count(record.get("following_count"))),
        ("Hearts", _fmt_count(record.get("heart_count"))),
        ("Videos", _fmt_count(record.get("video_count"))),
        ("Friends", _fmt_count(record.get("friend_count"))),
        ("Created", record.get("created") or ""),
        ("URL", record.get("url") or ""),
    ]
    for label, value in pairs:
        if value != "" and value is not None:
            table.add_row(label, str(value))
    console.print(table)
    return buf.getvalue().rstrip()


def render_tag(record: dict) -> str:
    """Compact key/value table for a hashtag (`tiktok tag`)."""
    buf = io.StringIO()
    console = Console(file=buf, width=100, highlight=False)
    table = Table(box=None, pad_edge=False, show_header=False)
    table.add_column(style="bold")
    table.add_column(overflow="fold")
    pairs = [
        ("Tag", f"#{record.get('tag') or record.get('title') or ''}"),
        ("ID", record.get("id") or ""),
        ("Videos", _fmt_count(record.get("video_count"))),
        ("Views", _fmt_count(record.get("view_count"))),
        ("Desc", record.get("desc") or ""),
        ("URL", record.get("url") or ""),
    ]
    for label, value in pairs:
        if value != "" and value is not None:
            table.add_row(label, str(value))
    console.print(table)
    return buf.getvalue().rstrip()


def render_comment_table(records: list[dict]) -> str:
    """Flat table for `tiktok comments` / `tiktok replies`."""
    if not records:
        return "no comments"
    buf = io.StringIO()
    console = Console(file=buf, width=100, highlight=False)
    table = Table(box=None, pad_edge=False, show_edge=False)
    table.add_column("#", justify="right", style="dim")
    table.add_column("Author")
    table.add_column("Likes", justify="right")
    table.add_column("Replies", justify="right")
    table.add_column("Text", overflow="ellipsis", max_width=_DESC_MAX)
    table.add_column("ID", style="dim")
    for i, rec in enumerate(records, 1):
        author = _dig(rec, "author") or _dig(rec, "author_nick") or "?"
        table.add_row(
            str(i),
            f"@{author}" if not str(author).startswith("@") else str(author),
            _fmt_count(_dig(rec, "digg_count", "like_count")),
            _fmt_count(_dig(rec, "reply_count")),
            str(_dig(rec, "text") or "").replace("\n", " "),
            str(_dig(rec, "id") or ""),
        )
    console.print(table)
    return buf.getvalue().rstrip()


def render_comment_tree(records: list[dict]) -> str:
    """Indented comment tree for `tiktok comments --tree`.

    Roots are records with no ``parent_id`` (or a parent not present in the
    set); children nest under their parent by ``id``. Reply order follows the
    input order, which is the API's own ranking.
    """
    if not records:
        return "no comments"
    by_id = {str(_dig(r, "id") or ""): r for r in records if _dig(r, "id")}
    children: dict[str, list[dict]] = {}
    roots: list[dict] = []
    for rec in records:
        parent = str(_dig(rec, "parent_id") or "")
        if parent and parent in by_id:
            children.setdefault(parent, []).append(rec)
        else:
            roots.append(rec)

    lines: list[str] = []
    seen: set[str] = set()

    def walk(rec: dict, depth: int) -> None:
        rid = str(_dig(rec, "id") or "")
        if rid and rid in seen:
            return
        if rid:
            seen.add(rid)
        author = _dig(rec, "author_nick") or _dig(rec, "author") or "?"
        handle = _dig(rec, "author") or ""
        label = f"@{handle}" if handle else str(author)
        text = str(_dig(rec, "text") or _dig(rec, "desc") or "").replace("\n", " ")
        digg = _fmt_count(_dig(rec, "digg_count", "like_count"))
        replies_n = _dig(rec, "reply_count")
        suffix = f"  ({digg} likes" + (f", {replies_n} replies" if replies_n else "") + ")"
        lines.append(f"{'  ' * depth}{label}: {text}{suffix}")
        for child in children.get(rid, []):
            walk(child, depth + 1)

    for root in roots:
        walk(root, 0)
    return "\n".join(lines)


def render_user_table(records: list[dict]) -> str:
    """Flat table for follower/following user records (`tiktok followers`)."""
    if not records:
        return "no users"
    buf = io.StringIO()
    console = Console(file=buf, width=100, highlight=False)
    table = Table(box=None, pad_edge=False, show_edge=False)
    table.add_column("#", justify="right", style="dim")
    table.add_column("Handle")
    table.add_column("Name")
    table.add_column("Verified", justify="center")
    table.add_column("Followers", justify="right")
    table.add_column("Videos", justify="right")
    table.add_column("Bio", overflow="ellipsis", max_width=_DESC_MAX)
    for i, rec in enumerate(records, 1):
        table.add_row(
            str(i),
            f"@{rec.get('handle') or ''}",
            str(rec.get("nickname") or ""),
            "yes" if rec.get("verified") else "",
            _fmt_count(rec.get("follower_count")),
            _fmt_count(rec.get("video_count")),
            str(rec.get("signature") or "").replace("\n", " "),
        )
    console.print(table)
    return buf.getvalue().rstrip()


def render_collection_table(records: list[dict]) -> str:
    """Flat table for profile collections/highlights (`tiktok highlights`)."""
    if not records:
        return "no collections"
    buf = io.StringIO()
    console = Console(file=buf, width=100, highlight=False)
    table = Table(box=None, pad_edge=False, show_edge=False)
    table.add_column("#", justify="right", style="dim")
    table.add_column("Name")
    table.add_column("Items", justify="right")
    table.add_column("ID", style="dim")
    table.add_column("URL", style="dim", overflow="ellipsis")
    for i, rec in enumerate(records, 1):
        table.add_row(
            str(i),
            str(rec.get("name") or ""),
            _fmt_count(rec.get("count")),
            str(rec.get("id") or ""),
            str(rec.get("url") or ""),
        )
    console.print(table)
    return buf.getvalue().rstrip()


def emit_records(records: list[dict], *, as_json: bool) -> None:
    """Print records as a table, or raw JSON with --json."""
    if as_json:
        print(json.dumps(records, ensure_ascii=False, indent=2))
    else:
        print(render_video_table(records))


def emit_json(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def user_error_exit(exc: UserError) -> NoReturn:
    """Print a UserError to stderr and exit with its exit_code."""
    typer.echo(str(exc), err=True)
    raise typer.Exit(exc.exit_code) from exc
