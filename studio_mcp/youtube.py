"""YouTube: 성과 조회 + resumable 업로드.

공식 문서
- videos.insert(업로드, 2026 기준 '업로드 전용 버킷' 1단위/회·기본 하루 100회·분당 100회):  https://developers.google.com/youtube/v3/docs/videos/insert
- 재개 가능 업로드 프로토콜:                              https://developers.google.com/youtube/v3/guides/using_resumable_upload_protocol
- 쿼터 계산:                                              https://developers.google.com/youtube/v3/determine_quota_cost
- videos.list / channels.list / playlistItems.list:      https://developers.google.com/youtube/v3/docs/videos/list
- Analytics reports.query(averageViewPercentage):         https://developers.google.com/youtube/analytics/reference/reports/query
- 심사 전(미확인) API 프로젝트의 업로드는 비공개로 잠김: https://support.google.com/youtube/contact/yt_api_form
- containsSyntheticMedia: videos 리소스 status.containsSyntheticMedia
"""
from __future__ import annotations

import datetime as dt
import os
import re

from . import guard, store
from .api import jget, request
from .errors import ApiError, StudioError
from .oauth import get_token

API = "https://www.googleapis.com/youtube/v3"
UPLOAD = "https://www.googleapis.com/upload/youtube/v3/videos"
ANALYTICS = "https://youtubeanalytics.googleapis.com/v2/reports"
CHUNK = 8 * 1024 * 1024  # 256KiB의 배수여야 함

AUDIT_WARNING = ("API 심사(Audit) 전 프로젝트로 올린 영상은 공개 범위가 비공개로 강제됩니다. "
                 "공개/일부공개는 YouTube API 서비스 심사 통과 후에만 유지됩니다(SETUP.md 1장).")


def extract_id(s: str) -> str:
    m = re.search(r"(?:v=|shorts/|youtu\.be/|embed/)([A-Za-z0-9_-]{11})", s)
    return m.group(1) if m else s.strip()


def _h(tok):
    return {"Authorization": f"Bearer {tok['access_token']}"}


async def recent_ids(tok, n: int) -> list[str]:
    r = await request("youtube", "GET", f"{API}/channels", params={"part": "contentDetails", "mine": "true"}, headers=_h(tok))
    items = jget(r).get("items", [])
    if not items:
        raise ApiError("youtube 채널을 찾지 못함")
    up = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    r = await request("youtube", "GET", f"{API}/playlistItems", params={
        "part": "contentDetails", "playlistId": up, "maxResults": min(max(n, 1), 50)}, headers=_h(tok))
    return [i["contentDetails"]["videoId"] for i in jget(r).get("items", [])][:n]


async def stats(video_ids: list[str] | None = None, recent: int = 0, days: int = 90) -> dict:
    tok = await get_token("youtube")
    ids = [extract_id(v) for v in (video_ids or [])]
    if not ids:
        ids = await recent_ids(tok, recent or 10)
    if not ids:
        return {"platform": "youtube", "videos": []}
    r = await request("youtube", "GET", f"{API}/videos", params={
        "part": "snippet,statistics", "id": ",".join(ids[:50])}, headers=_h(tok))
    rows = {}
    for it in jget(r).get("items", []):
        st = it.get("statistics", {})
        rows[it["id"]] = {"id": it["id"], "title": it["snippet"]["title"], "published": it["snippet"]["publishedAt"],
                          "views": int(st.get("viewCount", 0)), "likes": int(st.get("likeCount", 0)),
                          "comments": int(st.get("commentCount", 0)), "avg_view_pct": None}
    notes = []
    if rows:
        end = dt.date.today(); start = end - dt.timedelta(days=days)
        try:
            r = await request("youtube", "GET", ANALYTICS, params={
                "ids": "channel==MINE", "startDate": start.isoformat(), "endDate": end.isoformat(),
                "metrics": "views,averageViewPercentage", "dimensions": "video",
                "filters": "video==" + ",".join(rows)}, headers=_h(tok))
            for row in jget(r).get("rows", []):
                if row[0] in rows:
                    rows[row[0]]["avg_view_pct"] = round(float(row[2]), 1)
        except ApiError as e:
            notes.append(f"평균 시청 비율 조회 실패(Analytics 범위 확인): {e}")
    missing = [i for i in ids if i not in rows]
    if missing:
        notes.append(f"찾지 못한 영상: {missing}")
    return {"platform": "youtube", "videos": list(rows.values()), "notes": notes}


