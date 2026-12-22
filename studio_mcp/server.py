"""studio-mcp 서버(stdio). 모든 도구는 {"ok": bool, ...} 형태로 돌려주고, 비밀값은 절대 포함하지 않는다."""
from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from . import instagram, oauth, report, tiktok, youtube
from .errors import SetupNeeded, StudioError

mcp = FastMCP("studio-mcp")


async def _run(coro):
    try:
        res = await coro
        return {"ok": True, **res} if isinstance(res, dict) else {"ok": True, "result": res}
    except SetupNeeded as e:
        return {"ok": False, "setup_needed": True, "error": str(e)}
    except StudioError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:  # 예상 밖 오류도 비밀 없이 요약
        from .api import scrub
        return {"ok": False, "error": f"{type(e).__name__}: {scrub(str(e))}"}


async def _call(fn, *args):
    """동기 함수도 _run 안에서 실행해 오류가 같은 형식으로 나오게 한다."""
    return fn(*args)


@mcp.tool()
async def auth_status() -> dict:
    """세 플랫폼의 설정·로그인 상태와 남은 할 일을 보여 준다(토큰 값은 출력 안 함)."""
    return await _run(_call(lambda: {"platforms": oauth.status()}))


@mcp.tool()
async def auth_login(platform: str) -> dict:
    """로컬 OAuth(PKCE) 로그인. platform=youtube|instagram|tiktok. client id/secret이 없으면 '설정 필요: ...' 반환."""
    return await _run(oauth.login(platform))


@mcp.tool()
async def youtube_stats(video_ids: list[str] | None = None, recent: int = 10) -> dict:
    """내 YouTube 영상 성과(조회·좋아요·댓글·평균 시청 비율). video_ids(ID 또는 URL) 없으면 최근 N개."""
    return await _run(youtube.stats(video_ids, recent))


@mcp.tool()
async def instagram_stats(media_ids: list[str] | None = None, recent: int = 10) -> dict:
    """내 Instagram 릴스 성과(조회·좋아요·댓글·공유·저장). media_ids(ID 또는 퍼머링크) 없으면 최근 N개."""
    return await _run(instagram.stats(media_ids, recent))


@mcp.tool()
async def tiktok_stats(video_ids: list[str] | None = None, recent: int = 10) -> dict:
    """내 TikTok 영상 성과(조회·좋아요·댓글·공유). video_ids(ID 또는 URL) 없으면 최근 N개(최대 20)."""
    return await _run(tiktok.stats(video_ids, recent))


@mcp.tool()
async def map_post(episode: str, youtube: str = "", instagram: str = "", tiktok: str = "") -> dict:
    """게시 링크/ID를 편 이름에 연결해 post_map.json에 저장한다(report가 이 이름으로 표를 만든다)."""
    return await _run(_call(report.add_mapping, episode, {"youtube": youtube, "instagram": instagram, "tiktok": tiktok}))


@mcp.tool()
async def report_all(episodes: list[str] | None = None, recent: int = 10) -> dict:
    """세 곳 성과를 합친 마크다운 표. 편 이름 매핑이 있으면 편별, 없으면 각 플랫폼 최근 N개."""
    return await _run(report.build(episodes, recent))


@mcp.tool()
async def youtube_upload(file_path: str, title: str, description: str = "", privacy: str = "private",
                         category_id: str = "24", contains_synthetic_media: bool = False, made_for_kids: bool = False,
                         tags: list[str] | None = None, episode: str = "", add_shorts_tag: bool = False,
                         dry_run: bool = True, confirm: bool = False) -> dict:
    """YouTube 쇼츠 업로드(resumable). 기본 dry_run. 실제 업로드는 dry_run=false 와 confirm=true 가 모두 필요.
    설명은 받은 그대로 올린다(add_shorts_tag=true일 때만 '#Shorts'를 덧붙임). AI 표시 기본 false.
    심사 전 프로젝트는 비공개로만 올라감."""
    return await _run(youtube.upload(file_path, title, description, privacy, category_id, contains_synthetic_media,
                                     made_for_kids, tags, add_shorts_tag, confirm, dry_run, episode or None))


@mcp.tool()
async def instagram_post_reel(file_path: str, caption: str = "", share_to_feed: bool = True, episode: str = "",
                              dry_run: bool = True, confirm: bool = False) -> dict:
    """Instagram 릴스 게시(로컬 파일 resumable). 기본 dry_run. 실제 게시는 dry_run=false 와 confirm=true 필요."""
    return await _run(instagram.post_reel(file_path, caption, share_to_feed, confirm, dry_run, episode or None))


@mcp.tool()
async def tiktok_post_video(file_path: str, title: str = "", privacy_level: str = "SELF_ONLY",
                            disable_comment: bool = False, disable_duet: bool = False, disable_stitch: bool = False,
                            is_aigc: bool = False, music_usage_confirmed: bool = False, episode: str = "",
                            dry_run: bool = True, confirm: bool = False) -> dict:
    """TikTok 게시(FILE_UPLOAD 청크). 기본 dry_run. 실제 게시는 dry_run=false, confirm=true, music_usage_confirmed=true 필요."""
    return await _run(tiktok.post_video(file_path, title, privacy_level, disable_comment, disable_duet, disable_stitch,
                                        is_aigc, music_usage_confirmed, confirm, dry_run, episode or None))


@mcp.tool()
async def post_status(platform: str, post_id: str) -> dict:
    """게시 처리 상태 조회. YouTube=video id, Instagram=container/media id, TikTok=publish_id."""
    fn = {"youtube": youtube.status, "instagram": instagram.status, "tiktok": tiktok.status}.get(platform)
    if not fn:
        return {"ok": False, "error": "platform 은 youtube|instagram|tiktok"}
    return await _run(fn(post_id))


def main() -> None:
    mcp.run()
