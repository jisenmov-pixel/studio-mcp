import json
import time

import pytest

from studio_mcp import instagram, store


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_MCP_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(instagram, "POLL_INTERVAL", 0)
    yield tmp_path


def write_cfg(**over):
    from studio_mcp.config import home
    cfg = {"youtube": {"client_id": "cid", "client_secret": "csec"},
           "instagram": {"app_id": "aid", "app_secret": "asec"},
           "tiktok": {"client_key": "ck", "client_secret": "cs"}}
    cfg.update(over)
    (home() / "config.json").write_text(json.dumps(cfg))


@pytest.fixture
def logged_in(env):
    write_cfg()
    far = time.time() + 3600
    store.save_token("youtube", {"access_token": "YT_TOKEN_SECRET", "refresh_token": "YT_REFRESH_SECRET", "expires_at": far})
    store.save_token("instagram", {"access_token": "IG_TOKEN_SECRET", "ig_user_id": "17841", "expires_at": None})
    store.save_token("tiktok", {"access_token": "TT_TOKEN_SECRET", "refresh_token": "TT_REFRESH_SECRET", "expires_at": far})


@pytest.fixture
def video(env):
    p = env / "ep1.mp4"
    p.write_bytes(b"x" * 1000)
    return str(p)
