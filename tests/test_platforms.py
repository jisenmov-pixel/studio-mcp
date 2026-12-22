import httpx
import pytest
import respx

from studio_mcp import guard, instagram, report, store, tiktok, youtube
from studio_mcp.errors import ApiError, LimitExceeded, StudioError
from .conftest import write_cfg

YT = "https://www.googleapis.com/youtube/v3"


def yt_mocks():
    respx.get(f"{YT}/channels").mock(return_value=httpx.Response(200, json={"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UU1"}}}]}))
    respx.get(f"{YT}/playlistItems").mock(return_value=httpx.Response(200, json={"items": [{"contentDetails": {"videoId": "aaaaaaaaaaa"}}, {"contentDetails": {"videoId": "bbbbbbbbbbb"}}]}))
    respx.get(f"{YT}/videos").mock(return_value=httpx.Response(200, json={"items": [
        {"id": "aaaaaaaaaaa", "snippet": {"title": "A", "publishedAt": "t"}, "statistics": {"viewCount": "100", "likeCount": "10", "commentCount": "2"}},
        {"id": "bbbbbbbbbbb", "snippet": {"title": "B", "publishedAt": "t"}, "statistics": {"viewCount": "5"}}]}))
    respx.get("https://youtubeanalytics.googleapis.com/v2/reports").mock(return_value=httpx.Response(200, json={"rows": [["aaaaaaaaaaa", 100, 71.234]]}))


@respx.mock
async def test_youtube_stats_recent(logged_in):
    yt_mocks()
    r = await youtube.stats(recent=2)
    v = {x["id"]: x for x in r["videos"]}
    assert v["aaaaaaaaaaa"]["views"] == 100 and v["aaaaaaaaaaa"]["avg_view_pct"] == 71.2
    assert v["bbbbbbbbbbb"]["likes"] == 0 and v["bbbbbbbbbbb"]["avg_view_pct"] is None


@respx.mock
async def test_youtube_stats_by_url_and_analytics_failure(logged_in):
    yt_mocks()
    respx.get("https://youtubeanalytics.googleapis.com/v2/reports").mock(return_value=httpx.Response(403, text="forbidden"))
    r = await youtube.stats(["https://youtube.com/shorts/aaaaaaaaaaa"])
    assert r["videos"][0]["views"] == 100 and any("평균 시청" in n for n in r["notes"])


@respx.mock
async def test_youtube_api_error(logged_in):
    respx.get(f"{YT}/channels").mock(return_value=httpx.Response(401, text="access_token=abcdefghijklmnop invalid"))
    with pytest.raises(ApiError) as e:
        await youtube.stats(recent=1)
    assert "abcdefghijk" not in str(e.value) and "401" in str(e.value)


async def test_youtube_dry_run_makes_no_network(logged_in, video):
    # respx 미사용: 네트워크를 타면 실패해야 함
    r = await youtube.upload(video, "제목", "설명")
    assert r["dry_run"] and "비공개" in r["warning"]
    b = r["request_body"]
    assert b["status"]["containsSyntheticMedia"] is False and b["status"]["selfDeclaredMadeForKids"] is False
    assert b["snippet"]["description"] == "설명" and b["snippet"]["categoryId"] == "24"  # 받은 설명 그대로(#Shorts 자동 추가 없음)
    r3 = await youtube.upload(video, "제목", "설명", shorts=True)
    assert r3["request_body"]["snippet"]["description"].endswith("#Shorts")
    r2 = await youtube.upload(video, "제목", dry_run=False, confirm=False)
    assert r2["dry_run"]  # confirm 없이는 실제 호출 안 함


async def test_youtube_validation(logged_in, video):
    with pytest.raises(StudioError):
        await youtube.upload(video, "x" * 101)
    with pytest.raises(StudioError):
        await youtube.upload(video, "t", privacy="secret")
    with pytest.raises(StudioError, match="파일 없음"):
        await youtube.upload("/nope.mp4", "t")


