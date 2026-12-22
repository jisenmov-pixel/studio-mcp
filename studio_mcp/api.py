"""HTTP 호출 공통부. 호출 횟수를 usage.json에 기록하고, 오류 메시지에서 비밀값을 가린다."""
from __future__ import annotations

import logging
import re

import httpx

from . import guard
from .errors import ApiError

# httpx는 INFO 로그에 전체 URL(쿼리의 access_token·client_secret 포함)을 남긴다. FastMCP가 루트 로거를
# INFO로 켜므로 그대로 두면 MCP 클라이언트 로그 파일에 토큰이 남는다 → WARNING 이상만 남김.
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)

# 이름=값 형태(…token, …secret, verifier, client_key, code, Bearer/OAuth 헤더). 값에 %(URL 인코딩)·|(Meta 앱 토큰)도 포함.
_SECRET = re.compile(
    r"(\b[\w-]*(?:token|secret|verifier)|\bclient_key|\bcode|\bsig|Bearer|OAuth)"
    r"([=\s:\"'&]+)[A-Za-z0-9._\-~/+%|=]{8,}", re.I)
# 이름 없이 맨 값으로 나온 경우: Google(ya29., 1//), Meta(EAA…), TikTok(act./rft.)
_BARE = re.compile(r"(?:\bya29\.[\w\-.]{10,}|\b1//[\w\-]{10,}|\bEAA[A-Za-z0-9]{20,}|\b(?:act|rft)\.[\w\-.!]{10,})")


def scrub(text: str) -> str:
    text = _SECRET.sub(lambda m: m.group(1) + "=***", str(text))
    return _BARE.sub("***", text)[:400]


async def request(platform: str, method: str, url: str, *, ok=(200, 201, 202, 204, 206, 308), **kw) -> httpx.Response:
    kw.setdefault("timeout", 120)
    try:
        async with httpx.AsyncClient() as c:
            r = await c.request(method, url, **kw)
    except Exception as e:  # 예외 문자열에 URL(쿼리의 access_token)이 들어갈 수 있어 형식 이름만 남김
        raise ApiError(f"{platform} 네트워크 오류: {type(e).__name__}") from None
    try:
        guard.count_call(platform)
    except Exception:
        pass
    if r.status_code not in ok:
        raise ApiError(f"{platform} API 오류 {r.status_code}: {scrub(r.text)}")
    return r


def jget(r: httpx.Response) -> dict:
    try:
        return r.json()
    except ValueError:
        return {}
