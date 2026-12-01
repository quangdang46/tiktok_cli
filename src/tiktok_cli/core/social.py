"""Social-graph reads over TikTok's ``/api/*`` plane.

Reposts, stories, followers/following and public collections are all fetched
with curl_cffi past the WAF challenge (``post_page.api_session``) and every
request is sealed with ``X-Dynosaur``/``X-Gnarly`` (``core.tiktok_sign``, a
pure-Python port of TikTok's webmssdk). The full web param set —
``device_id``, ``verifyFp``, ``from_page=user`` — matters: a bare ``secUid``
call gets HTTP 400/empty bodies. Param shape ported from gallery-dl's
``TiktokPaginationRequest._build_api_request_url``.
"""

from __future__ import annotations

import random
import re
import time
from typing import Any

from tiktok_cli.core import discovery, post_page, profile, tiktok_sign
from tiktok_cli.core.errors import UserError

_API_BASE = "https://www.tiktok.com/api"
_PAGE_COUNT = 30
_MAX_PAGES = 40  # hard stop: ~1200 items, guards against cursor loops
_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_LIST_HIDDEN_CODES = {10222}


def _web_params() -> dict[str, str]:
    """The query params TikTok's web app sends on every /api/* call."""
    return {
        "aid": "1988",
        "app_language": "en",
        "app_name": "tiktok_web",
        "browser_language": "en-US",
        "browser_name": "Mozilla",
        "browser_online": "true",
        "browser_platform": "Win32",
        "browser_version": "5.0 (Windows)",
        "channel": "tiktok_web",
        "cookie_enabled": "true",
        "device_id": str(random.randint(7_250_000_000_000_000_000, 7_325_099_899_999_994_577)),
        "device_platform": "web_pc",
        "focus_state": "true",
        "from_page": "user",
        "history_len": "2",
        "is_fullscreen": "false",
        "is_page_visible": "true",
        "language": "en",
        "os": "windows",
        "priority_region": "",
        "referer": "",
        "region": "US",
        "screen_height": "1080",
        "screen_width": "1920",
        "tz_name": "UTC",
        "verifyFp": "verify_" + "".join(random.choices("0123456789abcdef", k=7)),
        "webcast_language": "en",
    }


def _session(session: Any, referer: str) -> Any:
    if session is not None:
        return session
    warmed = post_page.api_session(referer)
    if warmed is None:
        raise UserError(
            "could not establish a TikTok session",
            hint="check network connectivity and retry",
        )
    return warmed


def _api_get(session: Any, endpoint: str, params: dict[str, str], referer: str) -> dict:
    """GET ``/api/<endpoint>/`` and return the JSON body, or raise UserError.

    Every call is signed with ``X-Dynosaur``/``X-Gnarly`` (``core.tiktok_sign``)
    — TikTok returns HTTP 200 with an empty body for unsigned requests on the
    gated endpoints (user lists, and increasingly the item lists too).
    """
    pairs = [*list(_web_params().items()), *params.items()]
    signed_query, _ = tiktok_sign.sign(
        pairs, _UA, ms_token=tiktok_sign.pick_ms_token(session.cookies)
    )
    # comment/list and friends are flaky: they intermittently answer 403 or
    # an empty body, then succeed on retry — same behavior gallery-dl works
    # around with its retry loop.
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            resp = session.get(
                f"{_API_BASE}/{endpoint}/?{signed_query}",
                headers={"Referer": referer},
                timeout=30,
            )
        except Exception as exc:  # noqa: BLE001 - retried below, then UserError
            last_exc = exc
            time.sleep(0.8)
            continue
        text = resp.text or ""
        if not text.strip():
            last_exc = UserError("empty response")
            time.sleep(0.8)
            continue
        try:
            data = resp.json()
        except ValueError:
            last_exc = UserError("non-JSON response")
            time.sleep(0.8)
            continue
        if not isinstance(data, dict):
            raise UserError("TikTok API returned an unexpected response")
        return data
    if isinstance(last_exc, UserError) and str(last_exc) == "empty response":
        raise UserError(
            "TikTok refused the request (empty response)",
            hint=(
                "this endpoint may need a login session; retry from a different network or later"
            ),
        ) from last_exc
    raise UserError(f"TikTok request failed: {last_exc}") from last_exc


