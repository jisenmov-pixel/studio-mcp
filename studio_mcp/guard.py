"""게시 한도 보호: 롤링 24시간 상한 + 같은 내용 10분 중복 방지.

usage.json 구조:
  {"posts": [{"platform","ts","file","status"}], "calls": {"platform": {"YYYY-MM-DD": n}}}

모든 읽기-고치기-쓰기는 store.usage_lock()(fcntl) 안에서 한다 — 여러 세션이 서버를 따로 띄워도
한도·중복 검사가 경쟁 상태로 새지 않게. 실제 게시는 check_and_reserve()로 검사와 예약을 한 번에 한다.
"""
from __future__ import annotations

import hashlib
import os
import time

from .config import load_config
from .errors import LimitExceeded, StudioError
from .store import load_usage, save_usage, usage_lock

DAY = 86400
VIDEO_TYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}


def video_file(path: str) -> tuple[str, str]:
    """(실제 경로, MIME). 영상 확장자만 허용 — 토큰·키 같은 다른 파일이 실수나 프롬프트 주입으로 올라가지 않게.
    심볼릭 링크는 풀어서 실제 파일의 확장자로 판단한다."""
    p = os.path.realpath(os.path.expanduser(path))
    if not os.path.isfile(p):
        raise StudioError(f"파일 없음: {path}")
    mime = VIDEO_TYPES.get(os.path.splitext(p)[1].lower())
    if not mime:
        raise StudioError(f"영상 파일만 올릴 수 있음({', '.join(VIDEO_TYPES)}): {path}")
    if os.path.getsize(p) == 0:
        raise StudioError(f"빈 파일: {path}")
    return p, mime


def file_key(path: str) -> str:
    """파일 내용(sha256) 기준 키 — 같은 영상을 다른 경로·이름으로 복사해도 중복으로 잡는다."""
    rp = os.path.realpath(os.path.expanduser(path))
    h = hashlib.sha256()
    try:
        with open(rp, "rb") as f:
            for block in iter(lambda: f.read(1024 * 1024), b""):
                h.update(block)
    except OSError:
        h.update(("path:" + rp).encode())
    return h.hexdigest()[:16]


def _prune(u: dict, now: float) -> None:
    u["posts"] = [p for p in u.get("posts", []) if now - p["ts"] < DAY * 2]


def _check(u: dict, platform: str, key: str, now: float) -> dict:
    cfg = load_config()
    limit = int(cfg["daily_limits"].get(platform, 0))
    recent = [p for p in u.get("posts", []) if p["platform"] == platform and now - p["ts"] < DAY]
    win = int(cfg["duplicate_window_seconds"])
    for p in recent:
        if p["file"] == key and now - p["ts"] < win:
            raise LimitExceeded(
                f"중복 게시 차단: 같은 파일을 {platform}에 {int(now - p['ts'])}초 전에 이미 올렸음({win}초 이내 재게시 금지)")
    if len(recent) >= limit:
        raise LimitExceeded(f"{platform} 하루 게시 상한 {limit}건 도달(최근 24시간 {len(recent)}건). config.json의 daily_limits로 조정 가능")
    return {"used_24h": len(recent), "limit": limit, "remaining": limit - len(recent)}


def check(platform: str, path: str, now: float | None = None) -> dict:
    """한도·중복을 검사해 상태를 돌려준다(예약 안 함, dry_run용). 위반이면 LimitExceeded."""
    now = now or time.time()
    key = file_key(path)
    with usage_lock():
        u = load_usage()
        _prune(u, now)
        return _check(u, platform, key, now)


def check_and_reserve(platform: str, path: str, now: float | None = None) -> str:
    """검사와 예약을 잠금 안에서 한 번에(동시 호출 경쟁 방지). 예약 키를 돌려준다."""
    now = now or time.time()
    key = file_key(path)
    with usage_lock():
        u = load_usage()
        _prune(u, now)
        _check(u, platform, key, now)
        u.setdefault("posts", []).append({"platform": platform, "ts": now, "file": key, "status": "reserved"})
        save_usage(u)
    return key


def reserve(platform: str, path: str, now: float | None = None) -> str:
    """검사 없이 예약만(시험·내부용). 게시 코드는 check_and_reserve를 쓴다."""
    now = now or time.time()
    key = file_key(path)
    with usage_lock():
        u = load_usage()
        _prune(u, now)
        u.setdefault("posts", []).append({"platform": platform, "ts": now, "file": key, "status": "reserved"})
        save_usage(u)
    return key


def release(platform: str, key: str) -> None:
    """게시 시작 전에 실패했을 때 예약을 되돌린다."""
    with usage_lock():
        u = load_usage()
        for i in range(len(u.get("posts", [])) - 1, -1, -1):
            p = u["posts"][i]
            if p["platform"] == platform and p["file"] == key and p["status"] == "reserved":
                del u["posts"][i]
                break
        save_usage(u)


def commit(platform: str, key: str) -> None:
    with usage_lock():
        u = load_usage()
        for p in reversed(u.get("posts", [])):
            if p["platform"] == platform and p["file"] == key and p["status"] == "reserved":
                p["status"] = "posted"
                break
        save_usage(u)


def count_call(platform: str, now: float | None = None) -> None:
    now = now or time.time()
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    with usage_lock():
        u = load_usage()
        c = u.setdefault("calls", {}).setdefault(platform, {})
        c[day] = c.get(day, 0) + 1
        for d in sorted(c)[:-14]:
            del c[d]
        save_usage(u)
