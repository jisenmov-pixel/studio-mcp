import json
import os
import stat
import threading
import time
import urllib.error
import urllib.request

import httpx
import pytest
import respx

from studio_mcp import guard, oauth, store
from studio_mcp.api import scrub
from studio_mcp.errors import LimitExceeded, SetupNeeded, StudioError
from .conftest import write_cfg


def test_token_file_mode_600(logged_in):
    assert stat.S_IMODE(os.stat(store.tokens_path()).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(store.tokens_path().parent).st_mode) == 0o700


def test_status_setup_needed_and_no_secret_leak(env):
    s = oauth.status()
    assert all(v["state"] == "설정 필요" for v in s.values())
    assert "client_id" in s["youtube"]["todo"]


def test_status_logged_in_hides_tokens(logged_in):
    s = json.dumps(oauth.status())
    assert "SECRET" not in s
    assert oauth.status()["youtube"]["state"] == "로그인됨"


async def test_login_without_config_says_what_to_do(env):
    with pytest.raises(SetupNeeded) as e:
        await oauth.login("tiktok")
    assert str(e.value).startswith("설정 필요:") and "client_key" in str(e.value)


async def test_get_token_needs_login(env):
    write_cfg()
    with pytest.raises(SetupNeeded, match="로그인"):
        await oauth.get_token("youtube")


async def test_unknown_platform():
    with pytest.raises(StudioError):
        oauth.setup_hint("myspace")


@respx.mock
async def test_auto_refresh_youtube(env):
    write_cfg()
    store.save_token("youtube", {"access_token": "old", "refresh_token": "r1", "expires_at": time.time() - 10})
    route = respx.post("https://oauth2.googleapis.com/token").mock(
        return_value=httpx.Response(200, json={"access_token": "new", "expires_in": 3600}))
    tok = await oauth.get_token("youtube")
    assert tok["access_token"] == "new" and tok["refresh_token"] == "r1"
    assert b"grant_type=refresh_token" in route.calls[0].request.content
    assert store.load_token("youtube")["access_token"] == "new"


@respx.mock
async def test_refresh_tiktok_and_failure(env):
    write_cfg()
    store.save_token("tiktok", {"access_token": "old", "refresh_token": "r", "expires_at": time.time() - 1})
    respx.post("https://open.tiktokapis.com/v2/oauth/token/").mock(
        return_value=httpx.Response(200, json={"access_token": "n", "refresh_token": "r2", "expires_in": 86400}))
    assert (await oauth.get_token("tiktok"))["refresh_token"] == "r2"
    store.save_token("tiktok", {"access_token": "old", "refresh_token": "r", "expires_at": time.time() - 1})
    respx.post("https://open.tiktokapis.com/v2/oauth/token/").mock(
        return_value=httpx.Response(200, json={"error": "invalid_grant"}))
    with pytest.raises(SetupNeeded):
        await oauth.get_token("tiktok")


async def test_expired_instagram_without_refresh(env):
    write_cfg()
    store.save_token("instagram", {"access_token": "a", "expires_at": time.time() - 1, "ig_user_id": "1"})
    with pytest.raises(SetupNeeded):
        await oauth.get_token("instagram")


def test_auth_urls_have_pkce(env):
    write_cfg()
    v, b64, hx = oauth._pkce()
    yt = oauth.build_auth_url("youtube", "st", b64, hx)
    assert "code_challenge_method=S256" in yt and f"code_challenge={b64}" in yt and "yt-analytics.readonly" in yt
    tt = oauth.build_auth_url("tiktok", "st", b64, hx)
    assert f"code_challenge={hx}" in tt and "video.publish" in tt
    ig = oauth.build_auth_url("instagram", "st", b64, hx)
    assert "instagram_content_publish" in ig and "state=st" in ig
    assert "localhost%3A53682%2Fcallback" in yt


def _hit(port, qs):
    for _ in range(50):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/callback?{qs}", timeout=2).read()
            return
        except urllib.error.HTTPError:
            raise
        except OSError:
            time.sleep(0.1)


def test_callback_ok_and_wrong_state_ignored():
    res = {}
    t = threading.Thread(target=lambda: res.update(code=oauth._wait_for_code(53991, "S1", 10)))
    t.start(); _hit(53991, "state=S1&code=abc"); t.join()
    assert res["code"] == "abc"
    # state가 틀린 요청은 400으로 무시되고, 뒤에 온 진짜 응답을 받는다
    res.clear()
    t = threading.Thread(target=lambda: res.update(code=oauth._wait_for_code(53992, "S1", 10)))
    t.start()
    with pytest.raises(urllib.error.HTTPError, match="400"):
        _hit(53992, "state=BAD&code=evil")
    _hit(53992, "state=S1&code=good"); t.join()
    assert res["code"] == "good"


def test_callback_timeout():
    with pytest.raises(StudioError, match="시간 초과"):
        oauth._wait_for_code(53993, "S", 1)


def test_scrub_hides_tokens():
    assert "abcdefghijk" not in scrub("error access_token=abcdefghijklmnop bad")
    assert "abcdefghijk" not in scrub("Authorization: Bearer abcdefghijklmnop")
    for leak in ['{"access_token": "EAABwzLixnjYBAabcdefghijklmnopqrstuv"}', "fb_exchange_token=abcd%2Fefghijklmnop",
                 "client_secret=123456789|abcdefghij", "token ya29.a0AfH6SMBabcdefghijk", "act.1234567890abcdefghij!1234",
                 "code=AQDabcdefghijklmnop&state=x", "1//0gabcdefghijklmnopqrst"]:
        out = scrub(leak)
        assert "abcdefghij" not in out and "ya29.a0" not in out and "act.123" not in out, out


# ---- guard ----
def test_daily_limit(env, video):
    write_cfg(daily_limits={"youtube": 2})
    for i in range(2):
        k = guard.reserve("youtube", video + str(i) if False else video, now=1000 + i * 1000)
        guard.commit("youtube", k)
    with pytest.raises(LimitExceeded, match="상한 2"):
        guard.check("youtube", video, now=3000 + 700)
    assert guard.check("youtube", video, now=1000 + 86400 + 1000)["remaining"] == 2


def test_duplicate_10min(env, video):
    k = guard.reserve("instagram", video, now=1000)
    guard.commit("instagram", k)
    with pytest.raises(LimitExceeded, match="중복"):
        guard.check("instagram", video, now=1500)
    guard.check("instagram", video, now=1000 + 601)  # 10분 지나면 OK
    guard.check("tiktok", video, now=1500)  # 다른 플랫폼은 OK


def test_release_restores(env, video):
    k = guard.reserve("tiktok", video)
    guard.release("tiktok", k)
    assert guard.check("tiktok", video)["used_24h"] == 0


def test_usage_file_mode(env, video):
    guard.reserve("tiktok", video)
    assert stat.S_IMODE(os.stat(store.usage_path()).st_mode) == 0o600


def test_bad_config_json(env):
    from studio_mcp.config import home
    (home() / "config.json").write_text("{bad")
    with pytest.raises(StudioError):
        oauth.setup_hint("youtube")