def _check_status(data: dict, what: str) -> None:
    code = data.get("statusCode", data.get("status_code"))
    if code in (None, 0):
        return
    if code in _LIST_HIDDEN_CODES:
        raise UserError(f"this account hides its {what}")
    msg = data.get("statusMsg") or data.get("status_msg") or f"status {code}"
    raise UserError(f"TikTok error for {what}: {msg}")


def _paginate(
    endpoint: str,
    params: dict[str, str],
    referer: str,
    session: Any,
    limit: int,
    *,
    cursor_key: str = "cursor",
    has_more_key: str = "hasMore",
    list_key: str = "itemList",
) -> list[dict]:
    """Cursor-paginate an /api/* list endpoint up to ``limit`` items."""
    items: list[dict] = []
    cursor = "0"
    for _ in range(_MAX_PAGES):
        data = _api_get(session, endpoint, {**params, cursor_key: cursor}, referer)
        _check_status(data, endpoint)
        batch = data.get(list_key) or []
        items.extend(x for x in batch if isinstance(x, dict))
        if len(items) >= limit or not data.get(has_more_key):
            break
        new_cursor = data.get(cursor_key)
        if new_cursor is None or str(new_cursor) == cursor:
            break
        cursor = str(new_cursor)
    return items[:limit]


def _require_sec_uid(handle: str) -> tuple[str, str]:
    """Resolve a handle to (sec_uid, numeric id); raises UserError."""
    rec = profile.fetch_profile(handle)
    if not rec.get("sec_uid"):
        raise UserError(
            f"could not resolve @{rec.get('handle') or handle}",
            hint="the account may not exist, be private, or TikTok is rate-limiting",
        )
    return rec["sec_uid"], rec["id"]


def _record_from_item(item: dict[str, Any]) -> dict[str, Any]:
    return discovery._record_from_item_struct(item)


def user_reposts(handle: str, limit: int = 30, session: Any | None = None) -> list[dict]:
    """Videos a user has reposted, newest first (``/api/repost/item_list/``)."""
    handle = profile.normalize_handle(handle)
    sec_uid, _ = _require_sec_uid(handle)
    session = _session(session, f"https://www.tiktok.com/@{handle}")
    items = _paginate(
        "repost/item_list",
        {
            "secUid": sec_uid,
            "post_item_list_request_type": "0",
            "needPinnedItemIds": "false",
            "count": str(_PAGE_COUNT),
        },
        f"https://www.tiktok.com/@{handle}",
        session,
        limit,
    )
    return [_record_from_item(i) for i in items]


def user_stories(handle: str, limit: int = 30, session: Any | None = None) -> list[dict]:
    """A user's active stories (``/api/story/item_list/``).

    Stories expire after ~24h, so an empty list usually means the account
    simply has none live right now.
    """
    handle = profile.normalize_handle(handle)
    _, author_id = _require_sec_uid(handle)
    if not author_id:
        raise UserError(
            f"could not resolve numeric id for @{handle}",
            hint="the account may not exist or be private",
        )
    session = _session(session, f"https://www.tiktok.com/@{handle}")
    items = _paginate(
        "story/item_list",
        {
            "authorId": author_id,
            "loadBackward": "false",
            "count": str(_PAGE_COUNT),
        },
        f"https://www.tiktok.com/@{handle}",
        session,
        limit,
        cursor_key="cursor",
        has_more_key="HasMoreAfter",
        list_key="itemList",
    )
    records = []
    for item in items:
        rec = _record_from_item(item)
        rec["is_story"] = True
        rec["expires_at"] = (
            item.get("story", {}).get("expiresAt") if isinstance(item.get("story"), dict) else None
        )
        records.append(rec)
    return records


def _user_list(handle: str, scene: int, limit: int, session: Any | None) -> list[dict]:
    """``/api/user/list/`` — scene 67 followers, 21 following."""
    handle = profile.normalize_handle(handle)
    sec_uid, _ = _require_sec_uid(handle)
    session = _session(session, f"https://www.tiktok.com/@{handle}")
    items: list[dict] = []
    cursor = "0"
    for _ in range(_MAX_PAGES):
        data = _api_get(
            session,
            "user/list",
            {
                "secUid": sec_uid,
                "scene": str(scene),
                "count": "30",
                "minCursor": cursor,
                "maxCursor": "0",
            },
            f"https://www.tiktok.com/@{handle}",
        )
        _check_status(data, "followers" if scene == 67 else "following")
        batch = data.get("userList") or []
        items.extend(x for x in batch if isinstance(x, dict))
        if len(items) >= limit or not data.get("hasMore"):
            break
        new_cursor = data.get("minCursor")
        if new_cursor is None or str(new_cursor) == cursor:
            break
        cursor = str(new_cursor)
    return [_normalize_user_entry(e) for e in items[:limit]]


