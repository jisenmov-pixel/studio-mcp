"""세 플랫폼 합친 마크다운 성과표. 편 이름 매핑(post_map.json): {"편 이름": {"youtube": "id|URL", "instagram": "id|URL", "tiktok": "id|URL"}}"""
from __future__ import annotations

from . import instagram, store, tiktok, youtube
from .errors import StudioError


def _n(v):
    return "–" if v is None else f"{v:,}" if isinstance(v, int) else str(v)


def add_mapping(episode: str, links: dict) -> dict:
    bad = [k for k in links if k not in ("youtube", "instagram", "tiktok")]
    if bad:
        raise StudioError(f"알 수 없는 플랫폼 키: {bad}")
    if not episode.strip():
        raise StudioError("편 이름이 비었음")
    return {"episode": episode, "links": store.update_map(episode, {k: v for k, v in links.items() if v})}


def _cell(s) -> str:
    """제목·캡션의 줄바꿈과 | 가 표를 깨지 않게."""
    return " ".join(str(s).split()).replace("|", "\\|")


async def _safe(coro, notes, name):
    try:
        return await coro
    except StudioError as e:
        notes.append(f"{name}: {e}")
        return None


async def build(episodes: list[str] | None = None, recent: int = 10) -> dict:
    m = store.load_map()
    notes: list[str] = []
    if episodes:
        m = {e: m.get(e, {}) for e in episodes}
        miss = [e for e in episodes if not m[e]]
        if miss:
            notes.append(f"매핑 없음: {miss}")
    ids = {p: [v[p] for v in m.values() if v.get(p)] for p in ("youtube", "instagram", "tiktok")}
    use_map = bool(m)
    yt = await _safe(youtube.stats(ids["youtube"] or None, recent=recent) if (ids["youtube"] or not use_map) else _empty(), notes, "youtube")
    ig = await _safe(instagram.stats(ids["instagram"] or None, recent=recent) if (ids["instagram"] or not use_map) else _empty(), notes, "instagram")
    tt = await _safe(tiktok.stats(ids["tiktok"] or None, recent=recent) if (ids["tiktok"] or not use_map) else _empty(), notes, "tiktok")
    for r in (yt, ig, tt):
        if r:
            notes += r.get("notes", [])

    def idx(res, key, rows_key):
        out = {}
        for row in (res or {}).get(rows_key, []):
            out[row["id"]] = row
            if row.get("url"):
                out[row["url"]] = row
        return out

    yi, ii, ti = idx(yt, "id", "videos"), idx(ig, "id", "reels"), idx(tt, "id", "videos")

    def find(table, ref, ex):
        if not ref:
            return None
        k = ex(ref) if ex else ref
        if k in table:
            return table[k]
        for row in table.values():  # IG 퍼머링크의 shortcode로 매칭
            if row.get("url") and instagram.shortcode(ref) and instagram.shortcode(ref) == instagram.shortcode(row["url"]):
                return row
        return None

    lines = ["| 편 | YT 조회 | YT 좋아요 | YT 댓글 | YT 평균시청% | IG 조회 | IG 좋아요 | IG 댓글 | IG 공유 | IG 저장 | TT 조회 | TT 좋아요 | TT 댓글 | TT 공유 |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    rows = []
    if use_map:
        for name, links in m.items():
            rows.append((name, find(yi, links.get("youtube"), youtube.extract_id), find(ii, links.get("instagram"), None),
                         find(ti, links.get("tiktok"), tiktok.extract_id)))
    else:
        for v in (yt or {}).get("videos", []):
            rows.append((v["title"][:30], v, None, None))
        for v in (ig or {}).get("reels", []):
            rows.append(("(IG) " + (v["caption"] or v["id"])[:26], None, v, None))
        for v in (tt or {}).get("videos", []):
            rows.append(("(TT) " + (v["title"] or v["id"])[:26], None, None, v))
    for name, y, i, t in rows:
        g = lambda d, k: _n(d.get(k)) if d else "–"  # noqa: E731
        lines.append(f"| {_cell(name)} | {g(y,'views')} | {g(y,'likes')} | {g(y,'comments')} | {g(y,'avg_view_pct')} | "
                     f"{g(i,'views')} | {g(i,'likes')} | {g(i,'comments')} | {g(i,'shares')} | {g(i,'saves')} | "
                     f"{g(t,'views')} | {g(t,'likes')} | {g(t,'comments')} | {g(t,'shares')} |")
    md = "\n".join(lines)
    if notes:
        md += "\n\n주의:\n" + "\n".join(f"- {n}" for n in notes)
    return {"markdown": md, "rows": len(rows), "notes": notes}


async def _empty():
    return {"videos": [], "reels": [], "notes": []}