def _validate(title, privacy, category_id):
    if not title or len(title) > 100:
        raise StudioError("제목은 1~100자")
    if privacy not in ("private", "unlisted", "public"):
        raise StudioError("privacy 는 private|unlisted|public")
    if not str(category_id).isdigit():
        raise StudioError("category_id 는 숫자 문자열(예: '24' 엔터테인먼트, '20' 게임)")


async def upload(path: str, title: str, description: str = "", privacy: str = "private", category_id: str = "24",
                 contains_synthetic_media: bool = False, made_for_kids: bool = False, tags: list[str] | None = None,
                 shorts: bool = False, confirm: bool = False, dry_run: bool = True, episode: str | None = None) -> dict:
    p, mime = guard.video_file(path)
    _validate(title, privacy, category_id)
    if shorts and "#shorts" not in (title + description).lower():
        description = (description + "\n\n#Shorts").strip()
    body = {"snippet": {"title": title, "description": description, "categoryId": str(category_id),
                        **({"tags": tags} if tags else {})},
            "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": bool(made_for_kids),
                       "containsSyntheticMedia": bool(contains_synthetic_media)}}
    lim = guard.check("youtube", p)  # dry_run용 미리보기(예약은 실제 업로드 직전 잠금 안에서)
    size = os.path.getsize(p)
    plan = {"platform": "youtube", "file": p, "size_bytes": size, "request_body": body, "limit": lim,
            "quota": "업로드 전용 버킷 1회(기본 하루 100회)", "warning": AUDIT_WARNING}
    if dry_run or not confirm:
        return {**plan, "dry_run": True, "note": "실제 업로드 안 함. 하려면 dry_run=false 와 confirm=true 를 함께 주세요."}
    tok = await get_token("youtube")
    key = guard.check_and_reserve("youtube", p)
    try:
        r = await request("youtube", "POST", UPLOAD, params={"uploadType": "resumable", "part": "snippet,status"},
                          headers={**_h(tok), "X-Upload-Content-Length": str(size), "X-Upload-Content-Type": mime,
                                   "Content-Type": "application/json; charset=UTF-8"}, json=body)
        loc = r.headers.get("Location")
        if not loc:
            raise ApiError("youtube 업로드 세션 URL(Location) 없음")
    except Exception:
        guard.release("youtube", key)  # 세션 시작 전 실패 -> 한도 되돌림
        raise
    # 이후 실패는 예약 유지(중복·한도 보호): 이미 일부가 올라갔을 수 있음
    result = None
    with open(p, "rb") as f:
        off = 0
        stalls = 0
        while off < size:
            f.seek(off)
            chunk = f.read(CHUNK)
            end = off + len(chunk) - 1
            r = await request("youtube", "PUT", loc, content=chunk, headers={
                "Content-Length": str(len(chunk)), "Content-Range": f"bytes {off}-{end}/{size}",
                "Content-Type": mime}, timeout=600)
            if r.status_code in (200, 201):
                result = jget(r)
                break
            # 308: Range(bytes=0-N)가 서버가 실제 받은 끝. 없으면 아무것도 못 받은 것 → 거기서부터 다시 보냄
            m = re.match(r"bytes=0-(\d+)$", r.headers.get("Range", ""))
            new_off = int(m.group(1)) + 1 if m else 0
            stalls = stalls + 1 if new_off <= off else 0
            if stalls >= 3:
                raise ApiError("youtube 업로드가 진행되지 않음(308 Range 정체) — post_status로 확인하세요")
            off = new_off
    if not result or "id" not in result:
        raise ApiError("youtube 업로드가 완료 응답 없이 끝남 — post_status로 확인하세요")
    guard.commit("youtube", key)
    store.record_post(episode, "youtube", result["id"])
    return {**plan, "dry_run": False, "video_id": result["id"], "url": f"https://youtube.com/shorts/{result['id']}",
            "privacy_status": result.get("status", {}).get("privacyStatus")}


async def status(video_id: str) -> dict:
    tok = await get_token("youtube")
    vid = extract_id(video_id)
    r = await request("youtube", "GET", f"{API}/videos", params={"part": "status,processingDetails", "id": vid}, headers=_h(tok))
    items = jget(r).get("items", [])
    if not items:
        raise ApiError("영상을 찾지 못함")
    it = items[0]
    return {"platform": "youtube", "id": vid, "privacy": it["status"].get("privacyStatus"),
            "upload_status": it["status"].get("uploadStatus"),
            "processing": it.get("processingDetails", {}).get("processingStatus")}
