#!/usr/bin/env python3
"""
Frogster — Spoiler-Free Spotify QR Scanner Backend (FastAPI)

Controls Spotify Connect playback without ever sending track titles, artists,
or album art to the client browser.

Works both locally (with `uvicorn` + `ngrok http 8000`) and on Vercel
serverless (via signed HTTP-only session cookies).
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import time
import urllib.parse
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from itsdangerous import BadSignature, URLSafeSerializer
from pydantic import BaseModel

# ---------------------------------------------------------------------------
# Paths & Environment
# ---------------------------------------------------------------------------

APP_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = APP_DIR.parent
STATIC_DIR = APP_DIR / "static"
TOKEN_FILE = PROJECT_ROOT / ".spotify_token.json"

load_dotenv(PROJECT_ROOT / ".env")

SPOTIFY_CLIENT_ID = os.getenv("SPOTIFY_CLIENT_ID", "").strip()
SPOTIFY_CLIENT_SECRET = os.getenv("SPOTIFY_CLIENT_SECRET", "").strip()
SPOTIFY_REDIRECT_URI_ENV = os.getenv("SPOTIFY_REDIRECT_URI", "").strip()
SESSION_SECRET = os.getenv("SESSION_SECRET", "frogster-dev-secret-change-me").strip()
IS_VERCEL = bool(os.getenv("VERCEL"))

SPOTIFY_AUTH_URL = "https://accounts.spotify.com/authorize"
SPOTIFY_TOKEN_URL = "https://accounts.spotify.com/api/token"
SPOTIFY_API_BASE = "https://api.spotify.com/v1"
SPOTIFY_SCOPES = "user-read-playback-state user-modify-playback-state"

COOKIE_NAME = "frogster_spotify_session"
STATE_COOKIE_NAME = "frogster_oauth_state"

serializer = URLSafeSerializer(SESSION_SECRET, salt="frogster-spotify-v1")

app = FastAPI(title="Frogster Scanner API", version="1.0.0")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ---------------------------------------------------------------------------
# Request Models
# ---------------------------------------------------------------------------


class PlayRequest(BaseModel):
    uri: str
    position_ms: int = 30000


# ---------------------------------------------------------------------------
# Token Storage & Refresh (Local File + Signed HTTP-Only Cookie for Vercel)
# ---------------------------------------------------------------------------


def _basic_auth_header() -> str:
    raw = f"{SPOTIFY_CLIENT_ID}:{SPOTIFY_CLIENT_SECRET}".encode("utf-8")
    return "Basic " + base64.b64encode(raw).decode("ascii")


def _resolve_redirect_uri(request: Request) -> str:
    if SPOTIFY_REDIRECT_URI_ENV:
        return SPOTIFY_REDIRECT_URI_ENV
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    host = request.headers.get("x-forwarded-host", request.headers.get("host", "127.0.0.1:8000"))
    return f"{proto}://{host}/callback"


def _read_token_from_file() -> dict[str, Any] | None:
    if IS_VERCEL or not TOKEN_FILE.exists():
        return None
    try:
        return json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _write_token_to_file(token_data: dict[str, Any]) -> None:
    if IS_VERCEL:
        return
    try:
        TOKEN_FILE.write_text(json.dumps(token_data, indent=2), encoding="utf-8")
    except OSError:
        pass


def _read_token(request: Request) -> dict[str, Any] | None:
    cookie_val = request.cookies.get(COOKIE_NAME)
    if cookie_val:
        try:
            data = serializer.loads(cookie_val)
            if isinstance(data, dict) and data.get("access_token"):
                return data
        except BadSignature:
            pass
    return _read_token_from_file()


def _attach_token_cookie(response: Response, token_data: dict[str, Any], request: Request) -> None:
    signed = serializer.dumps(token_data)
    is_https = (
        request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    )
    response.set_cookie(
        key=COOKIE_NAME,
        value=signed,
        httponly=True,
        secure=is_https,
        samesite="lax",
        max_age=60 * 60 * 24 * 30,  # 30 days
    )


async def _get_valid_access_token(
    request: Request, response: Response
) -> str:
    """Return a valid Spotify access token, refreshing automatically if expired."""
    token_data = _read_token(request)
    if not token_data or not token_data.get("access_token"):
        raise HTTPException(
            status_code=401,
            detail={
                "code": "NOT_AUTHENTICATED",
                "message": "Not connected to Spotify. Tap 'Connect Spotify' to sign in.",
            },
        )

    if token_data.get("expires_at", 0) > time.time():
        return token_data["access_token"]

    refresh_token = token_data.get("refresh_token")
    if not refresh_token:
        raise HTTPException(
            status_code=401,
            detail={
                "code": "TOKEN_EXPIRED",
                "message": "Spotify session expired. Please reconnect.",
            },
        )

    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.post(
            SPOTIFY_TOKEN_URL,
            headers={"Authorization": _basic_auth_header()},
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
            },
        )

    if resp.status_code != 200:
        raise HTTPException(
            status_code=401,
            detail={
                "code": "REFRESH_FAILED",
                "message": "Could not refresh Spotify session. Please reconnect.",
            },
        )

    data = resp.json()
    updated = {
        "access_token": data["access_token"],
        "refresh_token": data.get("refresh_token", refresh_token),
        "expires_at": int(time.time()) + int(data.get("expires_in", 3600)) - 60,
    }
    _write_token_to_file(updated)
    _attach_token_cookie(response, updated, request)
    return updated["access_token"]


def _handle_spotify_error(resp: httpx.Response) -> JSONResponse:
    """Translate Spotify Connect errors into clear, spoiler-free UI messages."""
    reason = ""
    raw_message = ""
    try:
        err = resp.json().get("error", {})
        reason = err.get("reason", "")
        raw_message = err.get("message", "")
    except Exception:
        raw_message = resp.text

    if resp.status_code == 404 or reason == "NO_ACTIVE_DEVICE":
        return JSONResponse(
            status_code=404,
            content={
                "code": "NO_ACTIVE_DEVICE",
                "message": (
                    "No active Spotify device found. Open Spotify on your phone, "
                    "speaker, or TV and tap Play then Pause once to wake it up, "
                    "then scan again."
                ),
            },
        )

    if resp.status_code == 403 and reason == "PREMIUM_REQUIRED":
        return JSONResponse(
            status_code=403,
            content={
                "code": "PREMIUM_REQUIRED",
                "message": "Spotify Premium is required to control playback via Spotify Connect.",
            },
        )

    if resp.status_code == 401:
        return JSONResponse(
            status_code=401,
            content={
                "code": "UNAUTHORIZED",
                "message": "Spotify session expired. Please reconnect.",
            },
        )

    return JSONResponse(
        status_code=resp.status_code,
        content={
            "code": reason or "SPOTIFY_ERROR",
            "message": raw_message or "Spotify playback request failed.",
        },
    )


# ---------------------------------------------------------------------------
# Web & OAuth Routes
# ---------------------------------------------------------------------------


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/login")
async def login(request: Request) -> RedirectResponse:
    if not SPOTIFY_CLIENT_ID or not SPOTIFY_CLIENT_SECRET:
        raise HTTPException(
            status_code=500,
            detail="SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET are not configured.",
        )

    state = secrets.token_urlsafe(16)
    redirect_uri = _resolve_redirect_uri(request)
    params = urllib.parse.urlencode(
        {
            "client_id": SPOTIFY_CLIENT_ID,
            "response_type": "code",
            "redirect_uri": redirect_uri,
            "scope": SPOTIFY_SCOPES,
            "state": state,
        }
    )
    resp = RedirectResponse(f"{SPOTIFY_AUTH_URL}?{params}")
    resp.set_cookie(
        key=STATE_COOKIE_NAME,
        value=state,
        httponly=True,
        samesite="lax",
        max_age=600,
    )
    return resp


@app.get("/callback")
async def callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    if error:
        return RedirectResponse(f"/?auth_error={urllib.parse.quote(error)}")

    expected_state = request.cookies.get(STATE_COOKIE_NAME)
    if not code or not state or (expected_state and state != expected_state):
        return RedirectResponse("/?auth_error=invalid_state")

    redirect_uri = _resolve_redirect_uri(request)
    async with httpx.AsyncClient(timeout=15) as client:
        token_resp = await client.post(
            SPOTIFY_TOKEN_URL,
            headers={"Authorization": _basic_auth_header()},
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
            },
        )

    if token_resp.status_code != 200:
        return RedirectResponse("/?auth_error=token_exchange_failed")

    data = token_resp.json()
    token_data = {
        "access_token": data["access_token"],
        "refresh_token": data.get("refresh_token"),
        "expires_at": int(time.time()) + int(data.get("expires_in", 3600)) - 60,
    }
    _write_token_to_file(token_data)

    resp = RedirectResponse("/")
    _attach_token_cookie(resp, token_data, request)
    resp.delete_cookie(STATE_COOKIE_NAME)
    return resp


@app.post("/api/logout")
async def logout() -> JSONResponse:
    if not IS_VERCEL and TOKEN_FILE.exists():
        try:
            TOKEN_FILE.unlink()
        except OSError:
            pass
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE_NAME)
    return resp


# ---------------------------------------------------------------------------
# Spoiler-Free Playback API
# ---------------------------------------------------------------------------


@app.get("/api/status")
async def status(request: Request) -> JSONResponse:
    """Check whether Spotify is connected (never leaks track info)."""
    token = _read_token(request)
    return JSONResponse(
        {
            "mode": "backend",
            "authenticated": bool(token and token.get("access_token")),
        }
    )


@app.post("/api/play")
async def play_track(
    payload: PlayRequest, request: Request, response: Response
) -> Response:
    """Start playing a scanned spotify:track URI at position_ms (default 30s)."""
    uri = payload.uri.strip()
    if not uri.startswith("spotify:track:"):
        raise HTTPException(
            status_code=400,
            detail={
                "code": "INVALID_URI",
                "message": "QR code does not contain a valid Spotify track URI.",
            },
        )

    access_token = await _get_valid_access_token(request, response)
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.put(
            f"{SPOTIFY_API_BASE}/me/player/play",
            headers={"Authorization": f"Bearer {access_token}"},
            json={"uris": [uri], "position_ms": max(0, payload.position_ms)},
        )

    if resp.status_code in (200, 202, 204):
        return JSONResponse({"ok": True, "playing": True})
    return _handle_spotify_error(resp)


@app.post("/api/pause")
async def pause_playback(request: Request, response: Response) -> Response:
    access_token = await _get_valid_access_token(request, response)
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.put(
            f"{SPOTIFY_API_BASE}/me/player/pause",
            headers={"Authorization": f"Bearer {access_token}"},
        )

    if resp.status_code in (200, 202, 204):
        return JSONResponse({"ok": True, "playing": False})
    return _handle_spotify_error(resp)


@app.post("/api/resume")
async def resume_playback(request: Request, response: Response) -> Response:
    access_token = await _get_valid_access_token(request, response)
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.put(
            f"{SPOTIFY_API_BASE}/me/player/play",
            headers={"Authorization": f"Bearer {access_token}"},
        )

    if resp.status_code in (200, 202, 204):
        return JSONResponse({"ok": True, "playing": True})
    return _handle_spotify_error(resp)


@app.post("/api/skip-forward")
async def skip_forward(request: Request, response: Response) -> Response:
    """Jump ahead +15 seconds on the currently playing track (zero spoilers)."""
    access_token = await _get_valid_access_token(request, response)
    headers = {"Authorization": f"Bearer {access_token}"}

    async with httpx.AsyncClient(timeout=15) as client:
        state_resp = await client.get(f"{SPOTIFY_API_BASE}/me/player", headers=headers)
        if state_resp.status_code == 204:
            return JSONResponse(
                status_code=404,
                content={
                    "code": "NO_ACTIVE_DEVICE",
                    "message": "No active Spotify playback found. Scan a card or tap play/pause in Spotify first.",
                },
            )
        if state_resp.status_code != 200:
            return _handle_spotify_error(state_resp)

        state = state_resp.json()
        current_ms = int(state.get("progress_ms") or 0)
        duration_ms = int((state.get("item") or {}).get("duration_ms") or 0)
        target_ms = current_ms + 15000
        if duration_ms > 0:
            target_ms = min(target_ms, max(0, duration_ms - 1000))

        seek_resp = await client.put(
            f"{SPOTIFY_API_BASE}/me/player/seek",
            headers=headers,
            params={"position_ms": target_ms},
        )

    if seek_resp.status_code in (200, 202, 204):
        return JSONResponse({"ok": True, "skipped_ms": 15000})
    return _handle_spotify_error(seek_resp)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("scanner_app.main:app", host="0.0.0.0", port=8000, reload=True)
