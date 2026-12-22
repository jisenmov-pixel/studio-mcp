"""보안·실수 방지 회귀 시험. 네트워크 없음(respx 모의)."""
import json
import logging
import os
import socket

import httpx
import pytest
import respx

from studio_mcp import api, guard, instagram, oauth, report, server, store, tiktok, youtube
from studio_mcp.errors import StudioError


@respx.mock
async def test_http_log_does_not_contain_token(caplog):
    respx.get("https://graph.facebook.com/me").mock(return_value=httpx.Response(200, json={}))
    logging.getLogger().setLevel(logging.INFO)
    with caplog.at_level(logging.INFO):
        await api.request("instagram", "GET", "https://graph.facebook.com/me", params={"access_token": "FAKETOKEN123"})
    assert "FAKETOKEN123" not in caplog.text


@pytest.mark.parametrize("fn", [youtube.upload, instagram.post_reel, tiktok.post_video])
async def test_only_video_files(logged_in, env, fn):
    key = env / "id_rsa"; key.write_text("k")
    link = env / "fake.mp4"; link.symlink_to(key)
    empty = env / "empty.mp4"; empty.touch()
    args = ("t",) if fn is youtube.upload else ()
    for bad in (key, link, store.tokens_path()):
        with pytest.raises(StudioError, match="영상 파일만"):
            await fn(str(bad), *args)
    with pytest.raises(StudioError, match="빈 파일"):
        await fn(str(empty), *args)


async def test_instagram_status_rejects_path(logged_in):
    for bad in ("me/accounts", "../me", "1?fields=access_token", ""):
        with pytest.raises(StudioError, match="형식"):
            await instagram.status(bad)


def test_corrupt_usage_blocks_instead_of_resetting(env, video):
    guard.reserve("youtube", video)
    store.usage_path().write_text("{broken")
    with pytest.raises(StudioError, match="손상"):
        guard.check_and_reserve("youtube", video)


def test_corrupt_map_does_not_fail_a_finished_post(env):
    store.save_map({})
    store.map_path().write_text("{broken")
    store.record_post("ep", "youtube", "id")  # 예외 없음


async def test_port_in_use_does_not_open_browser(logged_in, monkeypatch):
    opened = []
    monkeypatch.setattr(oauth.webbrowser, "open", opened.append)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); s.listen()
        cfg = oauth.load_config(); cfg["oauth_port"] = s.getsockname()[1]
        monkeypatch.setattr(oauth, "load_config", lambda: cfg)
        with pytest.raises(StudioError, match="포트"):
            await oauth.login("youtube")
    assert not opened


async def test_login_result_has_no_url(logged_in, monkeypatch):
    monkeypatch.setattr(oauth, "_wait_for_code", lambda *a: "CODE")

    async def fake(*a):
        return {"access_token": "NEW_SECRET", "expires_at": None}
    monkeypatch.setattr(oauth, "exchange_code", fake)
    out = json.dumps(await oauth.login("youtube", open_browser=False))
    assert "http" not in out and "SECRET" not in out


async def test_server_wraps_sync_errors(env):
    r = await server.map_post(" ", youtube="x")
    assert r["ok"] is False
    os.makedirs(env / "home", exist_ok=True)
    (env / "home" / "config.json").write_text("{bad")
    assert (await server.auth_status())["ok"] is False


def test_table_cell_escaping():
    assert report._cell("a|b\nc") == "a\\|b c"