@respx.mock
async def test_youtube_real_upload_chunks(logged_in, env, monkeypatch):
    monkeypatch.setattr(youtube, "CHUNK", 400)
    p = env / "big.mp4"; p.write_bytes(b"y" * 1000)
    init = respx.post("https://www.googleapis.com/upload/youtube/v3/videos").mock(
        return_value=httpx.Response(200, headers={"Location": "https://up.example/session1"}))
    up = respx.put("https://up.example/session1").mock(side_effect=[
        httpx.Response(308, headers={"Range": "bytes=0-399"}), httpx.Response(308, headers={"Range": "bytes=0-799"}), httpx.Response(200, json={"id": "vid12345678", "status": {"privacyStatus": "private"}})])
    r = await youtube.upload(str(p), "T", dry_run=False, confirm=True, episode="ep1")
    assert r["video_id"] == "vid12345678" and r["privacy_status"] == "private" and "비공개" in r["warning"]
    assert [c.request.headers["Content-Range"] for c in up.calls] == ["bytes 0-399/1000", "bytes 400-799/1000", "bytes 800-999/1000"]
    assert init.calls[0].request.headers["X-Upload-Content-Length"] == "1000"
    assert store.load_map()["ep1"]["youtube"] == "vid12345678"
    with pytest.raises(LimitExceeded, match="중복"):  # 10분 안 재게시 차단
        await youtube.upload(str(p), "T", dry_run=False, confirm=True)


@respx.mock
async def test_youtube_init_failure_releases_quota(logged_in, video):
    respx.post("https://www.googleapis.com/upload/youtube/v3/videos").mock(return_value=httpx.Response(403, text="quotaExceeded"))
    with pytest.raises(ApiError):
        await youtube.upload(video, "T", dry_run=False, confirm=True)
    assert guard.check("youtube", video)["used_24h"] == 0


async def test_youtube_daily_limit(logged_in, video, env):
    write_cfg(daily_limits={"youtube": 1})
    k = guard.reserve("youtube", str(env / "other"))
    guard.commit("youtube", k)
    with pytest.raises(LimitExceeded, match="상한"):
        await youtube.upload(video, "T")


@respx.mock
async def test_youtube_status(logged_in):
    respx.get(f"{YT}/videos").mock(return_value=httpx.Response(200, json={"items": [{"status": {"privacyStatus": "private", "uploadStatus": "processed"}, "processingDetails": {"processingStatus": "succeeded"}}]}))
    r = await youtube.status("https://youtu.be/aaaaaaaaaaa")
    assert r["privacy"] == "private" and r["processing"] == "succeeded"
    respx.get(f"{YT}/videos").mock(return_value=httpx.Response(200, json={"items": []}))
    with pytest.raises(ApiError):
        await youtube.status("aaaaaaaaaaa")


# ---- Instagram ----
G = "https://graph.facebook.com/v23.0"


@respx.mock
async def test_instagram_stats(logged_in):
    respx.get(f"{G}/17841/media").mock(return_value=httpx.Response(200, json={"data": [
        {"id": "m1", "permalink": "https://www.instagram.com/reel/ABC123/", "caption": "hi", "media_product_type": "REELS", "like_count": 7, "comments_count": 1},
        {"id": "m2", "permalink": "https://www.instagram.com/p/ZZ/", "media_product_type": "FEED"}]}))
    respx.get(f"{G}/m1/insights").mock(return_value=httpx.Response(200, json={"data": [
        {"name": "views", "values": [{"value": 500}]}, {"name": "shares", "values": [{"value": 4}]}, {"name": "saved", "values": [{"value": 9}]}]}))
    r = await instagram.stats(recent=5)
    assert len(r["reels"]) == 1 and r["reels"][0]["views"] == 500 and r["reels"][0]["saves"] == 9 and r["reels"][0]["likes"] == 7
    r = await instagram.stats(["https://www.instagram.com/reel/ABC123/?igsh=x", "nonexist"])
    assert len(r["reels"]) == 1 and r["notes"]


@respx.mock
async def test_instagram_insight_failure_is_note(logged_in):
    respx.get(f"{G}/17841/media").mock(return_value=httpx.Response(200, json={"data": [{"id": "m1", "permalink": "https://www.instagram.com/reel/A/", "media_product_type": "REELS"}]}))
    respx.get(f"{G}/m1/insights").mock(return_value=httpx.Response(400, text="no"))
    r = await instagram.stats(recent=1)
    assert r["reels"][0]["views"] is None and r["notes"]


