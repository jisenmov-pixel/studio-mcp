"""토큰 저장(권한 600)과 사용 기록(usage.json). 토큰은 어디에도 출력하지 않는다."""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import tempfile
import time
from pathlib import Path

from .config import home
from .errors import StudioError


def _atomic_write(path: Path, data: dict, mode: int = 0o600) -> None:
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _read(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text("utf-8"))
    except ValueError:  # 빈 값으로 넘기면 게시 한도·중복 검사가 조용히 풀리고, 저장된 토큰도 덮어쓴다
        raise StudioError(f"{path.name} 파일이 손상됨 — 확인 후 고치거나 지우세요") from None


# ---- 토큰 ----
def tokens_path() -> Path:
    return home() / "tokens.json"


def load_token(platform: str) -> dict | None:
    return _read(tokens_path()).get(platform)


def save_token(platform: str, tok: dict) -> None:
    with _lock("tokens.lock"):
        data = _read(tokens_path())
        data[platform] = tok
        _atomic_write(tokens_path(), data)


def delete_token(platform: str) -> bool:
    with _lock("tokens.lock"):
        data = _read(tokens_path())
        if platform in data:
            del data[platform]
            _atomic_write(tokens_path(), data)
            return True
        return False


# ---- 사용 기록 ----
def usage_path() -> Path:
    return home() / "usage.json"


def load_usage() -> dict:
    return _read(usage_path())


def save_usage(u: dict) -> None:
    _atomic_write(usage_path(), u, 0o600)


def usage_lock():
    """usage.json 읽기-고치기-쓰기를 프로세스 사이에서 직렬화(세션마다 서버가 따로 떠도 한도가 새지 않게)."""
    return _lock("usage.lock")


@contextlib.contextmanager
def _lock(name: str):
    lp = home() / name
    fd = os.open(str(lp), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


# ---- 편 이름 매핑 ----
def map_path() -> Path:
    return home() / "post_map.json"


def load_map() -> dict:
    return _read(map_path())


def save_map(m: dict) -> None:
    _atomic_write(map_path(), m, 0o600)


def record_post(episode: str | None, platform: str, ident: str) -> None:
    if not episode:
        return
    try:
        update_map(episode, {platform: ident})
    except (StudioError, OSError):  # 이미 게시됨 — 기록 실패를 게시 실패로 보고하면 재게시로 이어진다
        pass


def update_map(episode: str, links: dict) -> dict:
    with _lock("post_map.lock"):
        m = load_map()
        m.setdefault(episode, {}).update(links)
        save_map(m)
        return m[episode]


def now() -> float:
    return time.time()
