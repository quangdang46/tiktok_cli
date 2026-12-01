"""Tests for core/social.py and the social commands.

All network is mocked: ``profile.fetch_profile`` returns a fixed record,
``post_page.api_session`` returns a FakeSession whose ``get`` replays canned
JSON per endpoint, and ``tiktok_sign.sign`` is stubbed so no crypto runs.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch

import pytest
import typer
from typer.testing import CliRunner

from tiktok_cli.commands import social as social_cmd
from tiktok_cli.commands._table import render_collection_table, render_user_table
from tiktok_cli.core import social
from tiktok_cli.core.errors import UserError

runner = CliRunner()
app = typer.Typer()


@app.command()
def _noop() -> None:
    """Typer single-command apps misparsed args in tests; keep >1 command."""


for name in (
    "reposts",
    "stories",
    "followers",
    "following",
    "highlights",
):
    app.command(name=name)(getattr(social_cmd, name))


PROFILE = {
    "id": "107955",
    "handle": "tiktok",
    "sec_uid": "SEC_UID_123",
    "private": False,
}


class FakeResp:
    def __init__(self, payload: dict[str, Any] | None = None, text: str = ""):
        self._payload = payload
        self.text = text if text else (json.dumps(payload) if payload is not None else "")

    def json(self) -> Any:
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class FakeSession:
    """Routes /api/<endpoint>/ calls to canned payloads by endpoint name."""

    def __init__(self, routes: dict[str, Any], raw_text: dict[str, str] | None = None):
        self.cookies: dict[str, str] = {}
        self.routes = routes
        self.raw_text = raw_text or {}
        self.calls: list[str] = []

    def get(self, url: str, headers: dict | None = None, timeout: int = 30) -> FakeResp:
        self.calls.append(url)
        for endpoint, payload in self.routes.items():
            if f"/api/{endpoint}/" in url:
                if callable(payload):
                    return FakeResp(payload(url))
                return FakeResp(payload)
        return FakeResp(text="{}")


def _item(post_id: str, unique_id: str = "author1") -> dict[str, Any]:
    return {
        "id": post_id,
        "desc": f"post {post_id}",
        "createTime": 1700000000,
        "author": {"id": "1", "uniqueId": unique_id},
        "statsV2": {"playCount": 100, "diggCount": 5, "commentCount": 2, "shareCount": 1},
        "video": {"duration": 15},
        "music": {"title": "song", "author": "artist"},
    }


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(social.profile, "fetch_profile", lambda h: dict(PROFILE))
    monkeypatch.setattr(
        social.tiktok_sign,
        "sign",
        lambda pairs, ua, ms_token="", **kw: (
            "&".join(f"{k}={v}" for k, v in pairs) + "&X-Gnarly=x",
            {},
        ),
    )


def _session_arg(routes: dict[str, Any]) -> FakeSession:
    return FakeSession(routes)


class TestReposts:
    def test_reposts_normalizes_items(self) -> None:
        session = _session_arg(
            {
                "repost/item_list": {
                    "statusCode": 0,
                    "hasMore": False,
                    "itemList": [_item("111"), _item("222")],
                }
            }
        )
        records = social.user_reposts("@tiktok", limit=10, session=session)
        assert [r["id"] for r in records] == ["111", "222"]
        assert records[0]["author"] == "author1"
        assert records[0]["play_count"] == 100
        assert "secUid=SEC_UID_123" in session.calls[0]

    def test_reposts_paginates(self) -> None:
        def route(url: str) -> dict[str, Any]:
            if "cursor=15" in url:
                return {
                    "statusCode": 0,
                    "hasMore": False,
                    "cursor": "30",
                    "itemList": [_item("333")],
                }
            return {"statusCode": 0, "hasMore": True, "cursor": "15", "itemList": [_item("111")]}

        session = _session_arg({"repost/item_list": route})
        records = social.user_reposts("tiktok", limit=10, session=session)
        assert [r["id"] for r in records] == ["111", "333"]
        assert len(session.calls) == 2

    def test_reposts_respects_limit(self) -> None:
        session = _session_arg(
            {
                "repost/item_list": {
                    "statusCode": 0,
                    "hasMore": True,
                    "cursor": "15",
                    "itemList": [_item(str(i)) for i in range(40)],
                }
            }
        )
        records = social.user_reposts("tiktok", limit=5, session=session)
        assert len(records) == 5
        assert len(session.calls) == 1


class TestStories:
    def test_stories_normalizes_items(self) -> None:
        item = _item("999")
        item["story"] = {"expiresAt": 1700003600}
        session = _session_arg(
            {"story/item_list": {"statusCode": 0, "HasMoreAfter": False, "itemList": [item]}}
        )
        records = social.user_stories("tiktok", limit=10, session=session)
        assert len(records) == 1
        assert records[0]["id"] == "999"
        assert records[0]["is_story"] is True
        assert records[0]["expires_at"] == 1700003600
        assert "authorId=107955" in session.calls[0]

    def test_stories_empty_is_ok(self) -> None:
        session = _session_arg(
            {"story/item_list": {"statusCode": 0, "HasMoreAfter": False, "TotalCount": "0"}}
        )
        assert social.user_stories("tiktok", session=session) == []


class TestUserLists:
    def _entry(self, handle: str) -> dict[str, Any]:
        return {
            "user": {
                "id": "42",
                "uniqueId": handle,
                "nickname": f"Name {handle}",
                "signature": "bio",
                "verified": True,
                "secUid": f"SEC_{handle}",
                "avatarThumb": "https://x/avatar.jpg",
            },
            "stats": {"followerCount": 1000, "followingCount": 5, "heartCount": 9, "videoCount": 3},
        }

    def test_followers_scene_and_shape(self) -> None:
        session = _session_arg(
            {"user/list": {"statusCode": 0, "hasMore": False, "userList": [self._entry("fan1")]}}
        )
        records = social.user_followers("tiktok", limit=10, session=session)
        assert len(records) == 1
        rec = records[0]
        assert rec["handle"] == "fan1"
        assert rec["verified"] is True
        assert rec["follower_count"] == 1000
        assert rec["url"] == "https://www.tiktok.com/@fan1"
        assert "scene=67" in session.calls[0]

    def test_following_uses_scene_21(self) -> None:
        session = _session_arg(
            {"user/list": {"statusCode": 0, "hasMore": False, "userList": [self._entry("pal")]}}
        )
        records = social.user_following("tiktok", limit=10, session=session)
        assert records[0]["handle"] == "pal"
        assert "scene=21" in session.calls[0]

    def test_user_list_paginates_on_mincursor(self) -> None:
        def route(url: str) -> dict[str, Any]:
            if "minCursor=100" in url:
                return {
                    "statusCode": 0,
                    "hasMore": False,
                    "minCursor": "200",
                    "userList": [self._entry("b")],
                }
            return {
                "statusCode": 0,
                "hasMore": True,
                "minCursor": "100",
                "userList": [self._entry("a")],
            }

        session = _session_arg({"user/list": route})
        records = social.user_followers("tiktok", limit=10, session=session)
        assert [r["handle"] for r in records] == ["a", "b"]

    def test_user_list_hidden_raises(self) -> None:
        session = _session_arg({"user/list": {"statusCode": 10222, "statusMsg": "hidden"}})
        with pytest.raises(UserError, match="hides its followers"):
            social.user_followers("tiktok", session=session)


class TestCollections:
    def _collection(self, cid: str, name: str) -> dict[str, Any]:
        return {
            "collectionId": cid,
            "name": name,
            "cover": {"urlList": ["https://x/cover.jpg"]},
            "total": "12",
            "status": 3,
        }

    def test_collections_normalize(self) -> None:
        session = _session_arg(
            {
                "user/collection_list": {
                    "statusCode": 0,
                    "collectionList": [self._collection("123", "Summer Vibes")],
                }
            }
        )
        records = social.user_collections("tiktok", session=session)
        assert records[0]["id"] == "123"
        assert records[0]["name"] == "Summer Vibes"
        assert records[0]["count"] == 12
        assert records[0]["url"].endswith("/collection/summer-vibes-123")

    def test_collection_items_requires_numeric_id(self) -> None:
        with pytest.raises(UserError, match="invalid collection id"):
            social.collection_items("abc")

    def test_collection_items_sends_source_type(self) -> None:
        session = _session_arg(
            {"collection/item_list": {"statusCode": 0, "hasMore": False, "itemList": [_item("1")]}}
        )
        records = social.collection_items("7394627756635573022", limit=5, session=session)
        assert records[0]["id"] == "1"
        assert "sourceType=113" in session.calls[0]
        assert "collectionId=7394627756635573022" in session.calls[0]


class TestApiErrors:
    def test_empty_body_raises(self) -> None:
        session = FakeSession({"user/list": {}}, raw_text={})
        session.routes["user/list"] = None

        # FakeSession returns "{}" for unknown; emulate empty body directly:
        class EmptySession(FakeSession):
            def get(self, url, headers=None, timeout=30):
                self.calls.append(url)
                return FakeResp(text="")

        with pytest.raises(UserError, match="empty response"):
            social.user_followers("tiktok", session=EmptySession({}))

    def test_nonzero_status_raises(self) -> None:
        session = _session_arg({"repost/item_list": {"statusCode": 5, "statusMsg": "boom"}})
        with pytest.raises(UserError, match="boom"):
            social.user_reposts("tiktok", session=session)


class TestCommands:
    def test_followers_command_table(self) -> None:
        rec = {
            "handle": "fan1",
            "nickname": "Fan",
            "verified": False,
            "follower_count": 10,
            "video_count": 2,
            "signature": "hi",
        }
        with patch.object(social_cmd.social, "user_followers", return_value=[rec]):
            result = runner.invoke(app, ["followers", "tiktok", "-n", "5"])
        assert result.exit_code == 0
        assert "@fan1" in result.output

    def test_reposts_command_json(self) -> None:
        rec = {"id": "1", "desc": "d", "author": "a", "play_count": 1, "url": "u"}
        with patch.object(social_cmd.social, "user_reposts", return_value=[rec]):
            result = runner.invoke(app, ["reposts", "tiktok", "--json"])
        assert result.exit_code == 0
        assert '"id": "1"' in result.output

    def test_highlights_command_table(self) -> None:
        rec = {"id": "9", "name": "Col", "count": 3, "url": "https://x"}
        with patch.object(social_cmd.social, "user_collections", return_value=[rec]):
            result = runner.invoke(app, ["highlights", "tiktok"])
        assert result.exit_code == 0
        assert "Col" in result.output

    def test_command_user_error_exit(self) -> None:
        with patch.object(
            social_cmd.social,
            "user_stories",
            side_effect=UserError("nope", exit_code=3),
        ):
            result = runner.invoke(app, ["stories", "tiktok"])
        assert result.exit_code == 3


def test_renderers_smoke() -> None:
    assert "no users" in render_user_table([])
    assert "no collections" in render_collection_table([])


class TestComments:
    def _comment(self, cid: str, text: str = "hi", replies: int = 0) -> dict[str, Any]:
        return {
            "cid": cid,
            "text": text,
            "create_time": 1700000000,
            "digg_count": 4,
            "reply_comment_total": replies,
            "aweme_id": "1234567890123",
            "user": {"unique_id": "fan", "nickname": "Fan", "uid": "7", "sec_uid": "S"},
        }

    def test_video_comments_normalizes(self) -> None:
        session = _session_arg(
            {
                "comment/list": {
                    "statusCode": 0,
                    "status_code": 0,
                    "has_more": False,
                    "cursor": "0",
                    "comments": [self._comment("c1"), self._comment("c2")],
                }
            }
        )
        records = social.video_comments("1234567890123", limit=10, session=session)
        assert [r["id"] for r in records] == ["c1", "c2"]
        assert records[0]["author"] == "fan"
        assert records[0]["video_id"] == "1234567890123"

    def test_video_comments_replies_inline(self) -> None:
        def route(url: str) -> dict[str, Any]:
            if "comment/list/reply/" in url:
                return {
                    "statusCode": 0,
                    "has_more": False,
                    "cursor": "0",
                    "comments": [self._comment("r1", "reply")],
                }
            return {
                "statusCode": 0,
                "has_more": False,
                "cursor": "0",
                "comments": [self._comment("c1", replies=2)],
            }

        session = _session_arg({"comment/list": route})
        # route matches both endpoints since both contain "comment/list"
        records = social.video_comments("1234567890123", limit=10, replies=True, session=session)
        ids = [r["id"] for r in records]
        assert ids == ["c1", "r1"]
        assert records[1]["parent_id"] == "c1"

    def test_comment_replies(self) -> None:
        session = _session_arg(
            {
                "comment/list/reply": {
                    "statusCode": 0,
                    "has_more": False,
                    "cursor": "0",
                    "comments": [self._comment("r1")],
                }
            }
        )
        records = social.comment_replies(
            "https://www.tiktok.com/@u/video/1234567890123", "c1", session=session
        )
        assert records[0]["id"] == "r1"
        assert records[0]["parent_id"] == "c1"

    def test_video_id_extraction(self) -> None:
        assert social._video_id("1234567890123") == "1234567890123"
        assert social._video_id("https://www.tiktok.com/@u/video/1234567890123") == "1234567890123"
        with pytest.raises(UserError):
            social._video_id("not a url")


class TestChallengeVideos:
    def test_challenge_videos(self) -> None:
        session = _session_arg(
            {
                "challenge/detail": {
                    "statusCode": 0,
                    "challengeInfo": {"challenge": {"id": "229207"}},
                },
                "challenge/item_list": {
                    "statusCode": 0,
                    "hasMore": False,
                    "itemList": [_item("555")],
                },
            }
        )
        records = social.challenge_videos("#fyp", limit=5, session=session)
        assert records[0]["id"] == "555"
        urls = session.calls
        assert any("challengeID=229207" in u for u in urls)

    def test_challenge_not_found(self) -> None:
        session = _session_arg({"challenge/detail": {"statusCode": 0, "challengeInfo": {}}})
        with pytest.raises(UserError, match="not found"):
            social.challenge_videos("nosuchtag", session=session)


class TestRecommendAndMusic:
    def test_recommend_feed(self) -> None:
        session = _session_arg(
            {"recommend/item_list": {"statusCode": 0, "itemList": [_item("777")]}}
        )
        records = social.recommend_feed(limit=5, session=session)
        assert records[0]["id"] == "777"

    def test_music_info(self) -> None:
        session = _session_arg(
            {
                "music/detail": {
                    "statusCode": 0,
                    "musicInfo": {
                        "author": {"uniqueId": "artist1", "nickname": "Artist"},
                        "music": {
                            "id": "42",
                            "title": "Song",
                            "duration": 30,
                            "authorName": "Artist",
                            "coverLarge": {"urlList": ["https://x/c.jpg"]},
                        },
                        "stats": {"videoCount": 100},
                    },
                }
            }
        )
        rec = social.music_info("7646856499087330069", session=session)
        assert rec["title"] == "Song"
        assert rec["author"] == "Artist"
        assert rec["video_count"] == 100
        assert rec["cover"] == "https://x/c.jpg"

    def test_music_url_id(self) -> None:
        assert social._music_id("7646856499087330069") == "7646856499087330069"
        assert (
            social._music_id("https://www.tiktok.com/music/song-name-1234567890123")
            == "1234567890123"
        )
        with pytest.raises(UserError):
            social._music_id("bogus")
