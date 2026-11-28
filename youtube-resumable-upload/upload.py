"""Upload one video to YouTube with the Data API v3 (resumable, chunked, with backoff).

    python upload.py video.mp4 --title "My video" --description "..." --tags "a,b,c" --privacy unlisted
    python upload.py --auth                      # sign in again (opens a browser)

Paths to the OAuth client and the saved token come from --client-secret / --token or the
YT_CLIENT_SECRET / YT_TOKEN environment variables (defaults: client_secret.json, token.json).
"""
import argparse
import json
import os
import pathlib
import sys
import time

SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly"]
CHUNK = 8 * 1024 * 1024
MAX_TRIES = 5
TAG_BUDGET = 480  # YouTube caps tags at about 500 characters in total (each tag counts +2)


class QuotaExceeded(Exception):
    """The Google Cloud project hit its daily YouTube quota or the channel hit its upload limit."""


class AuthExpired(Exception):
    """The saved refresh token no longer works; sign in again."""


def sign_in(client_secret, token_path):
    """One-time browser sign-in. Google catches the redirect on a temporary localhost port."""
    from google_auth_oauthlib.flow import InstalledAppFlow
    if not client_secret.exists():
        sys.exit("OAuth client file not found: %s\nCreate a Desktop app OAuth client in Google Cloud Console "
                 "and save its JSON there (or pass --client-secret / set YT_CLIENT_SECRET)." % client_secret)
    print("Sign in and pick the channel you want to upload to when Google asks which one.")
    flow = InstalledAppFlow.from_client_secrets_file(str(client_secret), SCOPES)
    creds = flow.run_local_server(port=0, prompt="consent", access_type="offline",
                                  authorization_prompt_message="Opening your browser for Google sign-in...")
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(creds.to_json(), encoding="utf-8")
    print("Saved token to %s" % token_path)
    return creds


def load_creds(client_secret, token_path):
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    if not token_path.exists():
        return sign_in(client_secret, token_path)
    creds = Credentials.from_authorized_user_file(str(token_path))  # keep the scopes it was granted
    if not creds.valid:
        try:
            creds.refresh(Request())
        except RefreshError as e:
            raise AuthExpired("YouTube sign-in expired (%s). Re-run: python upload.py --auth\n"
                              "If this keeps happening every 7 days, set the OAuth consent screen's publishing "
                              "status to 'In production' (apps left in 'Testing' get short-lived refresh tokens)." % e)
        token_path.write_text(creds.to_json(), encoding="utf-8")
    return creds


def service(creds):
    from googleapiclient.discovery import build
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def channel_title(yt):
    items = yt.channels().list(part="snippet", mine=True).execute().get("items", [])
    return items[0]["snippet"]["title"] if items else ""


def _squash(s):
    return "".join(ch for ch in s.lower() if ch.isalnum())


def check_channel(yt, expected):
    """Stop if the signed-in channel's title does not contain the expected title (case and spaces ignored)."""
    got = channel_title(yt)
    if _squash(expected) not in _squash(got):
        sys.exit("Signed in as channel %r, expected %r. Run: python upload.py --auth and pick the right channel."
                 % (got or "(no channel)", expected))
    return got


def trim_tags(tags, budget=TAG_BUDGET):
    """Drop angle brackets and keep tags in order until the total length budget is used."""
    out, total = [], 0
    for t in tags:
        t = str(t).replace("<", "").replace(">", "").strip()
        if t and total + len(t) + 2 <= budget:
            out.append(t)
            total += len(t) + 2
    return out


def build_body(title, description, tags, privacy, category, made_for_kids, synthetic, language):
    snippet = {
        "title": title[:100],
        "description": description.replace("<", "(").replace(">", ")")[:5000],
        "tags": trim_tags(tags),
        "categoryId": str(category),
    }
    if language:
        snippet["defaultLanguage"] = language
        snippet["defaultAudioLanguage"] = language
    return {
        "snippet": snippet,
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": bool(made_for_kids),
            "containsSyntheticMedia": bool(synthetic),
            "embeddable": True,
        },
    }


def upload(yt, video, body, notify=True, sleep=time.sleep):
    """Resumable insert in 8 MB chunks. Retries 5xx and network errors with exponential backoff."""
    from googleapiclient.errors import HttpError, ResumableUploadError
    from googleapiclient.http import MediaFileUpload
    import mimetypes
    mime = mimetypes.guess_type(str(video))[0] or "video/mp4"
    media = MediaFileUpload(str(video), mimetype=mime, chunksize=CHUNK, resumable=True)
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media, notifySubscribers=notify)
    resp, tries = None, 0
    while resp is None:
        try:
            status, resp = req.next_chunk()
            if status and resp is None:
                print("  %d%%" % int(status.progress() * 100))
        except (HttpError, ResumableUploadError) as e:
            code = getattr(getattr(e, "resp", None), "status", 0)
            text = str(e)
            if "quotaExceeded" in text or "uploadLimitExceeded" in text or "dailyLimitExceeded" in text:
                raise QuotaExceeded(text[:200])
            if code in (500, 502, 503, 504) and tries < MAX_TRIES:
                tries += 1
                sleep(2 ** tries)
                continue
            raise
        except (ConnectionError, TimeoutError, OSError):
            if tries >= MAX_TRIES:
                raise
            tries += 1
            sleep(2 ** tries)
    return resp


