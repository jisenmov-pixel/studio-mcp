# Platform setup

Each platform needs a developer app that you create yourself. All values go in `~/.studio-mcp/config.json`. Never commit that file or share its contents.

Use the same redirect address everywhere:

```
http://localhost:53682/callback
```

If you change `oauth_port`, change the port here too. Platform consoles change often, so menu names may differ.

## 1. YouTube

1. Create a project in the [Google Cloud console](https://console.cloud.google.com).
2. Under **APIs & Services → Library**, enable **YouTube Data API v3** and **YouTube Analytics API**.
3. Set up the **OAuth consent screen** with user type **External**, and add your Google account as a test user.
4. Under **Credentials**, create an **OAuth client ID** of type **Desktop app**.
5. Copy the client ID and secret to `youtube.client_id` and `youtube.client_secret`.
6. Run `python -m studio_mcp login youtube`.

Notes:

- While the consent screen is in **Testing**, refresh tokens expire after 7 days and you must log in again. Publishing the app to production avoids this; Google then shows an "unverified app" warning at login.
- Uploads from unaudited API projects may be locked to private. To lift this, apply for the [YouTube API compliance audit](https://support.google.com/youtube/contact/yt_api_form). Check the visibility of each video after uploading.

## 2. Instagram

Uploading a local file requires an app that uses **Facebook Login**. Your Instagram account must be **professional** (business or creator) and **connected to a Facebook Page**.

1. Create a **Business** app at [Meta for Developers](https://developers.facebook.com).
2. Add **Facebook Login**, and add the redirect address under **Valid OAuth Redirect URIs**.
3. Copy the app ID and secret from **App settings → Basic** to `instagram.app_id` and `instagram.app_secret`.
4. Make sure your account has a role in the app (admin, developer or tester).
5. Run `python -m studio_mcp login instagram`, select the Page and Instagram account, and allow the permissions.

Notes:

- Requested permissions: `instagram_basic`, `instagram_content_publish`, `instagram_manage_insights`, `pages_show_list`, `pages_read_engagement`, `business_management`.
- In development mode the app only works for accounts with a role in it. Other accounts require App Review and business verification.
- `localhost` redirects may only be accepted while the app is in development mode.
- If you manage several accounts, set `instagram.ig_user_id` to the one you want.
- The stored Page token has no expiry date, but changing your password or removing the app's access invalidates it.

## 3. TikTok

1. Create an app at [TikTok for Developers](https://developers.tiktok.com) with the **Desktop** platform. The Web platform only accepts `https` redirects.
2. Add **Login Kit** and **Content Posting API**, with **Direct Post** turned on.
3. Add the scopes `user.info.basic`, `video.list` and `video.publish`.
4. Add the redirect address in Login Kit.
5. Copy the client key and secret to `tiktok.client_key` and `tiktok.client_secret`.
6. Run `python -m studio_mcp login tiktok`.

Notes:

- You can test before review with a **Sandbox** by adding your account as a target user.
- Until the app passes TikTok's audit, posts can only be private (`SELF_ONLY`).

## Removing access

Delete `~/.studio-mcp/tokens.json` and revoke the app in your Google, Facebook and TikTok account settings.
