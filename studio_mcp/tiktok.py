"""TikTok: 성과 조회 + Direct Post(FILE_UPLOAD 청크).

공식 문서
- Direct Post 레퍼런스(init, post_info, source_info, 비심사 앱은 비공개만):
  https://developers.tiktok.com/doc/content-posting-api-reference-direct-post
- 파일 전송(PUT, Content-Range, 청크 5MB 이상, 마지막 청크에 잔여 병합, 206/201):
  https://developers.tiktok.com/doc/content-posting-api-media-transfer-guide
- creator_info 조회 POST /v2/post/publish/creator_info/query/ :
  https://developers.tiktok.com/doc/content-posting-api-reference-query-creator-info
- 상태 조회 POST /v2/post/publish/status/fetch/ : https://developers.tiktok.com/doc/content-posting-api-reference-get-video-status
- 영상 목록 POST /v2/video/list/ (max_count<=20), 조회 POST /v2/video/query/ (video.list 범위):
  https://developers.tiktok.com/doc/tiktok-api-v2-video-list , https://developers.tiktok.com/doc/tiktok-api-v2-video-query
- init 호출 한도: 사용자 토큰당 분당 6회
"""
from __future__ import annotations

import math
import os
import re

from . import guard, store
from .api import jget, request
from .errors import ApiError, StudioError
from .oauth import get_token

BASE = "https://open.tiktokapis.com/v2"
MIN_CHUNK = 5 * 1024 * 1024
MAX_CHUNK = 64 * 1024 * 1024
DEFAULT_CHUNK = 10 * 1024 * 1024
FIELDS = "id,title,create_time,share_url,view_count,like_count,comment_count,share_count"
PRIVACY = ("PUBLIC_TO_EVERYONE", "MUTUAL_FOLLOW_FRIENDS", "FOLLOWER_OF_CREATOR", "SELF_ONLY")

AUDIT_WARNING = ("API 심사(audit) 전 앱은 비공개 계정에만 게시 가능(unaudited_client_can_only_post_to_private_accounts). "
                 "심사 전에는 SELF_ONLY 로만 올라갑니다(SETUP.md 3장).")


def extract_id(s: str) -> str:
    m = re.search(r"/video/(\d+)", s)
    return m.group(1) if m else s.strip()


def _h(tok):
    return {"Authorization": f"Bearer {tok['access_token']}", "Content-Type": "application/json; charset=UTF-8"}


def chunk_plan(size: int, chunk_size: int = DEFAULT_CHUNK) -> tuple[int, int]:
    """(chunk_size, total_chunk_count). 5MB 미만 영상은 1청크, 잔여 바이트는 마지막 청크에 병합."""
    if size < MIN_CHUNK:
        return size, 1
    cs = min(max(chunk_size, MIN_CHUNK), MAX_CHUNK)
    return cs, max(1, math.floor(size / cs))


async def stats(video_ids: list[str] | None = None, recent: int = 0) -> dict:
    tok = await get_token("tiktok")
    if video_ids:
        r = await request("tiktok", "POST", f"{BASE}/video/query/", params={"fields": FIELDS}, headers=_h(tok),
                          json={"filters": {"video_ids": [extract_id(v) for v in video_ids][:20]}})
    else:
        r = await request("tiktok", "POST", f"{BASE}/video/list/", params={"fields": FIELDS}, headers=_h(tok),
                          json={"max_count": min(max(recent or 10, 1), 20)})
    j = jget(r)
    err = j.get("error", {})
    if err.get("code") not in (None, "ok"):
        raise ApiError(f"tiktok 오류 {err.get('code')}: {err.get('message')}")
    vids = [{"id": v["id"], "title": (v.get("title") or "")[:60], "url": v.get("share_url"),
             "views": v.get("view_count"), "likes": v.get("like_count"),
             "comments": v.get("comment_count"), "shares": v.get("share_count")}
            for v in j.get("data", {}).get("videos", [])]
    return {"platform": "tiktok", "videos": vids}


