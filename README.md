# studio-mcp

A local [MCP](https://modelcontextprotocol.io) server that lets an MCP client (Claude Code, for example) read the stats of **your own** videos and publish **your own** video files to YouTube, Instagram Reels and TikTok, using each platform's official API.

It runs on your computer over stdio. There is no hosted backend: you register your own developer app on each platform, and credentials and tokens stay in a folder on your machine.

> **Status: early (0.1.0).** The test suite uses mocked HTTP only, so expect some setup adjustments with real accounts, especially on Instagram and TikTok. Tool descriptions and messages are currently in Korean.

## Requirements

- macOS or Linux (file locking uses `fcntl`, so Windows is not supported)
- Python 3.10+
- A developer app on each platform you want to use. You can set up only one or two of them.

## Install

From a copy of this repository:

```sh
python3 -m venv .venv
.venv/bin/pip install .
```

## Configure

```sh
mkdir -p -m 700 ~/.studio-mcp
cp config.example.json ~/.studio-mcp/config.json
chmod 600 ~/.studio-mcp/config.json
```

Fill in the credentials of your own apps. [SETUP.md](SETUP.md) explains where to get them. Then log in and check the result:

```sh
.venv/bin/python -m studio_mcp login youtube     # or instagram, tiktok
.venv/bin/python -m studio_mcp status
```

Register the server with Claude Code (use the absolute path to the virtual environment):

```sh
claude mcp add --scope user studio -- "$PWD/.venv/bin/python" -m studio_mcp
```

| Setting | Default | Meaning |
|---|---|---|
| `oauth_port` | `53682` | Port of the local login callback, `http://localhost:<port>/callback` |
| `daily_limits` | YouTube 6, Instagram 25, TikTok 10 | Maximum posts per platform in a rolling 24 hours |
| `duplicate_window_seconds` | `600` | How long the same file is blocked from being posted again to the same platform |
| `instagram.graph_version` | `v23.0` | Graph API version |
| `instagram.ig_user_id` | empty | Which Instagram account to use if you manage several |

Set the `STUDIO_MCP_HOME` environment variable to use a different, dedicated folder instead of `~/.studio-mcp`. The server sets that folder's permissions to `700`.

## Tools

| Tool | What it does |
|---|---|
| `auth_status` | Shows setup and login state per platform, never token values |
| `auth_login` | Opens the browser login for one platform |
| `youtube_stats` | Views, likes, comments, average percentage viewed |
| `instagram_stats` | Views, likes, comments, shares, saves |
| `tiktok_stats` | Views, likes, comments, shares |
| `map_post` | Links the posts of one video on each platform under one name |
| `report_all` | One Markdown table across all three platforms |
| `youtube_upload` | Resumable upload, `private` by default |
| `instagram_post_reel` | Publishes a local file as a Reel |
| `tiktok_post_video` | Direct Post, `SELF_ONLY` by default |
| `post_status` | Processing state of an upload or post |

## Safeguards

- **Dry run by default.** The three publishing tools only return the request they would send. Publishing needs both `dry_run=false` and `confirm=true`; TikTok also needs `music_usage_confirmed=true`.
- **Daily limit and duplicate block.** Checked under a file lock, so several sessions share one limit. Duplicates are detected by file content, not by name.
- **Video files only.** Only `.mp4`, `.m4v`, `.mov` and `.webm` files are accepted, after resolving symlinks. This checks the extension, not the content.
- **Failed uploads keep their reservation** once data may have been sent, to avoid posting twice. Check with `post_status` before retrying.
- **Login** listens on `127.0.0.1` only and checks a random `state`. Google and TikTok logins also use PKCE.
- **Tokens** are stored unencrypted in `~/.studio-mcp/tokens.json` with mode `600`. They are masked in error messages, and HTTP request logging is turned off because it would include URLs with tokens.

`confirm=true` is set by the AI model, so it does not prove that a person agreed. **Keep your MCP client's approval prompt on for the three publishing tools**, and don't add them to an allowlist.

## Limitations

- **Platform review.** Before your app passes review, YouTube may lock uploads to private, TikTok only allows private posts, and Instagram only works for accounts with a role in your app. Code cannot bypass this.
- Instagram Reels have no private option: a confirmed post is public to whoever can see the account. The Reel upload also reads the whole file into memory.
- Looking up specific Instagram posts only searches your 50 most recent ones.
- YouTube and TikTok stats cover at most 50 and 20 videos per call.
- TikTok's API does not provide watch-time figures.
- The synthetic-media flags (`contains_synthetic_media`, `is_aigc`) default to `false`. Set them truthfully for your content; the platforms require it. Instagram posts have no such option here.
- You are responsible for following each platform's terms.

## Tests

```sh
.venv/bin/pip install -e '.[test]'
.venv/bin/python -m pytest
```

No network access or real credentials are needed.

## License

[MIT](LICENSE). Not affiliated with Google, Meta or TikTok.