async def test_instagram_dry_run(logged_in, video):
    r = await instagram.post_reel(video, "cap")
    assert r["dry_run"] and "resumable" in r["method"]
    with pytest.raises(StudioError):
        await instagram.post_reel(video, "x" * 2201)


@respx.mock
async def test_instagram_post_flow(logged_in, video):
    respx.post(f"{G}/17841/media").mock(return_value=httpx.Response(200, json={"id": "C1"}))
    ru = respx.post("https://rupload.facebook.com/ig-api-upload/v23.0/C1").mock(return_value=httpx.Response(200, json={"success": True}))
    respx.get(f"{G}/C1").mock(side_effect=[httpx.Response(200, json={"status_code": "IN_PROGRESS"}), httpx.Response(200, json={"status_code": "FINISHED"})])
    pub = respx.post(f"{G}/17841/media_publish").mock(return_value=httpx.Response(200, json={"id": "M9"}))
    r = await instagram.post_reel(video, "cap", dry_run=False, confirm=True, episode="ep1")
    assert r["media_id"] == "M9"
    assert ru.calls[0].request.headers["file_size"] == "1000" and ru.calls[0].request.headers["offset"] == "0"
    assert ru.calls[0].request.headers["Authorization"].startswith("OAuth ")
    assert b"creation_id=C1" in pub.calls[0].request.content
    assert store.load_map()["ep1"]["instagram"] == "M9"
    with pytest.raises(LimitExceeded):
        await instagram.post_reel(video, "cap", dry_run=False, confirm=True)


@respx.mock
async def test_instagram_processing_error_does_not_publish(logged_in, video):
    respx.post(f"{G}/17841/media").mock(return_value=httpx.Response(200, json={"id": "C1"}))
    respx.post("https://rupload.facebook.com/ig-api-upload/v23.0/C1").mock(return_value=httpx.Response(200, json={"success": True}))
    respx.get(f"{G}/C1").mock(return_value=httpx.Response(200, json={"status_code": "ERROR"}))
    pub = respx.post(f"{G}/17841/media_publish").mock(return_value=httpx.Response(200, json={"id": "M"}))
    with pytest.raises(ApiError, match="ERROR"):
        await instagram.post_reel(video, dry_run=False, confirm=True)
    assert not pub.called


@respx.mock
async def test_instagram_container_failure_releases(logged_in, video):
    respx.post(f"{G}/17841/media").mock(return_value=httpx.Response(400, text="bad"))
    with pytest.raises(ApiError):
        await instagram.post_reel(video, dry_run=False, confirm=True)
    assert guard.check("instagram", video)["used_24h"] == 0


@respx.mock
async def test_instagram_status(logged_in):
    respx.get(f"{G}/C1").mock(return_value=httpx.Response(200, json={"status_code": "FINISHED"}))
    assert (await instagram.status("C1"))["status_code"] == "FINISHED"


# ---- TikTok ----
TT = "https://open.tiktokapis.com/v2"


def test_chunk_plan():
    assert tiktok.chunk_plan(1000) == (1000, 1)
    assert tiktok.chunk_plan(50_000_123, 10_000_000) == (10_000_000, 5)
    assert tiktok.chunk_plan(12 * 1024 * 1024) == (10 * 1024 * 1024, 1)  # 잔여 병합


@respx.mock
async def test_tiktok_stats(logged_in):
    respx.post(f"{TT}/video/list/").mock(return_value=httpx.Response(200, json={"data": {"videos": [
        {"id": "1", "title": "t", "view_count": 9, "like_count": 3, "comment_count": 1, "share_count": 2}]}, "error": {"code": "ok"}}))
    r = await tiktok.stats(recent=3)
    assert r["videos"][0]["shares"] == 2
    q = respx.post(f"{TT}/video/query/").mock(return_value=httpx.Response(200, json={"data": {"videos": []}, "error": {"code": "ok"}}))
    await tiktok.stats(["https://www.tiktok.com/@a/video/7123"])
    assert b'"7123"' in q.calls[0].request.content
    respx.post(f"{TT}/video/list/").mock(return_value=httpx.Response(200, json={"error": {"code": "scope_not_authorized", "message": "m"}}))
    with pytest.raises(ApiError, match="scope_not_authorized"):
        await tiktok.stats()