async def post_video(path: str, title: str = "", privacy_level: str = "SELF_ONLY", disable_comment: bool = False,
                     disable_duet: bool = False, disable_stitch: bool = False, is_aigc: bool = False,
                     music_usage_confirmed: bool = False, confirm: bool = False, dry_run: bool = True,
                     episode: str | None = None, chunk_size: int = DEFAULT_CHUNK) -> dict:
    p, mime = guard.video_file(path)
    if privacy_level not in PRIVACY:
        raise StudioError(f"privacy_level 은 {PRIVACY} 중 하나")
    if len(title.encode("utf-16-le")) // 2 > 2200:
        raise StudioError("title 은 2200자 이하")
    lim = guard.check("tiktok", p)
    size = os.path.getsize(p)
    cs, n = chunk_plan(size, chunk_size)
    body = {"post_info": {"title": title, "privacy_level": privacy_level, "disable_duet": disable_duet,
                          "disable_comment": disable_comment, "disable_stitch": disable_stitch,
                          "brand_content_toggle": False, "brand_organic_toggle": False, "is_aigc": is_aigc},
            "source_info": {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": cs, "total_chunk_count": n}}
    plan = {"platform": "tiktok", "file": p, "size_bytes": size, "request_body": body, "limit": lim, "warning": AUDIT_WARNING,
            "music_usage_confirmation": "TikTok 정책상 게시 전 '음악 사용 확인'에 동의해야 함 — music_usage_confirmed=true 로 동의를 표시"}
    if dry_run or not confirm:
        return {**plan, "dry_run": True, "note": "실제 게시 안 함. 하려면 dry_run=false, confirm=true, music_usage_confirmed=true 를 주세요."}
    if not music_usage_confirmed:
        raise StudioError("music_usage_confirmed=true 가 필요함(TikTok 음악 사용 확인 동의). 동의 여부를 사용자에게 확인하세요")
    tok = await get_token("tiktok")
    # 계정이 허용하는 공개 범위인지 확인
    r = await request("tiktok", "POST", f"{BASE}/post/publish/creator_info/query/", headers=_h(tok), json={})
    ci = jget(r)
    if (ci.get("error") or {}).get("code") not in (None, "ok"):  # 200이어도 본문 오류(spam_risk_too_many_posts 등)
        raise ApiError(f"tiktok creator_info 오류 {ci['error'].get('code')}: {ci['error'].get('message')} — 지금은 게시할 수 없음")
    allowed = (ci.get("data") or {}).get("privacy_level_options")
    if allowed is not None and privacy_level not in allowed:
        raise StudioError(f"이 계정에서 허용되는 공개 범위: {allowed}")
    key = guard.check_and_reserve("tiktok", p)
    try:
        r = await request("tiktok", "POST", f"{BASE}/post/publish/video/init/", headers=_h(tok), json=body)
        j = jget(r)
        if j.get("error", {}).get("code") not in (None, "ok"):
            raise ApiError(f"tiktok init 오류 {j['error'].get('code')}: {j['error'].get('message')}")
        url = j["data"]["upload_url"]; pid = j["data"]["publish_id"]
    except Exception:
        guard.release("tiktok", key)
        raise
    with open(p, "rb") as f:
        off = 0
        for i in range(n):
            data = f.read(cs if i < n - 1 else size - off)
            end = off + len(data) - 1
            await request("tiktok", "PUT", url, content=data, ok=(201, 206), headers={
                "Content-Type": mime, "Content-Length": str(len(data)),
                "Content-Range": f"bytes {off}-{end}/{size}"}, timeout=900)
            off = end + 1
    guard.commit("tiktok", key)
    store.record_post(episode, "tiktok", pid)
    return {**plan, "dry_run": False, "publish_id": pid}


async def status(publish_id: str) -> dict:
    tok = await get_token("tiktok")
    r = await request("tiktok", "POST", f"{BASE}/post/publish/status/fetch/", headers=_h(tok), json={"publish_id": publish_id})
    d = jget(r).get("data", {})
    return {"platform": "tiktok", "publish_id": publish_id, "status": d.get("status"),
            "fail_reason": d.get("fail_reason"), "post_ids": d.get("publicaly_available_post_id") or d.get("publicly_available_post_id")}
