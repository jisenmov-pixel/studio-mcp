import json
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

EXPECTED = {"auth_status", "auth_login", "youtube_stats", "instagram_stats", "tiktok_stats", "map_post", "report_all",
            "youtube_upload", "instagram_post_reel", "tiktok_post_video", "post_status"}


def _payload(res):
    return json.loads(res.content[0].text)


async def test_stdio_lists_tools_and_dry_run(env, video):
    params = StdioServerParameters(command=sys.executable, args=["-m", "studio_mcp"],
                                   env={"STUDIO_MCP_HOME": str(env / "home"), "PATH": "/usr/bin:/bin"})
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            names = {t.name for t in (await s.list_tools()).tools}
            assert EXPECTED <= names
            st = _payload(await s.call_tool("auth_status", {}))
            assert st["ok"] and st["platforms"]["youtube"]["state"] == "설정 필요"
            lg = _payload(await s.call_tool("auth_login", {"platform": "youtube"}))
            assert not lg["ok"] and lg["error"].startswith("설정 필요:")
            up = _payload(await s.call_tool("youtube_upload", {"file_path": video, "title": "t"}))
            assert up["ok"] and up["dry_run"]
            bad = _payload(await s.call_tool("youtube_stats", {}))
            assert not bad["ok"] and bad["setup_needed"]
            ps = _payload(await s.call_tool("post_status", {"platform": "x", "post_id": "1"}))
            assert not ps["ok"]
