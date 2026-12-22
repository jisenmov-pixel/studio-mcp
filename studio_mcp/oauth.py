"""로컬 OAuth(localhost 리디렉션, PKCE) + 토큰 자동 갱신.

공식 문서
- Google(데스크톱 앱 / 루프백):   https://developers.google.com/identity/protocols/oauth2/native-app
- Meta Facebook 로그인(수동 흐름): https://developers.facebook.com/docs/facebook-login/guides/advanced/manual-flow
- Instagram 장기 토큰:            https://developers.facebook.com/docs/facebook-login/guides/access-tokens/get-long-lived
- TikTok Login Kit(데스크톱):     https://developers.tiktok.com/doc/login-kit-desktop , https://developers.tiktok.com/doc/oauth-user-access-token-management
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import secrets
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

from . import store
from .api import jget, request
from .config import load_config, redirect_uri
from .errors import ApiError, SetupNeeded, StudioError

PLATFORMS = ("youtube", "instagram", "tiktok")

YT_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]
IG_SCOPES = ["instagram_basic", "instagram_content_publish", "instagram_manage_insights",
             "pages_show_list", "pages_read_engagement", "business_management"]
TT_SCOPES = ["user.info.basic", "video.list", "video.publish"]


def setup_hint(platform: str) -> str | None:
    """필요한 설정이 비어 있으면 정확한 할 일을 돌려준다. 다 있으면 None."""
    cfg = load_config()
    if platform == "youtube":
        c = cfg["youtube"]
        if not (c["client_id"] and c["client_secret"]):
            return ("~/.studio-mcp/config.json 의 youtube.client_id / youtube.client_secret 을 채우세요 "
                    "(구글 클라우드 > 사용자 인증 정보 > OAuth 클라이언트 ID(데스크톱 앱)). SETUP.md 1장 참고")
    elif platform == "instagram":
        c = cfg["instagram"]
        if not (c["app_id"] and c["app_secret"]):
            return ("~/.studio-mcp/config.json 의 instagram.app_id / instagram.app_secret 을 채우세요 "
                    "(Meta 개발자 앱, Facebook 로그인 사용, 리디렉션 URI 등록). SETUP.md 2장 참고")
    elif platform == "tiktok":
        c = cfg["tiktok"]
        if not (c["client_key"] and c["client_secret"]):
            return ("~/.studio-mcp/config.json 의 tiktok.client_key / tiktok.client_secret 을 채우세요 "
                    "(TikTok 개발자 앱 + Content Posting API + Login Kit). SETUP.md 3장 참고")
    else:
        raise StudioError(f"알 수 없는 플랫폼: {platform} (youtube|instagram|tiktok)")
    return None


def _pkce() -> tuple[str, str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    digest = hashlib.sha256(verifier.encode()).digest()
    b64 = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return verifier, b64, digest.hex()  # (verifier, base64url challenge, hex challenge[TikTok용])


def build_auth_url(platform: str, state: str, challenge_b64: str, challenge_hex: str) -> str:
    cfg = load_config()
    ru = redirect_uri(cfg)
    if platform == "youtube":
        q = {"client_id": cfg["youtube"]["client_id"], "redirect_uri": ru, "response_type": "code",
             "scope": " ".join(YT_SCOPES), "access_type": "offline", "prompt": "consent",
             "state": state, "code_challenge": challenge_b64, "code_challenge_method": "S256"}
        return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(q)
    if platform == "instagram":
        v = cfg["instagram"]["graph_version"]
        q = {"client_id": cfg["instagram"]["app_id"], "redirect_uri": ru, "state": state,
             "response_type": "code", "scope": ",".join(IG_SCOPES)}
        return f"https://www.facebook.com/{v}/dialog/oauth?" + urlencode(q)
    q = {"client_key": cfg["tiktok"]["client_key"], "redirect_uri": ru, "response_type": "code",
         "scope": ",".join(TT_SCOPES), "state": state, "code_challenge": challenge_hex,
         "code_challenge_method": "S256"}
    return "https://www.tiktok.com/v2/auth/authorize/?" + urlencode(q)


def _wait_for_code(port: int, state: str, timeout: float, on_ready=None) -> str:
    """127.0.0.1에서만 콜백을 받는다. on_ready는 포트를 확보한 뒤 호출된다(브라우저는 그때 연다)."""
    result: dict = {}

    class H(BaseHTTPRequestHandler):
        timeout = 5  # 요청을 보내지 않는 연결(브라우저 사전 연결 등)이 서버를 멈추지 않게

        def do_GET(self):  # noqa: N802
            q = parse_qs(urlparse(self.path).query)
            if urlparse(self.path).path != "/callback":
                self.send_response(404); self.end_headers(); return
            if not secrets.compare_digest(q.get("state", [""])[0].encode(), state.encode()):
                # 이 로그인의 응답이 아님(다른 페이지가 보낸 요청일 수 있음) → 무시하고 계속 기다림
                self.send_response(400); self.end_headers(); return
            if q.get("code", [""])[0]:
                result["code"] = q["code"][0]
                msg = "승인을 받았습니다. 이 창을 닫고 터미널/클라이언트에서 결과를 확인하세요."
            else:
                result["error"] = q.get("error", ["응답에 code 없음"])[0][:200]
                msg = "로그인이 완료되지 않았습니다. 이 창을 닫고 다시 시도하세요."
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(f"<h3>{msg}</h3>".encode())

        def log_message(self, *a):  # 로그에 code가 남지 않게
            pass

    try:
        srv = HTTPServer(("127.0.0.1", port), H)
    except OSError as e:
        raise StudioError(f"로그인 콜백 포트 {port}를 열 수 없음({e.strerror}). 다른 로그인이 진행 중인지 확인하세요") from None
    try:
        srv.timeout = 1
        if on_ready:
            on_ready()
        end = time.time() + timeout
        while not result and time.time() < end:
            srv.handle_request()
    finally:
        srv.server_close()
    if "error" in result:
        raise StudioError(f"로그인 실패: {result['error']}")
    if not result.get("code"):
        raise StudioError("로그인 시간 초과(브라우저에서 승인하지 않음)")
    return result["code"]


async def exchange_code(platform: str, code: str, verifier: str) -> dict:
    cfg = load_config()
    ru = redirect_uri(cfg)
    now = time.time()
    if platform == "youtube":
        c = cfg["youtube"]
        r = await request("youtube", "POST", "https://oauth2.googleapis.com/token", data={
            "client_id": c["client_id"], "client_secret": c["client_secret"], "code": code,
            "code_verifier": verifier, "grant_type": "authorization_code", "redirect_uri": ru})
        j = jget(r)
        return {"access_token": j["access_token"], "refresh_token": j.get("refresh_token"),
                "expires_at": now + int(j.get("expires_in", 3600))}
    if platform == "tiktok":
        c = cfg["tiktok"]
        r = await request("tiktok", "POST", "https://open.tiktokapis.com/v2/oauth/token/", data={
            "client_key": c["client_key"], "client_secret": c["client_secret"], "code": code,
            "grant_type": "authorization_code", "redirect_uri": ru, "code_verifier": verifier},
            headers={"Content-Type": "application/x-www-form-urlencoded"})
        j = jget(r)
        if "access_token" not in j:
            raise ApiError(f"tiktok 토큰 교환 실패: {j.get('error_description') or j.get('error')}")
        return {"access_token": j["access_token"], "refresh_token": j.get("refresh_token"),
                "expires_at": now + int(j.get("expires_in", 86400)), "open_id": j.get("open_id")}
    # instagram: Facebook 로그인 -> 장기 사용자 토큰 -> 페이지 토큰(만료 없음) + ig_user_id
    c = cfg["instagram"]; v = c["graph_version"]
    base = f"https://graph.facebook.com/{v}"
    r = await request("instagram", "GET", f"{base}/oauth/access_token", params={
        "client_id": c["app_id"], "client_secret": c["app_secret"], "redirect_uri": ru, "code": code})
    short = jget(r)["access_token"]
    r = await request("instagram", "GET", f"{base}/oauth/access_token", params={
        "grant_type": "fb_exchange_token", "client_id": c["app_id"], "client_secret": c["app_secret"],
        "fb_exchange_token": short})
    long_tok = jget(r)["access_token"]
    r = await request("instagram", "GET", f"{base}/me/accounts", params={
        "fields": "id,name,access_token,instagram_business_account", "access_token": long_tok})
    for page in jget(r).get("data", []):
        iga = page.get("instagram_business_account")
        if iga and (not c["ig_user_id"] or c["ig_user_id"] == iga["id"]):
            return {"access_token": page["access_token"], "refresh_token": None, "expires_at": None,
                    "ig_user_id": iga["id"], "page_id": page["id"]}
    raise SetupNeeded("연결된 Instagram 비즈니스/크리에이터 계정이 있는 Facebook 페이지를 찾지 못함. "
                      "인스타 계정을 페이지에 연결하고 로그인 때 그 페이지를 선택하세요(SETUP.md 2장)")


async def login(platform: str, timeout: float = 300, open_browser: bool = True, on_url=None) -> dict:
    hint = setup_hint(platform)
    if hint:
        raise SetupNeeded(hint)
    cfg = load_config()
    verifier, ch_b64, ch_hex = _pkce()
    state = secrets.token_urlsafe(16)
    url = build_auth_url(platform, state, ch_b64, ch_hex)

    def ready():
        if on_url:
            on_url(url)
        if open_browser:
            webbrowser.open(url)

    code = await asyncio.to_thread(_wait_for_code, int(cfg["oauth_port"]), state, timeout, ready)
    tok = await exchange_code(platform, code, verifier)
    store.save_token(platform, tok)
    return {"platform": platform, "saved": True, "expires_at": tok.get("expires_at")}


async def refresh(platform: str, tok: dict) -> dict:
    cfg = load_config()
    now = time.time()
    if not tok.get("refresh_token"):
        raise SetupNeeded(f"{platform} 토큰이 만료됐고 갱신 토큰이 없음. auth_login('{platform}')을 다시 하세요")
    if platform == "youtube":
        c = cfg["youtube"]
        try:
            r = await request("youtube", "POST", "https://oauth2.googleapis.com/token", data={
                "client_id": c["client_id"], "client_secret": c["client_secret"],
                "refresh_token": tok["refresh_token"], "grant_type": "refresh_token"})
        except ApiError as e:
            if "invalid_grant" in str(e):
                raise SetupNeeded("youtube 갱신 토큰 만료/철회(invalid_grant). 구글 앱이 '테스트' 상태면 7일마다 만료됨 — "
                                  "auth_login('youtube')을 다시 하거나 OAuth 동의 화면을 '프로덕션'으로 게시하세요") from None
            raise
        j = jget(r)
        new = {**tok, "access_token": j["access_token"], "expires_at": now + int(j.get("expires_in", 3600))}
    elif platform == "tiktok":
        c = cfg["tiktok"]
        r = await request("tiktok", "POST", "https://open.tiktokapis.com/v2/oauth/token/", data={
            "client_key": c["client_key"], "client_secret": c["client_secret"],
            "grant_type": "refresh_token", "refresh_token": tok["refresh_token"]},
            headers={"Content-Type": "application/x-www-form-urlencoded"})
        j = jget(r)
        if "access_token" not in j:
            raise SetupNeeded("tiktok 갱신 실패 — auth_login('tiktok')을 다시 하세요")
        new = {**tok, "access_token": j["access_token"], "refresh_token": j.get("refresh_token", tok["refresh_token"]),
               "expires_at": now + int(j.get("expires_in", 86400))}
    else:
        raise SetupNeeded("instagram 토큰은 갱신 불가 — auth_login('instagram')을 다시 하세요")
    store.save_token(platform, new)
    return new


async def get_token(platform: str) -> dict:
    """유효한 토큰 dict를 돌려준다(필요하면 자동 갱신). 없으면 SetupNeeded."""
    hint = setup_hint(platform)
    if hint:
        raise SetupNeeded(hint)
    tok = store.load_token(platform)
    if not tok:
        raise SetupNeeded(f"{platform} 로그인이 필요함: auth_login('{platform}') 또는 `python -m studio_mcp login {platform}`")
    exp = tok.get("expires_at")
    if exp is not None and exp - time.time() < 60:
        tok = await refresh(platform, tok)
    return tok


def status() -> dict:
    out = {}
    for p in PLATFORMS:
        tok = store.load_token(p)
        hint = setup_hint(p)
        if hint:
            out[p] = {"state": "설정 필요", "todo": hint}
        elif not tok:
            out[p] = {"state": "로그인 필요", "todo": f"auth_login('{p}')"}
        else:
            exp = tok.get("expires_at")
            out[p] = {"state": "로그인됨", "expires_in_sec": None if exp is None else int(exp - time.time()),
                      "auto_refresh": bool(tok.get("refresh_token"))}
    return out