def _to_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _normalize_user_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """Flatten a ``userList`` entry (``{user, stats}``) for table rendering."""
    user = entry.get("user") or {}
    stats = entry.get("stats") or entry.get("statsV2") or {}
    handle = user.get("uniqueId") or ""
    return {
        "id": str(user.get("id") or ""),
        "handle": handle,
        "nickname": user.get("nickname") or "",
        "signature": user.get("signature") or "",
        "verified": bool(user.get("verified")),
        "private": bool(user.get("privateAccount")),
        "sec_uid": user.get("secUid") or "",
        "avatar": user.get("avatarThumb") or user.get("avatarMedium") or "",
        "follower_count": _to_int(stats.get("followerCount")),
        "following_count": _to_int(stats.get("followingCount")),
        "heart_count": _to_int(stats.get("heartCount") or stats.get("heart")),
        "video_count": _to_int(stats.get("videoCount")),
        "url": f"https://www.tiktok.com/@{handle}" if handle else "",
    }


def user_followers(handle: str, limit: int = 30, session: Any | None = None) -> list[dict]:
    """A user's followers (``/api/user/list/`` scene=67)."""
    return _user_list(handle, 67, limit, session)


def user_following(handle: str, limit: int = 30, session: Any | None = None) -> list[dict]:
    """A user's following list (``/api/user/list/`` scene=21)."""
    return _user_list(handle, 21, limit, session)


def _normalize_collection(entry: dict[str, Any], owner: str) -> dict[str, Any]:
    cover = entry.get("cover") or {}
    urls = cover.get("urlList") or []
    name = entry.get("name") or ""
    slug = re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-").lower() or "collection"
    cid = str(entry.get("collectionId") or "")
    return {
        "id": cid,
        "name": name,
        "cover": urls[0] if urls else "",
        "count": _to_int(entry.get("total")),
        "status": entry.get("status"),
        "url": (f"https://www.tiktok.com/@{owner}/collection/{slug}-{cid}" if cid else ""),
    }


def user_collections(handle: str, limit: int = 30, session: Any | None = None) -> list[dict]:
    """A user's public collections/highlights (``/api/user/collection_list/``)."""
    handle = profile.normalize_handle(handle)
    sec_uid, _ = _require_sec_uid(handle)
    session = _session(session, f"https://www.tiktok.com/@{handle}")
    data = _api_get(
        session,
        "user/collection_list",
        {"secUid": sec_uid, "count": str(_PAGE_COUNT), "cursor": "0"},
        f"https://www.tiktok.com/@{handle}",
    )
    _check_status(data, "collections")
    entries = data.get("collectionList") or []
    return [_normalize_collection(e, handle) for e in entries[:limit] if isinstance(e, dict)]


def collection_items(collection_id: str, limit: int = 30, session: Any | None = None) -> list[dict]:
    """Videos inside a public collection (``/api/collection/item_list/``).

    ``sourceType=113`` is the undocumented parameter the web app sends;
    without it TikTok returns statusCode 0 with an empty itemList.
    """
    collection_id = collection_id.strip()
    if not re.fullmatch(r"\d+", collection_id):
        raise UserError(
            f"invalid collection id {collection_id!r}",
            hint="use the numeric id from `tiktok highlights <handle>`",
        )
    session = _session(session, "https://www.tiktok.com/")
    items = _paginate(
        "collection/item_list",
        {
            "collectionId": collection_id,
            "sourceType": "113",
            "count": str(_PAGE_COUNT),
        },
        "https://www.tiktok.com/",
        session,
        limit,
    )
    return [_record_from_item(i) for i in items]


# ---------------------------------------------------------------------------
# Comments, hashtag videos, recommend feed, music
# ---------------------------------------------------------------------------

_BARE_ID_RE = re.compile(r"^\d{10,25}$")
_MUSIC_URL_RE = re.compile(r"music/[^/?#]*-(\d+)", re.IGNORECASE)