def read_back(yt, vid, resp, want):
    """Return (privacy YouTube actually applied, notes). Account settings or an unaudited API project can force private."""
    from googleapiclient.errors import HttpError
    notes = []
    got = resp.get("status", {}).get("privacyStatus", want)
    try:
        v = yt.videos().list(part="status", id=vid).execute().get("items", [])
        if v:
            st = v[0]["status"]
            got = st.get("privacyStatus", got)
            if st.get("uploadStatus") in ("rejected", "failed"):
                notes.append("upload %s: %s" % (st["uploadStatus"], st.get("rejectionReason") or st.get("failureReason")))
    except HttpError:
        pass
    if got != want:
        notes.append("YouTube applied %s instead of %s (unaudited API project or channel setting); change it in Studio"
                     % (got, want))
    return got, notes


def set_thumbnail(yt, vid, thumb):
    """Custom thumbnails need a phone-verified channel; failure is reported, not fatal."""
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload
    mime = "image/png" if thumb.suffix.lower() == ".png" else "image/jpeg"
    try:
        yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(thumb), mimetype=mime)).execute()
        return None
    except HttpError as e:
        return "thumbnail not set: %s" % str(e)[:160]


def parse_args(argv):
    p = argparse.ArgumentParser(description="Resumable YouTube upload (Data API v3).")
    p.add_argument("video", nargs="?", help="video file to upload")
    p.add_argument("--title", help="video title (max 100 chars; default: file name)")
    p.add_argument("--description", default="", help="description text (max 5000 chars)")
    p.add_argument("--description-file", help="read the description from this UTF-8 file instead")
    p.add_argument("--tags", default="", help="comma separated tags, trimmed to YouTube's ~500 char budget")
    p.add_argument("--privacy", default="private", choices=["private", "unlisted", "public"])
    p.add_argument("--thumbnail", help="JPEG or PNG thumbnail (under 2 MB)")
    p.add_argument("--category", default="22", help="category ID (22 People & Blogs, 10 Music, 24 Entertainment...)")
    p.add_argument("--language", default="en", help="default and audio language code; empty to omit")
    p.add_argument("--made-for-kids", action="store_true")
    p.add_argument("--synthetic", action="store_true", help="declare altered or synthetic content")
    p.add_argument("--no-notify", action="store_true", help="do not notify subscribers")
    p.add_argument("--expect-channel", help="stop unless the signed-in channel title contains this")
    p.add_argument("--client-secret", default=os.environ.get("YT_CLIENT_SECRET", "client_secret.json"))
    p.add_argument("--token", default=os.environ.get("YT_TOKEN", "token.json"))
    p.add_argument("--auth", action="store_true", help="sign in (again) and save the token, then exit")
    return p.parse_args(argv)


def main(argv=None):
    a = parse_args(sys.argv[1:] if argv is None else argv)
    client_secret, token_path = pathlib.Path(a.client_secret), pathlib.Path(a.token)
    if a.auth:
        yt = service(sign_in(client_secret, token_path))
        print("Signed in as channel: %s" % (channel_title(yt) or "(no channel)"))
        if a.expect_channel:
            check_channel(yt, a.expect_channel)
        return 0
    if not a.video:
        sys.exit("give a video file, or --auth to sign in")
    video = pathlib.Path(a.video)
    if not video.is_file():
        sys.exit("video not found: %s" % video)
    thumb = pathlib.Path(a.thumbnail) if a.thumbnail else None
    if thumb and not thumb.is_file():
        sys.exit("thumbnail not found: %s" % thumb)
    desc = pathlib.Path(a.description_file).read_text(encoding="utf-8") if a.description_file else a.description

    try:
        yt = service(load_creds(client_secret, token_path))
    except AuthExpired as e:
        sys.exit(str(e))
    if a.expect_channel:
        print("Channel: %s" % check_channel(yt, a.expect_channel))

    body = build_body(a.title or video.stem, desc, [t for t in a.tags.split(",") if t.strip()], a.privacy,
                      a.category, a.made_for_kids, a.synthetic, a.language)
    print("Uploading %s (%d tags kept)..." % (video.name, len(body["snippet"]["tags"])))
    try:
        resp = upload(yt, video, body, notify=not a.no_notify)
    except QuotaExceeded as e:
        sys.exit("Quota exceeded, try again after midnight Pacific time: %s" % e)
    vid = resp["id"]
    notes = []
    if thumb:
        n = set_thumbnail(yt, vid, thumb)
        if n:
            notes.append(n)
    got, more = read_back(yt, vid, resp, a.privacy)
    notes += more
    print(json.dumps({"id": vid, "url": "https://youtu.be/%s" % vid, "privacy": got, "notes": notes}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
