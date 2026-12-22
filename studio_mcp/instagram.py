"""Instagram 릴스: 성과 조회 + 로컬 파일 resumable 게시.

공식 문서 (2026-12 확인)
- 콘텐츠 게시(릴스 컨테이너/rupload/media_publish/한도 100건·24h):
  https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/content-publishing
  * 로컬 파일 직접 업로드(resumable)는 'Facebook Login for Business' 앱(graph.facebook.com + rupload.facebook.com)만 지원.
    Instagram Login 방식은 공개 URL(video_url)이 필요 -> 이 구현은 Facebook 로그인 + resumable 사용.
  * POST /{ig_user_id}/media {media_type:REELS, upload_type:resumable}
    -> POST https://rupload.facebook.com/ig-api-upload/{ver}/{container_id} (Authorization: OAuth <token>, offset, file_size)
    -> GET /{container_id}?fields=status_code (FINISHED까지) -> POST /{ig_user_id}/media_publish {creation_id}
- 인사이트(views/reach/shares/saved...): https://developers.facebook.com/docs/instagram-platform/reference/instagram-media/insights
- 게시 한도 조회: GET /{ig_user_id}/content_publishing_limit
"""
from __future__ import annotations

import asyncio
import os
import re

from . import guard, store
from .api import jget, request
from .config import load_config
from .errors import ApiError, StudioError
from .oauth import get_token

POLL_INTERVAL = 5.0  # 시험에서 0으로 바꿈
POLL_MAX = 60


def _base(cfg):
    return f"https://graph.facebook.com/{cfg['instagram']['graph_version']}"


def shortcode(s: str) -> str | None:
    m = re.search(r"instagram\.com/(?:[\w.]+/)?(?:reel|reels|p)/([A-Za-z0-9_-]+)", s)
    return m.group(1) if m else None


async def stats(media_ids: list[str] | None = None, recent: int = 0) -> dict:
    cfg = load_config(); tok = await get_token("instagram"); base = _base(cfg)
    a = {"access_token": tok["access_token"]}
    fields = "id,caption,permalink,media_product_type,like_count,comments_count,timestamp"
    items = []
    notes = []
    if media_ids:
        wanted_sc = {shortcode(m) or m for m in media_ids}
        r = await request("instagram", "GET", f"{base}/{tok['ig_user_id']}/media", params={"fields": fields, "limit": 50, **a})
        for m in jget(r).get("data", []):
            sc = shortcode(m.get("permalink", ""))
            if m["id"] in wanted_sc or sc in wanted_sc:
                items.append(m)
        found = {m["id"] for m in items} | {shortcode(m.get("permalink", "")) for m in items}
        missing = [m for m in media_ids if (shortcode(m) or m) not in found]
        if missing:
            notes.append(f"최근 50개 안에서 찾지 못함: {missing}")
    else:
        r = await request("instagram", "GET", f"{base}/{tok['ig_user_id']}/media", params={"fields": fields, "limit": min(max(recent or 10, 1), 50), **a})
        items = [m for m in jget(r).get("data", []) if m.get("media_product_type") in ("REELS", None)][: recent or 10]
    out = []
    for m in items:
        row = {"id": m["id"], "url": m.get("permalink"), "caption": (m.get("caption") or "")[:60], "timestamp": m.get("timestamp"),
               "views": None, "likes": m.get("like_count"), "comments": m.get("comments_count"), "shares": None, "saves": None}
        try:
            r = await request("instagram", "GET", f"{base}/{m['id']}/insights", params={"metric": "views,shares,saved", **a})
            for d in jget(r).get("data", []):
                v = d["values"][0]["value"] if d.get("values") else None
                row[{"views": "views", "shares": "shares", "saved": "saves"}.get(d["name"], d["name"])] = v
        except ApiError as e:
            notes.append(f"{m['id']} 인사이트 실패: {e}")
        out.append(row)
    return {"platform": "instagram", "reels": out, "notes": notes}


async def post_reel(path: str, caption: str = "", share_to_feed: bool = True, confirm: bool = False,
                    dry_run: bool = True, episode: str | None = None) -> dict:
    p, _ = guard.video_file(path)
    if len(caption) > 2200:
        raise StudioError("캡션은 2200자 이하")
    lim = guard.check("instagram", p)
    size = os.path.getsize(p)
    plan = {"platform": "instagram", "file": p, "size_bytes": size, "limit": lim,
            "method": "resumable(rupload.facebook.com) — 공개 URL 불필요",
            "request": {"media_type": "REELS", "upload_type": "resumable", "caption": caption, "share_to_feed": share_to_feed},
            "warning": "앱이 개발 모드면 앱 역할(관리자/테스터) 계정에만 게시됩니다. 심사 통과 전 제한이 있을 수 있음(SETUP.md 2장)."}
    if dry_run or not confirm:
        return {**plan, "dry_run": True, "note": "실제 게시 안 함. 하려면 dry_run=false 와 confirm=true 를 함께 주세요."}
    cfg = load_config(); tok = await get_token("instagram"); base = _base(cfg); v = cfg["instagram"]["graph_version"]
    key = guard.check_and_reserve("instagram", p)
    try:
        r = await request("instagram", "POST", f"{base}/{tok['ig_user_id']}/media", data={
            "media_type": "REELS", "upload_type": "resumable", "caption": caption,
            "share_to_feed": str(bool(share_to_feed)).lower(), "access_token": tok["access_token"]})
        cid = jget(r).get("id")
        if not cid:
            raise ApiError("instagram 컨테이너 생성 응답에 id 없음")
    except Exception:
        guard.release("instagram", key)
        raise
    with open(p, "rb") as f:
        data = f.read()
    r = await request("instagram", "POST", f"https://rupload.facebook.com/ig-api-upload/{v}/{cid}", content=data,
                      headers={"Authorization": f"OAuth {tok['access_token']}", "offset": "0", "file_size": str(size)}, timeout=900)
    if not jget(r).get("success", True):
        raise ApiError("instagram rupload 실패")
    state = None
    for _ in range(POLL_MAX):
        r = await request("instagram", "GET", f"{base}/{cid}", params={"fields": "status_code", "access_token": tok["access_token"]})
        state = jget(r).get("status_code")
        if state in ("FINISHED", "ERROR", "EXPIRED"):
            break
        await asyncio.sleep(POLL_INTERVAL)
    if state != "FINISHED":
        raise ApiError(f"instagram 처리 상태 {state} — 게시하지 않음(container {cid}). post_status로 확인")
    r = await request("instagram", "POST", f"{base}/{tok['ig_user_id']}/media_publish", data={
        "creation_id": cid, "access_token": tok["access_token"]})
    mid = jget(r).get("id")
    guard.commit("instagram", key)
    store.record_post(episode, "instagram", mid)
    return {**plan, "dry_run": False, "media_id": mid, "container_id": cid}


async def status(container_or_media_id: str) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9_]+", container_or_media_id):  # URL 경로에 들어가므로 다른 API 경로로 바뀌지 않게
        raise StudioError("instagram id 형식이 아님(container/media id)")
    cfg = load_config(); tok = await get_token("instagram")
    r = await request("instagram", "GET", f"{_base(cfg)}/{container_or_media_id}",
                      params={"fields": "status_code", "access_token": tok["access_token"]})
    return {"platform": "instagram", "id": container_or_media_id, "status_code": jget(r).get("status_code")}
