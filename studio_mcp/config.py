"""설정·경로. 홈 폴더는 환경변수 STUDIO_MCP_HOME 으로 바꿀 수 있다(시험용)."""
from __future__ import annotations

import json
import os
from pathlib import Path

DEFAULTS = {
    "youtube": {"client_id": "", "client_secret": ""},
    "instagram": {"app_id": "", "app_secret": "", "ig_user_id": "", "graph_version": "v23.0"},
    "tiktok": {"client_key": "", "client_secret": ""},
    "oauth_port": 53682,
    "daily_limits": {"youtube": 6, "instagram": 25, "tiktok": 10},
    "duplicate_window_seconds": 600,
}


def home() -> Path:
    p = Path(os.environ.get("STUDIO_MCP_HOME") or Path.home() / ".studio-mcp")
    p.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(p, 0o700)
    except OSError:
        pass
    return p


def load_config() -> dict:
    cfg = json.loads(json.dumps(DEFAULTS))
    f = home() / "config.json"
    if f.exists():
        try:
            user = json.loads(f.read_text("utf-8"))
        except json.JSONDecodeError as e:
            from .errors import StudioError
            raise StudioError(f"config.json 형식 오류: {e}") from None
        for k, v in user.items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
    return cfg


def redirect_uri(cfg: dict | None = None) -> str:
    cfg = cfg or load_config()
    return f"http://localhost:{cfg['oauth_port']}/callback"
