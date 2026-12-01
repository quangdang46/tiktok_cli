"""tiktok-cli entry point.

Command modules are imported eagerly but MUST keep heavy deps
(yt_dlp, faster_whisper, mlx_whisper) lazy — imported inside functions —
so `tiktok --help` stays fast.

Discovery commands search/discover stay SUSPENDED: they rely on TikTok's
signed API plane endpoints that demand a search session. trending works —
``/api/recommend/item_list`` answers once requests are sealed with the
vendored X-Dynosaur/X-Gnarly signer (``core.tiktok_sign``), which also
powers the social commands (reposts/stories/followers/following/
highlights/collection), native comments/replies, ``tag --videos`` and
``music``. info/list/user keep the SSR page blob with yt-dlp fallback.
"""

import typer

from tiktok_cli.commands import (
    batch,
    comments,
    doctor,
    download,
    info,
    list_cmd,
    music,
    social,
    tag,
    transcript,
    trending,
    user,
)

app = typer.Typer(
    name="tiktok",
    help="TikTok URL -> local transcript files. No login, no LLM, no transcript websites.",
    add_completion=False,
    no_args_is_help=True,
)


@app.callback()
def main() -> None:
    """TikTok URL -> local transcript CLI."""


app.command(name="transcript")(transcript.transcript)
app.command(name="batch")(batch.batch)
app.command(name="doctor")(doctor.doctor)
app.command(name="user")(user.user)
app.command(name="info")(info.info)
app.command(name="list")(list_cmd.list_videos)
app.command(name="download")(download.download)
app.command(name="tag")(tag.tag)
app.command(name="comments")(comments.comments)
app.command(name="replies")(comments.replies)
app.command(name="reposts")(social.reposts)
app.command(name="stories")(social.stories)
app.command(name="followers")(social.followers)
app.command(name="following")(social.following)
app.command(name="highlights")(social.highlights)
app.command(name="collection")(social.collection_items_cmd)
app.command(name="trending")(trending.trending)
app.command(name="music")(music.music)
