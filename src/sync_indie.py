"""Sync new 雀乐 (indie.cn) journal issues to Spotify, creating one playlist per issue."""

import argparse
import os
import sys
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv

from src.indie import get_journal, get_latest_vol_numbers
from src.spotify import (
    SPOTIFY_API_URL,
    SpotifyRateLimitError,
    add_tracks_to_playlist,
    get_access_token,
    search_track,
)

DEFAULT_ENV_PATH = Path.home() / ".config" / "netease-to-spotify" / ".env"


def _load_spotify_creds() -> tuple[str, str, str]:
    if not os.environ.get("SPOTIFY_CLIENT_ID") and DEFAULT_ENV_PATH.exists():
        load_dotenv(DEFAULT_ENV_PATH)
    client_id = os.environ["SPOTIFY_CLIENT_ID"].strip()
    client_secret = os.environ["SPOTIFY_CLIENT_SECRET"].strip()
    refresh_token = os.environ["SPOTIFY_REFRESH_TOKEN"].strip()
    return client_id, client_secret, refresh_token


def list_my_playlists(access_token: str) -> list[dict[str, Any]]:
    """Fetch all playlists owned/followed by the current Spotify user."""
    playlists: list[dict[str, Any]] = []
    url = f"{SPOTIFY_API_URL}/me/playlists"
    params: dict[str, Any] | None = {"limit": 50, "offset": 0}
    while url:
        response = requests.get(
            url,
            headers={"Authorization": f"Bearer {access_token}"},
            params=params,
            timeout=30,
        )
        response.raise_for_status()
        data = response.json()
        playlists.extend(data.get("items") or [])
        url = data.get("next")
        params = None
    return playlists


def find_existing_vol_nos(playlists: list[dict[str, Any]]) -> set[int]:
    """Identify which indie.cn VOL numbers already have a Spotify playlist."""
    import re

    existing: set[int] = set()
    for p in playlists:
        name = p.get("name") or ""
        desc = p.get("description") or ""
        for m in re.finditer(r"indie\.cn/vol/(\d+)", desc, flags=re.IGNORECASE):
            existing.add(int(m.group(1)))
        for m in re.finditer(r"雀乐\s*VOL\.?\s*(\d+)", name, flags=re.IGNORECASE):
            existing.add(int(m.group(1)))
    return existing


def create_playlist(
    access_token: str,
    name: str,
    description: str,
    *,
    public: bool = False,
) -> dict[str, Any]:
    """Create a new Spotify playlist for the current user."""
    response = requests.post(
        f"{SPOTIFY_API_URL}/me/playlists",
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        },
        json={
            "name": name,
            "description": description,
            "public": public,
        },
        timeout=30,
    )
    if response.status_code not in (200, 201):
        print(f"Create playlist failed ({response.status_code}): {response.text}")
        response.raise_for_status()
    return response.json()


def build_playlist_metadata(journal: dict[str, Any]) -> tuple[str, str]:
    vol_no = journal["vol_no"]
    title = journal["title"]
    date = journal["date"]
    tags = " / ".join(journal["tags"])
    name = f"雀乐 VOL.{vol_no} · {title}"
    desc_parts = [f"雀乐 ({journal['url'].replace('https://www.', '')})"]
    if date:
        desc_parts.append(date)
    if tags:
        desc_parts.append(tags)
    desc_parts.append("自动同步")
    description = " · ".join(desc_parts)
    return name, description


def sync_issue(
    access_token: str,
    vol_no: int,
    *,
    dry_run: bool = False,
    public: bool = False,
) -> bool:
    """Fetch one indie.cn issue, match tracks on Spotify, and create a playlist."""
    print(f"\n===== 雀乐 VOL.{vol_no} =====")
    journal = get_journal(vol_no)
    name, description = build_playlist_metadata(journal)
    print(f"Title: {name}")
    print(f"Description: {description}")
    print(f"Songs found on indie.cn: {len(journal['songs'])}")

    if not journal["songs"]:
        print("Skipping: issue has no songs.")
        return False

    track_ids: list[str] = []
    seen_track_ids: set[str] = set()
    unmatched: list[str] = []

    try:
        for song in journal["songs"]:
            track_id = search_track(
                access_token,
                song["name"],
                song["artists"],
                song.get("album", ""),
                duration_ms=song.get("duration_ms"),
            )
            if track_id and track_id not in seen_track_ids:
                seen_track_ids.add(track_id)
                track_ids.append(track_id)
                print(f"  [OK]   {song['name']} - {', '.join(song['artists'])}")
            else:
                label = f"{song['name']} - {', '.join(song['artists'])}"
                unmatched.append(label)
                print(f"  [MISS] {label}")
    except SpotifyRateLimitError as error:
        raise RuntimeError(str(error)) from error

    print(f"Matched {len(track_ids)}/{len(journal['songs'])} tracks.")
    if unmatched:
        print("Unmatched:", "; ".join(unmatched))

    if not track_ids:
        print("Skipping playlist creation: 0 tracks matched.")
        return False

    if dry_run:
        print("[DRY RUN] Would create playlist:", name)
        return True

    created = create_playlist(access_token, name, description, public=public)
    playlist_id = created["id"]
    playlist_url = created.get("external_urls", {}).get("spotify", "")
    print(f"Created playlist: {name} ({playlist_url or playlist_id})")
    add_tracks_to_playlist(access_token, playlist_id, track_ids)
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync 雀乐 (indie.cn) issues to Spotify.")
    parser.add_argument(
        "--check-latest",
        type=int,
        default=int(os.environ.get("INDIE_CHECK_LATEST", "3")),
        help="How many latest issues from the homepage to check for new playlists.",
    )
    parser.add_argument(
        "--vol",
        type=int,
        default=None,
        help="Sync a specific VOL number instead of checking the latest issues.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Match only; do not create playlists.")
    parser.add_argument("--public", action="store_true", help="Create public playlists (default: private).")
    args = parser.parse_args()

    client_id, client_secret, refresh_token = _load_spotify_creds()
    access_token = get_access_token(client_id, client_secret, refresh_token)

    playlists = list_my_playlists(access_token)
    existing_vols = find_existing_vol_nos(playlists)
    print(f"Existing Spotify playlists: {len(playlists)}; already-synced 雀乐 VOLs: {sorted(existing_vols)}")

    if args.vol is not None:
        target_vols = [args.vol]
    else:
        latest_vols = get_latest_vol_numbers(limit=max(1, args.check_latest))
        print(f"Latest VOLs on indie.cn: {latest_vols}")
        # Process oldest-to-newest so newly created playlists appear newest-on-top
        target_vols = sorted(v for v in latest_vols if v not in existing_vols)

    if not target_vols:
        print("No new 雀乐 issues to sync.")
        return

    created_count = 0
    for vol_no in target_vols:
        if vol_no in existing_vols and args.vol is None:
            continue
        if sync_issue(access_token, vol_no, dry_run=args.dry_run, public=args.public):
            created_count += 1

    print(f"\nDone. {'Would create' if args.dry_run else 'Created'} {created_count} playlist(s).")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