def _video_id(video: str) -> str:
    """URL or bare numeric id -> aweme/item id for /api/comment/list/."""
    from tiktok_cli.core.url import video_id_from_url

    video = video.strip()
    if _BARE_ID_RE.match(video):
        return video
    vid = video_id_from_url(video)
    if vid:
        return vid
    raise UserError(
        f"cannot extract a video id from {video!r}",
        hint="use a tiktok.com/@user/video/<id> URL or the bare numeric id",
    )


def _normalize_comment(c: dict[str, Any], parent_id: str = "") -> dict[str, Any]:
    """Flatten a ``comment/list`` entry for the comment renderers."""
    user = c.get("user") or {}
    handle = user.get("unique_id") or user.get("uniqueId") or ""
    return {
        "id": str(c.get("cid") or c.get("id") or ""),
        "parent_id": str(parent_id or c.get("reply_id") or ""),
        "video_id": str(c.get("aweme_id") or ""),
        "author": handle,
        "author_nick": user.get("nickname") or "",
        "author_id": str(user.get("uid") or user.get("id") or ""),
        "sec_uid": user.get("sec_uid") or user.get("secUid") or "",
        "verified": bool(user.get("verified")),
        "text": c.get("text") or "",
        "digg_count": _to_int(c.get("digg_count")),
        "reply_count": _to_int(c.get("reply_comment_total")),
        "create_time": _to_int(c.get("create_time")),
        "url": f"https://www.tiktok.com/@{handle}" if handle else "",
    }


def _fetch_comment_page(
    session: Any, endpoint: str, params: dict[str, str], referer: str
) -> tuple[list[dict], str, bool]:
    data = _api_get(session, endpoint, params, referer)
    _check_status(data, "comments")
    comments = [c for c in data.get("comments") or [] if isinstance(c, dict)]
    cursor = str(data.get("cursor") or "0")
    has_more = bool(data.get("has_more", data.get("hasMore")))
    return comments, cursor, has_more


def video_comments(
    video: str,
    limit: int = 50,
    replies: bool = False,
    session: Any | None = None,
) -> list[dict]:
    """Comments under a video (``/api/comment/list/`` + ``comment/list/reply/``).

    With ``replies=True`` each top-level comment that has replies is followed
    inline by its reply records (``parent_id`` set) — one level deep, matching
    what the endpoint exposes.
    """
    aweme_id = _video_id(video)
    referer = f"https://www.tiktok.com/video/{aweme_id}"
    session = _session(session, referer)
    records: list[dict] = []
    cursor = "0"
    for _ in range(_MAX_PAGES):
        comments, cursor, has_more = _fetch_comment_page(
            session,
            "comment/list",
            {"aweme_id": aweme_id, "count": "30", "cursor": cursor},
            referer,
        )
        for c in comments:
            rec = _normalize_comment(c)
            records.append(rec)
            if replies and (rec["reply_count"] or 0) > 0 and len(records) < limit:
                records.extend(
                    _comment_replies_page(
                        session, aweme_id, rec["id"], referer, budget=limit - len(records)
                    )
                )
            if len(records) >= limit:
                break
        if len(records) >= limit or not has_more or cursor in ("0", ""):
            break
    return records[:limit]


def _comment_replies_page(
    session: Any, aweme_id: str, comment_id: str, referer: str, budget: int
) -> list[dict]:
    """One page of replies under ``comment_id`` (no deeper nesting)."""
    out: list[dict] = []
    cursor = "0"
    for _ in range(_MAX_PAGES):
        comments, cursor, has_more = _fetch_comment_page(
            session,
            "comment/list/reply",
            {
                "item_id": aweme_id,
                "comment_id": comment_id,
                "count": "10",
                "cursor": cursor,
            },
            referer,
        )
        for c in comments:
            out.append(_normalize_comment(c, parent_id=comment_id))
        if len(out) >= budget or not has_more or cursor in ("0", ""):
            break
    return out[:budget]


def comment_replies(
    video: str, comment_id: str, limit: int = 50, session: Any | None = None
) -> list[dict]:
    """Replies under one comment (``/api/comment/list/reply/``)."""
    aweme_id = _video_id(video)
    referer = f"https://www.tiktok.com/video/{aweme_id}"
    session = _session(session, referer)
    out: list[dict] = []
    cursor = "0"
    for _ in range(_MAX_PAGES):
        comments, cursor, has_more = _fetch_comment_page(
            session,
            "comment/list/reply",
            {
                "item_id": aweme_id,
                "comment_id": comment_id.strip(),
                "count": "30",
                "cursor": cursor,
            },
            referer,
        )
        out.extend(_normalize_comment(c, parent_id=comment_id.strip()) for c in comments)
        if len(out) >= limit or not has_more or cursor in ("0", ""):
            break
    return out[:limit]