async def test_tiktok_dry_and_validation(logged_in, video):
    r = await tiktok.post_video(video, "t")
    assert r["dry_run"] and r["request_body"]["source_info"]["total_chunk_count"] == 1 and "audit" in r["warning"]
    with pytest.raises(StudioError):
        await tiktok.post_video(video, privacy_level="NOPE")
    with pytest.raises(StudioError, match="music_usage_confirmed"):
        await tiktok.post_video(video, dry_run=False, confirm=True)
    assert guard.check("tiktok", video)["used_24h"] == 0


@respx.mock
async def test_tiktok_post_chunks(logged_in, env):
    p = env / "t.mp4"; p.write_bytes(b"z" * (11 * 1024 * 1024))
    respx.post(f"{TT}/post/publish/creator_info/query/").mock(return_value=httpx.Response(200, json={"data": {"privacy_level_options": ["SELF_ONLY"]}}))
    init = respx.post(f"{TT}/post/publish/video/init/").mock(return_value=httpx.Response(200, json={"data": {"publish_id": "P1", "upload_url": "https://up.tt/u"}, "error": {"code": "ok"}}))
    up = respx.put("https://up.tt/u").mock(return_value=httpx.Response(201))
    r = await tiktok.post_video(str(p), "t", music_usage_confirmed=True, dry_run=False, confirm=True, episode="ep2", chunk_size=5 * 1024 * 1024)
    assert r["publish_id"] == "P1" and len(up.calls) == 2  # 11MB/5MB -> 2청크(마지막에 잔여 병합)
    sizes = [int(c.request.headers["Content-Length"]) for c in up.calls]
    assert sum(sizes) == 11 * 1024 * 1024 and sizes[0] == 5 * 1024 * 1024
    assert up.calls[1].request.headers["Content-Range"].endswith(f"/{11*1024*1024}")
    assert b'"FILE_UPLOAD"' in init.calls[0].request.content
    assert store.load_map()["ep2"]["tiktok"] == "P1"


@respx.mock
async def test_tiktok_privacy_not_allowed_and_init_error(logged_in, video):
    respx.post(f"{TT}/post/publish/creator_info/query/").mock(return_value=httpx.Response(200, json={"data": {"privacy_level_options": ["SELF_ONLY"]}}))
    with pytest.raises(StudioError, match="허용"):
        await tiktok.post_video(video, privacy_level="PUBLIC_TO_EVERYONE", music_usage_confirmed=True, dry_run=False, confirm=True)
    respx.post(f"{TT}/post/publish/video/init/").mock(return_value=httpx.Response(200, json={"error": {"code": "unaudited_client_can_only_post_to_private_accounts", "message": "x"}}))
    with pytest.raises(ApiError, match="unaudited"):
        await tiktok.post_video(video, music_usage_confirmed=True, dry_run=False, confirm=True)
    assert guard.check("tiktok", video)["used_24h"] == 0


@respx.mock
async def test_tiktok_status(logged_in):
    respx.post(f"{TT}/post/publish/status/fetch/").mock(return_value=httpx.Response(200, json={"data": {"status": "PUBLISH_COMPLETE"}}))
    assert (await tiktok.status("P1"))["status"] == "PUBLISH_COMPLETE"


