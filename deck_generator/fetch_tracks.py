#!/usr/bin/env python3
"""
Frogster — Spotify Playlist Fetcher & Release-Year Cleaner

Authenticates with Spotify OAuth2, fetches all tracks from a playlist using the
2026 Spotify Web API endpoint (`GET /v1/playlists/{playlist_id}/items`), cleans
remastered/compilation release years via the MusicBrainz API, and saves the
editable result to `songs.json`.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import secrets
import sys
import time
import urllib.parse
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import musicbrainzngs
import requests
from dotenv import load_dotenv

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = Path(__file__).resolve().parent / "songs.json"
TOKEN_CACHE_PATH = PROJECT_ROOT / ".spotify_token.json"

SPOTIFY_AUTH_URL = "https://accounts.spotify.com/authorize"
SPOTIFY_TOKEN_URL = "https://accounts.spotify.com/api/token"
SPOTIFY_API_BASE = "https://api.spotify.com/v1"
SPOTIFY_SCOPES = (
    "playlist-read-private "
    "user-read-playback-state "
    "user-modify-playback-state"
)

CURRENT_YEAR = datetime.now().year

# Patterns commonly appended to remastered / reissued Spotify track titles
REMASTER_SUFFIX_RE = re.compile(
    r"""
    \s*
    (?:
        [\(\[\{]
        [^\)\]\}]*
        (?:remaster(?:ed)?|anniversary|deluxe|edition|version|mix|mono|stereo|
           bonus\s+track|single\s+version|album\s+version|radio\s+edit|
           \d{4}\s*(?:remaster|mix|version))
        [^\)\]\}]*
        [\)\]\}]
      |
        -\s*
        (?:
            \d{4}\s*(?:digital\s+)?remaster(?:ed)?|
            remaster(?:ed)?(?:\s*\d{4})?|
            single\s+version|
            album\s+version|
            radio\s+edit|
            mono|
            stereo
        ).*$
    )
    """,
    re.IGNORECASE | re.VERBOSE,
)


# ---------------------------------------------------------------------------
# Spotify OAuth2 Helpers
# ---------------------------------------------------------------------------


def load_config() -> tuple[str, str, str]:
    """Load Spotify OAuth2 settings from `.env` / environment variables."""
    load_dotenv(PROJECT_ROOT / ".env")
    client_id = os.getenv("SPOTIFY_CLIENT_ID", "").strip()
    client_secret = os.getenv("SPOTIFY_CLIENT_SECRET", "").strip()
    redirect_uri = os.getenv(
        "SPOTIFY_REDIRECT_URI", "http://127.0.0.1:8000/callback"
    ).strip()

    if not client_id or not client_secret:
        print(
            "Error: SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET must be set in .env",
            file=sys.stderr,
        )
        sys.exit(1)

    return client_id, client_secret, redirect_uri


def _basic_auth_header(client_id: str, client_secret: str) -> str:
    raw = f"{client_id}:{client_secret}".encode("utf-8")
    return "Basic " + base64.b64encode(raw).decode("ascii")


def _load_cached_token() -> dict[str, Any] | None:
    if not TOKEN_CACHE_PATH.exists():
        return None
    try:
        return json.loads(TOKEN_CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _save_cached_token(token_data: dict[str, Any]) -> None:
    TOKEN_CACHE_PATH.write_text(
        json.dumps(token_data, indent=2), encoding="utf-8"
    )


def _refresh_access_token(
    refresh_token: str, client_id: str, client_secret: str
) -> dict[str, Any] | None:
    resp = requests.post(
        SPOTIFY_TOKEN_URL,
        headers={"Authorization": _basic_auth_header(client_id, client_secret)},
        data={
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        },
        timeout=15,
    )
    if not resp.ok:
        return None

    data = resp.json()
    token_data = {
        "access_token": data["access_token"],
        "refresh_token": data.get("refresh_token", refresh_token),
        "expires_at": int(time.time()) + int(data.get("expires_in", 3600)) - 60,
        "scope": data.get("scope", SPOTIFY_SCOPES),
    }
    _save_cached_token(token_data)
    return token_data


def authenticate_spotify(
    client_id: str, client_secret: str, redirect_uri: str
) -> str:
    """Return a valid Spotify access token, running interactive OAuth if needed."""
    cached = _load_cached_token()
    if cached:
        if cached.get("expires_at", 0) > time.time() and cached.get("access_token"):
            return cached["access_token"]
        if cached.get("refresh_token"):
            refreshed = _refresh_access_token(
                cached["refresh_token"], client_id, client_secret
            )
            if refreshed:
                return refreshed["access_token"]

    parsed = urllib.parse.urlparse(redirect_uri)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 8000
    expected_path = parsed.path or "/callback"
    state = secrets.token_urlsafe(16)

    auth_result: dict[str, str | None] = {"code": None, "error": None}

    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            req = urllib.parse.urlparse(self.path)
            if req.path != expected_path:
                self.send_response(404)
                self.end_headers()
                return

            params = urllib.parse.parse_qs(req.query)
            if params.get("state", [None])[0] != state:
                auth_result["error"] = "OAuth state mismatch."
            elif "error" in params:
                auth_result["error"] = params["error"][0]
            elif "code" in params:
                auth_result["code"] = params["code"][0]
            else:
                auth_result["error"] = "Missing authorization code."

            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            if auth_result["code"]:
                body = (
                    "<html><body style='font-family:sans-serif;text-align:center;"
                    "padding:48px;background:#0d1117;color:#e6edf3;'>"
                    "<h1>Frogster Connected!</h1>"
                    "<p>You can close this tab and return to your terminal.</p>"
                    "</body></html>"
                )
            else:
                body = (
                    "<html><body style='font-family:sans-serif;text-align:center;"
                    "padding:48px;background:#0d1117;color:#f85149;'>"
                    f"<h1>Auth Failed</h1><p>{auth_result['error']}</p>"
                    "</body></html>"
                )
            self.wfile.write(body.encode("utf-8"))

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return  # Keep terminal output clean

    params = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": redirect_uri,
            "scope": SPOTIFY_SCOPES,
            "state": state,
        }
    )
    auth_url = f"{SPOTIFY_AUTH_URL}?{params}"

    server = HTTPServer((host, port), CallbackHandler)
    print(f"Opening Spotify login in your browser (listening on {redirect_uri})...")
    print(f"If the browser does not open automatically, visit:\n  {auth_url}\n")
    webbrowser.open(auth_url)

    while auth_result["code"] is None and auth_result["error"] is None:
        server.handle_request()
    server.server_close()

    if auth_result["error"] or not auth_result["code"]:
        print(f"Spotify authentication failed: {auth_result['error']}", file=sys.stderr)
        sys.exit(1)

    token_resp = requests.post(
        SPOTIFY_TOKEN_URL,
        headers={"Authorization": _basic_auth_header(client_id, client_secret)},
        data={
            "grant_type": "authorization_code",
            "code": auth_result["code"],
            "redirect_uri": redirect_uri,
        },
        timeout=15,
    )
    if not token_resp.ok:
        print(
            f"Token exchange failed ({token_resp.status_code}): {token_resp.text}",
            file=sys.stderr,
        )
        sys.exit(1)

    data = token_resp.json()
    token_data = {
        "access_token": data["access_token"],
        "refresh_token": data.get("refresh_token"),
        "expires_at": int(time.time()) + int(data.get("expires_in", 3600)) - 60,
        "scope": data.get("scope", SPOTIFY_SCOPES),
    }
    _save_cached_token(token_data)
    return token_data["access_token"]


# ---------------------------------------------------------------------------
# Spotify Playlist Fetcher (2026 /items endpoint)
# ---------------------------------------------------------------------------


def extract_playlist_id(raw: str) -> str:
    """Extract a playlist ID from a Spotify URL, URI, or bare ID."""
    raw = raw.strip()
    if raw.startswith("spotify:playlist:"):
        return raw.split(":")[-1]
    match = re.search(r"playlist/([A-Za-z0-9]+)", raw)
    if match:
        return match.group(1)
    return raw


def parse_year(date_str: str | None) -> int | None:
    """Extract a plausible 4-digit release year from a date string."""
    if not date_str:
        return None
    match = re.match(r"^(\d{4})", str(date_str).strip())
    if not match:
        return None
    year = int(match.group(1))
    if 1900 <= year <= CURRENT_YEAR:
        return year
    return None


def fetch_playlist_tracks(access_token: str, playlist_id: str) -> list[dict[str, Any]]:
    """
    Fetch all tracks from a Spotify playlist using the 2026 Web API endpoint:
    GET /v1/playlists/{playlist_id}/items (track object lives under `item`).
    """
    headers = {"Authorization": f"Bearer {access_token}"}
    url: str | None = f"{SPOTIFY_API_BASE}/playlists/{playlist_id}/items"
    params: dict[str, Any] | None = {"limit": 100}

    tracks: list[dict[str, Any]] = []
    seen_uris: set[str] = set()
    page = 1

    while url:
        resp = requests.get(url, headers=headers, params=params, timeout=20)
        if resp.status_code == 429:
            retry_after = int(resp.headers.get("Retry-After", "2")) + 1
            print(f"Spotify rate-limited; sleeping {retry_after}s...")
            time.sleep(retry_after)
            continue

        if not resp.ok:
            print(
                f"Spotify API error ({resp.status_code}) on {url}:\n{resp.text}",
                file=sys.stderr,
            )
            sys.exit(1)

        payload = resp.json()
        entries = payload.get("items", [])
        print(f"Fetched page {page} ({len(entries)} items)...")

        for entry in entries:
            if not entry:
                continue
            # 2026 Spotify Web API places the track object under `item`
            item = entry.get("item")
            if not item or item.get("is_local"):
                continue
            if item.get("type") and item.get("type") != "track":
                continue

            uri = item.get("uri", "")
            if not uri.startswith("spotify:track:") or uri in seen_uris:
                continue
            seen_uris.add(uri)

            title = (item.get("name") or "").strip()
            artists = [
                a.get("name", "").strip()
                for a in item.get("artists", [])
                if a.get("name")
            ]
            artist_display = ", ".join(artists) if artists else "Unknown Artist"
            primary_artist = artists[0] if artists else "Unknown Artist"

            album = item.get("album") or {}
            spotify_year = parse_year(album.get("release_date"))

            tracks.append(
                {
                    "uri": uri,
                    "title": title,
                    "artist": artist_display,
                    "primary_artist": primary_artist,
                    "year": spotify_year,
                    "spotify_year": spotify_year,
                    "year_source": "spotify",
                }
            )

        url = payload.get("next")
        params = None  # `next` already includes query params
        page += 1

    return tracks


# ---------------------------------------------------------------------------
# MusicBrainz Earliest Release Year Cleanup
# ---------------------------------------------------------------------------


def clean_title_for_search(title: str) -> str:
    """Strip remaster/deluxe/edit suffixes to improve MusicBrainz matching."""
    cleaned = REMASTER_SUFFIX_RE.sub("", title).strip()
    return cleaned if cleaned else title.strip()


def lookup_earliest_musicbrainz_year(
    title: str, primary_artist: str
) -> int | None:
    """Query MusicBrainz for the earliest official release year of a recording."""
    clean_title = clean_title_for_search(title)
    try:
        result = musicbrainzngs.search_recordings(
            recording=clean_title,
            artist=primary_artist,
            limit=12,
        )
    except Exception:
        return None

    candidate_years: list[int] = []
    for rec in result.get("recording-list", []):
        score = int(rec.get("ext:score", 0))
        if score < 70:
            continue

        # Check recording-level first-release-date
        first_year = parse_year(rec.get("first-release-date"))
        if first_year:
            candidate_years.append(first_year)

        # Check individual releases (prefer Official releases when status is present)
        for release in rec.get("release-list", []):
            status = (release.get("status") or "").lower()
            if status and status != "official":
                continue
            rel_year = parse_year(release.get("date"))
            if rel_year:
                candidate_years.append(rel_year)

    return min(candidate_years) if candidate_years else None


def cleanup_release_years(tracks: list[dict[str, Any]]) -> None:
    """Run a rate-limited MusicBrainz pass to fix remastered/compilation years."""
    musicbrainzngs.set_useragent(
        "Frogster", "1.0", "https://github.com/frogster-party-game"
    )

    total = len(tracks)
    fixed_count = 0
    print(f"\nRunning MusicBrainz release-year cleanup on {total} tracks...")
    print("(Rate-limited to ~1 req/sec per MusicBrainz guidelines)\n")

    for idx, track in enumerate(tracks, start=1):
        title = track["title"]
        primary_artist = track.get("primary_artist") or track["artist"]
        spotify_year = track.get("spotify_year")

        mb_year = lookup_earliest_musicbrainz_year(title, primary_artist)
        time.sleep(1.05)  # Respect MusicBrainz 1 req/sec rate limit

        if mb_year and (spotify_year is None or mb_year < spotify_year):
            track["year"] = mb_year
            track["year_source"] = "musicbrainz"
            fixed_count += 1
            print(
                f"  [{idx:03d}/{total:03d}] FIXED  {spotify_year or '????'} -> {mb_year} | "
                f"{primary_artist} — {title}"
            )
        else:
            print(
                f"  [{idx:03d}/{total:03d}] KEPT   {spotify_year or '????'}         | "
                f"{primary_artist} — {title}"
            )

    print(f"\nMusicBrainz cleanup complete: updated {fixed_count}/{total} release years.")


# ---------------------------------------------------------------------------
# CLI Entry Point
# ---------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fetch a Spotify playlist and clean release years for Frogster."
    )
    parser.add_argument(
        "playlist",
        nargs="?",
        help="Spotify playlist URL, URI, or ID (defaults to SPOTIFY_PLAYLIST_ID in .env).",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"Output JSON file path (default: {DEFAULT_OUTPUT}).",
    )
    parser.add_argument(
        "--skip-musicbrainz",
        action="store_true",
        help="Skip MusicBrainz release-year cleanup (use raw Spotify album years).",
    )
    args = parser.parse_args()

    client_id, client_secret, redirect_uri = load_config()
    raw_playlist = args.playlist or os.getenv("SPOTIFY_PLAYLIST_ID", "").strip()
    if not raw_playlist:
        raw_playlist = input("Enter Spotify playlist URL, URI, or ID: ").strip()
    if not raw_playlist:
        print("Error: No playlist provided.", file=sys.stderr)
        sys.exit(1)

    playlist_id = extract_playlist_id(raw_playlist)
    access_token = authenticate_spotify(client_id, client_secret, redirect_uri)

    print(f"\nFetching tracks for playlist ID: {playlist_id}")
    tracks = fetch_playlist_tracks(access_token, playlist_id)
    if not tracks:
        print("No tracks found in playlist.", file=sys.stderr)
        sys.exit(1)

    print(f"Found {len(tracks)} unique tracks.")

    if not args.skip_musicbrainz:
        cleanup_release_years(tracks)

    # Strip internal helper key before writing clean JSON
    output_records = [
        {
            "uri": t["uri"],
            "title": t["title"],
            "artist": t["artist"],
            "year": t["year"],
            "spotify_year": t["spotify_year"],
            "year_source": t["year_source"],
        }
        for t in tracks
    ]

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(output_records, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    print(f"\nSaved {len(output_records)} tracks to: {args.output}")
    print(
        "Review or tweak any years in songs.json, then run:\n"
        f"  python deck_generator/build_pdf.py --input {args.output}"
    )


if __name__ == "__main__":
    main()
