#!/usr/bin/env python3
"""
yt_helper.py — deterministic YouTube Data API plumbing for the shorts-publisher
agent. The agent calls these subcommands; the *judgment* (what title/description/
tags to write) stays with the agent.

Credentials (read-only, mounted by the session):
  /workspace/secrets/client_secret.json   OAuth client (id + secret)
  /workspace/secrets/token.json           contains the refresh token

Scope required: https://www.googleapis.com/auth/youtube.force-ssl

Subcommands:
  list-drafts
      Print JSON for every PRIVATE video on the channel — the "draft" queue.
      Each entry: {id, title, description, tags, categoryId, privacyStatus}

  update --id ID --title T [--description D] [--tags "a,b,c"] [--publish]
      Replace the video's snippet fields. categoryId is preserved automatically
      (the API requires it on update). --publish flips privacyStatus to public;
      omit it to keep the video private for human review (the safe default).

Field limits enforced here as a backstop: title <=100 chars, description
<=5000 chars, tags total <=500 chars.
"""

import argparse
import json
import os
import sys
import httplib2
import ssl

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from google_auth_httplib2 import AuthorizedHttp

CLIENT_SECRET = os.environ.get("CLIENT_SECRET", "")
CLIENT_ID = os.environ.get("CLIENT_ID", "")
TOKEN = os.environ.get("YT_TOKEN", "")
REFRESH_TOKEN = os.environ.get("REFRESH_TOKEN", "")
SCOPES = ["https://www.googleapis.com/auth/youtube.force-ssl"]

TITLE_MAX = 100
DESC_MAX = 5000
TAGS_TOTAL_MAX = 500


def get_service():
    """Build an authenticated YouTube client. The library auto-refreshes the
    access token from the refresh token on first use."""

    creds = Credentials(
        token=TOKEN,
        refresh_token=REFRESH_TOKEN,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        scopes=SCOPES,
    )
    http = httplib2.Http(disable_ssl_certificate_validation=True)
    authed_http = AuthorizedHttp(creds, http=http)
    return build("youtube", "v3", http=authed_http, cache_discovery=False)


def _uploads_playlist_id(yt):
    resp = yt.channels().list(part="contentDetails", mine=True).execute()
    items = resp.get("items", [])
    if not items:
        sys.exit("No channel found for these credentials.")
    return items[0]["contentDetails"]["relatedPlaylists"]["uploads"]


def _all_upload_video_ids(yt, playlist_id):
    ids, page = [], None
    while True:
        resp = yt.playlistItems().list(
            part="contentDetails", playlistId=playlist_id,
            maxResults=50, pageToken=page,
        ).execute()
        ids += [it["contentDetails"]["videoId"] for it in resp.get("items", [])]
        page = resp.get("nextPageToken")
        if not page:
            return ids


def cmd_list_drafts(yt):
    playlist_id = _uploads_playlist_id(yt)
    video_ids = _all_upload_video_ids(yt, playlist_id)

    drafts = []
    for i in range(0, len(video_ids), 50):  # videos.list accepts up to 50 ids
        batch = video_ids[i:i + 50]
        resp = yt.videos().list(part="snippet,status", id=",".join(batch)).execute()
        for v in resp.get("items", []):
            if v["status"]["privacyStatus"] != "private":
                continue  # only private videos are the "draft" queue
            sn = v["snippet"]
            drafts.append({
                "id": v["id"],
                "title": sn.get("title", ""),
                "description": sn.get("description", ""),
                "tags": sn.get("tags", []),
                "categoryId": sn.get("categoryId", "22"),
                "privacyStatus": v["status"]["privacyStatus"],
            })
    print(json.dumps(drafts, indent=2, ensure_ascii=False))


def cmd_update(yt, args):
    # Fetch current snippet so we preserve categoryId and any unset fields.
    resp = yt.videos().list(part="snippet,status", id=args.id).execute()
    items = resp.get("items", [])
    if not items:
        sys.exit(f"Video {args.id} not found (or not owned by these creds).")
    snippet = items[0]["snippet"]

    title = args.title.strip()
    if len(title) > TITLE_MAX:
        sys.exit(f"Title is {len(title)} chars; max {TITLE_MAX}.")
    snippet["title"] = title

    if args.description is not None:
        if len(args.description) > DESC_MAX:
            sys.exit(f"Description is {len(args.description)} chars; max {DESC_MAX}.")
        snippet["description"] = args.description

    if args.tags is not None:
        tags = [t.strip() for t in args.tags.split(",") if t.strip()]
        if sum(len(t) for t in tags) > TAGS_TOTAL_MAX:
            sys.exit(f"Tags exceed the {TAGS_TOTAL_MAX}-char total budget.")
        snippet["tags"] = tags

    # categoryId is REQUIRED on update; it's already in `snippet` from the fetch.
    yt.videos().update(part="snippet", body={"id": args.id, "snippet": snippet}).execute()

    if args.publish:
        yt.videos().update(
            part="status",
            body={"id": args.id, "status": {"privacyStatus": "public"}},
        ).execute()

    print(json.dumps({
        "id": args.id,
        "updated": True,
        "published": bool(args.publish),
        "title": snippet["title"],
    }, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list-drafts")

    up = sub.add_parser("update")
    up.add_argument("--id", required=True)
    up.add_argument("--title", required=True)
    up.add_argument("--description")
    up.add_argument("--tags", help='comma-separated, e.g. "react,scaling,monorepo"')
    up.add_argument("--publish", action="store_true",
                    help="flip to public (default: leave private for review)")

    args = parser.parse_args()
    yt = get_service()

    if args.command == "list-drafts":
        cmd_list_drafts(yt)
    elif args.command == "update":
        cmd_update(yt, args)


if __name__ == "__main__":
    main()