# ---- report ----
@respx.mock
async def test_report_by_map(logged_in):
    yt_mocks()
    respx.get(f"{G}/17841/media").mock(return_value=httpx.Response(200, json={"data": [{"id": "m1", "permalink": "https://www.instagram.com/reel/ABC/", "media_product_type": "REELS", "like_count": 1, "comments_count": 0}]}))
    respx.get(f"{G}/m1/insights").mock(return_value=httpx.Response(200, json={"data": [{"name": "views", "values": [{"value": 77}]}]}))
    respx.post(f"{TT}/video/query/").mock(return_value=httpx.Response(200, json={"data": {"videos": [{"id": "7123", "view_count": 5, "like_count": 1, "comment_count": 0, "share_count": 0}]}, "error": {"code": "ok"}}))
    report.add_mapping("ep1", {"youtube": "https://youtube.com/shorts/aaaaaaaaaaa", "instagram": "https://www.instagram.com/reel/ABC/", "tiktok": "https://tiktok.com/@a/video/7123"})
    out = await report.build()
    md = out["markdown"]
    assert "| ep1 | 100 | 10 | 2 | 71.2 | 77 |" in md and "| 5 | 1 | 0 | 0 |" in md.splitlines()[2]


async def test_report_without_login_lists_setup_needed(env):
    write_cfg()
    report.add_mapping("ep1", {"youtube": "aaaaaaaaaaa"})
    out = await report.build()
    assert "로그인" in out["markdown"] and "| ep1 | – |" in out["markdown"]


def test_mapping_validation(env):
    with pytest.raises(StudioError):
        report.add_mapping("a", {"vimeo": "x"})
    with pytest.raises(StudioError):
        report.add_mapping(" ", {"youtube": "x"})


@respx.mock
async def test_youtube_resumes_from_range(logged_in, env, monkeypatch):
    # 서버가 청크 일부만 받았다고(Range) 답하면 그 지점부터 다시 보낸다
    monkeypatch.setattr(youtube, "CHUNK", 400)
    p = env / "r.mp4"; p.write_bytes(b"z" * 1000)
    respx.post("https://www.googleapis.com/upload/youtube/v3/videos").mock(
        return_value=httpx.Response(200, headers={"Location": "https://up.example/s2"}))
    up = respx.put("https://up.example/s2").mock(side_effect=[
        httpx.Response(308, headers={"Range": "bytes=0-199"}), httpx.Response(308, headers={"Range": "bytes=0-599"}),
        httpx.Response(200, json={"id": "vidRRRRRRRR"})])
    r = await youtube.upload(str(p), "T", dry_run=False, confirm=True)
    assert r["video_id"] == "vidRRRRRRRR"
    assert [c.request.headers["Content-Range"] for c in up.calls] == ["bytes 0-399/1000", "bytes 200-599/1000", "bytes 600-999/1000"]


@respx.mock
async def test_tiktok_creator_info_body_error_blocks(logged_in, video):
    respx.post(f"{TT}/post/publish/creator_info/query/").mock(return_value=httpx.Response(
        200, json={"data": {}, "error": {"code": "spam_risk_too_many_posts", "message": "x"}}))
    init = respx.post(f"{TT}/post/publish/video/init/")
    with pytest.raises(ApiError, match="creator_info"):
        await tiktok.post_video(video, "t", dry_run=False, confirm=True, music_usage_confirmed=True)
    assert not init.called and guard.check("tiktok", video)["used_24h"] == 0


def test_duplicate_same_content_other_path(env, video):
    import shutil
    copy = env / "renamed_copy.mp4"; shutil.copy(video, copy)
    k = guard.check_and_reserve("instagram", video)
    guard.commit("instagram", k)
    with pytest.raises(LimitExceeded, match="중복"):
        guard.check_and_reserve("instagram", str(copy))


def test_concurrent_reserve_respects_limit(env, tmp_path):
    # 여러 프로세스가 동시에 예약해도 상한을 넘지 않는다(파일 잠금)
    import multiprocessing as mp
    write_cfg(daily_limits={"tiktok": 3})
    files = []
    for i in range(8):
        f = tmp_path / f"v{i}.mp4"; f.write_bytes(bytes([i]) * 100); files.append(str(f))
    ctx = mp.get_context("spawn")
    with ctx.Pool(8) as pool:
        res = pool.starmap(_reserve_worker, [(str(env / "home"), f) for f in files])
    assert sum(res) == 3


def _reserve_worker(home, f):
    import os
    os.environ["STUDIO_MCP_HOME"] = home
    from studio_mcp import guard as g
    from studio_mcp.errors import LimitExceeded as LE
    try:
        g.check_and_reserve("tiktok", f)
        return 1
    except LE:
        return 0