def _challenge_id(tag: str, session: Any, referer: str) -> str:
    """Resolve a hashtag name to its numeric challenge id."""
    name = discovery._normalize_tag(tag)
    if not discovery._TAG_NAME_RE.match(name):
        raise UserError(
            f"invalid TikTok hashtag {tag!r}",
            hint="use a #tag, bare tag, or tiktok.com/tag/tag URL",
        )
    data = _api_get(session, "challenge/detail", {"challengeName": name}, referer)
    challenge = ((data.get("challengeInfo") or {}).get("challenge")) or {}
    cid = str(challenge.get("id") or "")
    if not cid:
        raise UserError(
            f"hashtag #{name} not found",
            hint="check the tag name — it may not exist or may be region-locked",
        )
    return cid


def challenge_videos(tag: str, limit: int = 30, session: Any | None = None) -> list[dict]:
    """Videos under a hashtag (``/api/challenge/item_list/``)."""
    name = discovery._normalize_tag(tag)
    referer = f"https://www.tiktok.com/tag/{name}"
    session = _session(session, referer)
    cid = _challenge_id(name, session, referer)
    items = _paginate(
        "challenge/item_list",
        {"challengeID": cid, "count": str(_PAGE_COUNT)},
        referer,
        session,
        limit,
    )
    return [_record_from_item(i) for i in items]


def recommend_feed(limit: int = 20, session: Any | None = None) -> list[dict]:
    """For-You recommendations (``/api/recommend/item_list/``).

    The endpoint does not paginate with a cursor — each call is a fresh batch
    — so ``limit`` is capped at one page and repeated calls may repeat items.
    """
    session = _session(session, "https://www.tiktok.com/foryou")
    data = _api_get(
        session,
        "recommend/item_list",
        {"count": str(min(limit, _PAGE_COUNT)), "itemID": "", "language": "en"},
        "https://www.tiktok.com/foryou",
    )
    _check_status(data, "recommendations")
    items = [i for i in data.get("itemList") or [] if isinstance(i, dict)]
    return [_record_from_item(i) for i in items[:limit]]


def _music_id(ref: str) -> str:
    """Bare music id or a tiktok.com/music/...-<id> URL -> numeric id."""
    ref = ref.strip()
    if _BARE_ID_RE.match(ref):
        return ref
    m = _MUSIC_URL_RE.search(ref)
    if m:
        return m.group(1)
    raise UserError(
        f"cannot extract a music id from {ref!r}",
        hint="use a tiktok.com/music/<slug>-<id> URL or the bare numeric id",
    )


def music_info(ref: str, session: Any | None = None) -> dict:
    """Sound/music metadata (``/api/music/detail/``)."""
    mid = _music_id(ref)
    session = _session(session, "https://www.tiktok.com/")
    data = _api_get(session, "music/detail", {"musicId": mid}, "https://www.tiktok.com/")
    _check_status(data, "music")
    info = data.get("musicInfo") or {}
    # musicInfo nests the track under "music"; "author" is a full user object.
    track = info.get("music") or info
    if not track.get("id") and not track.get("title"):
        raise UserError(f"music {mid} not found", hint="check the id or URL")
    author_user = info.get("author") or {}
    author = (
        track.get("authorName") or author_user.get("nickname") or author_user.get("uniqueId") or ""
    )

    def _cover_url(key: str) -> str:
        cover = track.get(key)
        if isinstance(cover, str):
            return cover
        if isinstance(cover, dict):
            urls = cover.get("urlList") or []
            return urls[0] if urls else ""
        return ""

    stats = info.get("stats") or track.get("stats") or {}
    return {
        "id": str(track.get("id") or mid),
        "title": track.get("title") or "",
        "author": author,
        "author_handle": author_user.get("uniqueId") or "",
        "album": track.get("album") or "",
        "duration": _to_int(track.get("duration")),
        "play_count": _to_int(stats.get("playCount")),
        "video_count": _to_int(stats.get("videoCount")),
        "cover": _cover_url("coverLarge") or _cover_url("coverMedium"),
        "url": f"https://www.tiktok.com/music/{track.get('id') or mid}",
    }
