#!/usr/bin/env python3
"""
Frogster — Printable Duplex A4 PDF Deck & Bingo Board Generator

Reads `songs.json` and produces `frogster_deck.pdf`:
  - A4, high-contrast black-and-white design (300+ DPI QR codes)
  - 65 x 65 mm cards in a 3 x 4 grid (12 cards/page) with corner crop marks
  - Duplex-aligned backs: columns mirrored (Col 1 <-> Col 3) for Flip on Long Edge
  - First 4 card slots: matching 65 x 65 mm Frogster Game Rules cards
  - Remaining slots: Song cards (Front = QR + FROGSTER + frog icon, Back = Artist / YEAR / Title)
  - Final 3 A4 pages: 6 unique half-page 5x5 Frogster Bingo boards (2 per A4 sheet)
"""

from __future__ import annotations

import argparse
import io
import json
import random
import sys
from pathlib import Path
from typing import Any

import qrcode
from PIL import Image
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfgen import canvas

# ---------------------------------------------------------------------------
# Layout Constants (A4 = 210 x 297 mm)
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_INPUT = Path(__file__).resolve().parent / "songs.json"
SAMPLE_INPUT = Path(__file__).resolve().parent / "sample_songs.json"
DEFAULT_OUTPUT = Path(__file__).resolve().parent / "frogster_deck.pdf"
DEFAULT_ICON = PROJECT_ROOT / "assets" / "frog_icon.png"

PAGE_W, PAGE_H = A4
COLS = 3
ROWS = 4
CARDS_PER_PAGE = COLS * ROWS

CARD_SIZE = 65 * mm
GRID_W = COLS * CARD_SIZE  # 195 mm
GRID_H = ROWS * CARD_SIZE  # 260 mm
MARGIN_X = (PAGE_W - GRID_W) / 2.0  # 7.5 mm (symmetric for duplex!)
MARGIN_Y = (PAGE_H - GRID_H) / 2.0  # 18.5 mm (symmetric for duplex!)

FRAME_INSET = 3.2 * mm
SAFE_INSET = 5.2 * mm

# ---------------------------------------------------------------------------
# Rules Cards Content (First 4 slots of the deck)
# ---------------------------------------------------------------------------

RULES_CARDS: list[dict[str, Any]] = [
    {
        "kind": "rules",
        "badge": "RULES 1 / 4",
        "title": "Frogster: Classic Mode",
        "subtitle": "Build the Timeline",
        "bullets": [
            "Each player starts with 1 face-up card (year visible) and 2 Frog Tokens.",
            "On your turn, scan the top card. Guess where it fits in your timeline.",
            "Flip to reveal: if the year fits, keep the card! Ties count as correct.",
            "Name the Artist + Song Title before flipping to earn +1 Frog Token.",
            "First player to 10 cards in their timeline wins!",
        ],
    },
    {
        "kind": "rules",
        "badge": "RULES 2 / 4",
        "title": "Frogster: Bingo Mode",
        "subtitle": "Simultaneous Play",
        "bullets": [
            "Give each player a 5x5 Frogster Bingo sheet and a pen or tokens.",
            "Toggle Bingo Mode in the scanner app (30-second countdown timer).",
            "Scan a card. Before the chime, everyone picks ONE open square to aim for.",
            "Flip the card: if you nailed your square's challenge, mark it off!",
            "First player to complete 5 in a row (H, V, or diagonal) shouts FROGSTER!",
        ],
    },
    {
        "kind": "rules",
        "badge": "RULES 3 / 4",
        "title": "Tokens & Stealing",
        "subtitle": "Frog Token Powers",
        "bullets": [
            "EARN: Call out exact Artist + Title on your turn (+1 token, max 5).",
            "STEAL (1 token): Before a rival flips, shout FROGSTER! and place a token on a different timeline spot. If they miss and you hit, steal the card!",
            "SWAP (1 token): Skip the current song and draw a fresh card.",
            "BUY (3 tokens): Trade 3 tokens to add a blind card straight to your timeline.",
        ],
    },
    {
        "kind": "rules",
        "badge": "RULES 4 / 4",
        "title": "Quick Setup",
        "subtitle": "Ready in 60 Seconds",
        "bullets": [
            "1. Open Spotify on your speaker, phone, or TV and tap Play then Pause once.",
            "2. Open the Frogster Scanner web app on the host phone and log in.",
            "3. Point camera at a card's QR code — audio jumps to 0:30 automatically.",
            "4. Screen stays spoiler-free! Use Pause, +15s, or Bingo 30s timer.",
            "5. Flip the card only after guesses are locked in. Have fun!",
        ],
    },
]

# ---------------------------------------------------------------------------
# Bingo Board Categories
# ---------------------------------------------------------------------------

BINGO_CATEGORIES: list[str] = [
    "Exact Year\n(±2 Years)",
    "Correct\nDecade",
    "Artist\nName",
    "Song\nTitle",
    "Before / After\n2000",
    "Before / After\n1990",
    "Exact Year\n(±4 Years)",
    "Artist OR\nSong Title",
    "Solo Act\nor Band?",
    "Exact Year\n(±2 Years)",
    "Correct\nDecade",
    "Artist\nName",
    "Song\nTitle",
    "Before / After\n2000",
    "Correct\nDecade",
    "Artist\nName",
    "Song\nTitle",
    "Before / After\n2010",
    "Exact Year\n(±3 Years)",
    "Artist +\nDecade",
    "Song Title\n(First Word)",
    "Before / After\n1985",
    "Correct\nDecade",
    "Exact Year\n(±5 Years)",
]


# ---------------------------------------------------------------------------
# Asset & Drawing Helpers
# ---------------------------------------------------------------------------


def load_frog_icon(icon_path: Path) -> ImageReader | None:
    """
    Load custom frog_icon.png, convert it to crisp high-contrast black-and-white
    (turning colored fills like bright green into solid black while keeping white
    details like eyes white), auto-crop excess whitespace, and return an ImageReader.
    """
    if not icon_path.exists():
        return None
    try:
        img = Image.open(icon_path).convert("RGBA")
        # Composite onto pure white background
        bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
        bg.paste(img, mask=img.split()[3])
        rgb = bg.convert("RGB")

        # Convert any non-white pixel (including bright green) to solid black;
        # keep near-white background & white eye cutouts pure white.
        w, h = rgb.size
        src = rgb.load()
        bw = Image.new("L", (w, h), 255)
        dst = bw.load()
        for py in range(h):
            for px in range(w):
                r, g, b = src[px, py]
                # Near-white pixels stay white; anything colored or dark turns black
                if r >= 235 and g >= 235 and b >= 235:
                    dst[px, py] = 255
                else:
                    dst[px, py] = 0

        # Auto-crop empty white border so the frog fills its box cleanly
        inv_bbox = bw.point(lambda p: 255 - p).getbbox()
        if inv_bbox:
            bw = bw.crop(inv_bbox)
            # Make it square with a tiny 6% breathing margin so preserveAspectRatio is exact
            cw, ch = bw.size
            side = int(max(cw, ch) * 1.08)
            square = Image.new("L", (side, side), 255)
            square.paste(bw, ((side - cw) // 2, (side - ch) // 2))
            bw = square

        buf = io.BytesIO()
        bw.convert("RGB").save(buf, format="PNG")
        buf.seek(0)
        return ImageReader(buf)
    except Exception as exc:
        print(f"Warning: Could not load {icon_path} ({exc}); using vector frog fallback.")
        return None


def draw_vector_frog(c: canvas.Canvas, cx: float, cy: float, size: float) -> None:
    """Draw a crisp, high-contrast minimalist B&W vector frog emblem."""
    r = size * 0.42
    c.saveState()
    c.setStrokeColorRGB(0, 0, 0)
    c.setFillColorRGB(0, 0, 0)
    c.setLineWidth(max(0.7, size * 0.06))

    # Head oval (white fill, black outline)
    c.setFillColorRGB(1, 1, 1)
    c.ellipse(cx - r * 1.15, cy - r * 0.78, cx + r * 1.15, cy + r * 0.62, stroke=1, fill=1)

    # Eye bumps
    eye_r = r * 0.42
    eye_y = cy + r * 0.52
    eye_dx = r * 0.58
    for sign in (-1, 1):
        ex = cx + sign * eye_dx
        c.setFillColorRGB(1, 1, 1)
        c.circle(ex, eye_y, eye_r, stroke=1, fill=1)
        # Pupils
        c.setFillColorRGB(0, 0, 0)
        c.circle(ex, eye_y + eye_r * 0.05, eye_r * 0.45, stroke=0, fill=1)
        # Tiny eye shine
        c.setFillColorRGB(1, 1, 1)
        c.circle(ex + eye_r * 0.14, eye_y + eye_r * 0.18, eye_r * 0.14, stroke=0, fill=1)

    # Nostrils
    c.setFillColorRGB(0, 0, 0)
    c.circle(cx - r * 0.18, cy + r * 0.02, r * 0.07, stroke=0, fill=1)
    c.circle(cx + r * 0.18, cy + r * 0.02, r * 0.07, stroke=0, fill=1)

    # Wide frog smile arc
    c.setLineWidth(max(0.8, size * 0.065))
    c.arc(cx - r * 0.72, cy - r * 0.55, cx + r * 0.72, cy + r * 0.05, startAng=200, extent=140)
    c.restoreState()


def draw_frog_icon(
    c: canvas.Canvas,
    cx: float,
    cy: float,
    size: float,
    icon_reader: ImageReader | None,
) -> None:
    """Draw custom frog_icon.png centered at (cx, cy) or vector frog fallback."""
    if icon_reader is not None:
        c.drawImage(
            icon_reader,
            cx - size / 2.0,
            cy - size / 2.0,
            width=size,
            height=size,
            preserveAspectRatio=True,
            anchor="c",
        )
    else:
        draw_vector_frog(c, cx, cy, size)


def make_qr_image(uri: str) -> ImageReader:
    """
    Generate a high-DPI (>300 DPI) black-and-white QR code encoding ONLY the raw URI.
    Uses ERROR_CORRECT_H (30% recovery) so the centered frog logo never breaks scanning.
    """
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_H,
        box_size=14,
        border=1,
    )
    qr.add_data(uri)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return ImageReader(buf)


def draw_fitted_text(
    c: canvas.Canvas,
    text: str,
    cx: float,
    box_bottom: float,
    box_height: float,
    max_width: float,
    font_name: str,
    max_font_size: float,
    min_font_size: float = 6.5,
    max_lines: int = 3,
    line_leading_ratio: float = 1.18,
    valign: str = "center",
) -> None:
    """Auto-wrap and auto-shrink text so it never overflows its bounding box."""
    clean = " ".join(str(text or "").split())
    if not clean:
        return

    chosen_size = min_font_size
    chosen_lines: list[str] = [clean]

    size = max_font_size
    while size >= min_font_size:
        lines = simpleSplit(clean, font_name, size, max_width)
        line_h = size * line_leading_ratio
        total_h = len(lines) * line_h
        if len(lines) <= max_lines and total_h <= box_height:
            chosen_size = size
            chosen_lines = lines
            break
        size -= 0.5
    else:
        chosen_size = min_font_size
        chosen_lines = simpleSplit(clean, font_name, min_font_size, max_width)[:max_lines]
        if chosen_lines and len(simpleSplit(clean, font_name, min_font_size, max_width)) > max_lines:
            last = chosen_lines[-1]
            while c.stringWidth(last + "…", font_name, min_font_size) > max_width and len(last) > 1:
                last = last[:-1]
            chosen_lines[-1] = last.rstrip() + "…"

    c.setFont(font_name, chosen_size)
    line_h = chosen_size * line_leading_ratio
    total_h = len(chosen_lines) * line_h

    if valign == "top":
        start_y = box_bottom + box_height - chosen_size
    elif valign == "bottom":
        start_y = box_bottom + (len(chosen_lines) - 1) * line_h + chosen_size * 0.2
    else:  # center
        start_y = box_bottom + (box_height + total_h) / 2.0 - chosen_size * 0.88

    for i, line in enumerate(chosen_lines):
        c.drawCentredString(cx, start_y - i * line_h, line)


# ---------------------------------------------------------------------------
# Grid & Crop Marks
# ---------------------------------------------------------------------------


def card_origin(col: int, row: int) -> tuple[float, float]:
    """
    Return bottom-left (x, y) of card at (col, row), where row=0 is the TOP row
    and col=0 is the LEFT column.
    """
    x = MARGIN_X + col * CARD_SIZE
    y = PAGE_H - MARGIN_Y - (row + 1) * CARD_SIZE
    return x, y


def draw_crop_marks(c: canvas.Canvas, is_back: bool = False) -> None:
    """
    Draw straight-line cutting guides for fast trimming (only 9 straight cuts per page:
    4 vertical + 5 horizontal).
    - Front side: full-length ultra-light dashed cut lines along every grid boundary
      so you can slice straight across with a paper trimmer, ruler, or scissors.
    - Back side: outer margin crop marks only (so minor duplex printer shift never
      leaves stray cut lines on the back of a card).
    """
    c.saveState()
    mark_len = 4.5 * mm
    gap = 1.0 * mm

    # Outer edge crop marks on both sides
    c.setStrokeColorRGB(0.55, 0.55, 0.55)
    c.setLineWidth(0.4)
    for col in range(COLS + 1):
        x = MARGIN_X + col * CARD_SIZE
        c.line(x, PAGE_H - MARGIN_Y + gap, x, PAGE_H - MARGIN_Y + gap + mark_len)
        c.line(x, MARGIN_Y - gap, x, MARGIN_Y - gap - mark_len)

    for row in range(ROWS + 1):
        y = MARGIN_Y + row * CARD_SIZE
        c.line(MARGIN_X - gap, y, MARGIN_X - gap - mark_len, y)
        c.line(PAGE_W - MARGIN_X + gap, y, PAGE_W - MARGIN_X + gap + mark_len, y)

    # Full-length faint dashed cut grid on the Front (QR) side for effortless straight cuts
    if not is_back:
        c.setStrokeColorRGB(0.75, 0.75, 0.75)
        c.setLineWidth(0.35)
        c.setDash(3, 3)
        for col in range(COLS + 1):
            x = MARGIN_X + col * CARD_SIZE
            c.line(x, MARGIN_Y, x, PAGE_H - MARGIN_Y)
        for row in range(ROWS + 1):
            y = MARGIN_Y + row * CARD_SIZE
            c.line(MARGIN_X, y, PAGE_W - MARGIN_X, y)
        c.setDash()

    # Subtle page-edge duplex alignment guide note in the outer margin
    c.setFillColorRGB(0.55, 0.55, 0.55)
    c.setFont("Helvetica", 6.5)
    side_label = (
        "BACK (MIRRORED FOR DUPLEX — FLIP ON LONG EDGE)"
        if is_back
        else "FRONT (QR SIDE — CUT STRAIGHT ALONG DASHED GRID LINES)"
    )
    c.drawCentredString(PAGE_W / 2.0, 5.5 * mm, f"FROGSTER DECK  •  {side_label}")
    c.restoreState()


def draw_card_frame(c: canvas.Canvas, x: float, y: float, double_border: bool = False) -> None:
    """Draw a crisp B&W square inner border inside a 65x65 mm card."""
    c.saveState()
    c.setStrokeColorRGB(0, 0, 0)
    c.setLineWidth(1.2)
    fx = x + FRAME_INSET
    fy = y + FRAME_INSET
    fw = CARD_SIZE - 2 * FRAME_INSET
    fh = CARD_SIZE - 2 * FRAME_INSET
    c.rect(fx, fy, fw, fh, stroke=1, fill=0)

    if double_border:
        c.setLineWidth(0.4)
        inset2 = FRAME_INSET + 1.2 * mm
        c.rect(
            x + inset2,
            y + inset2,
            CARD_SIZE - 2 * inset2,
            CARD_SIZE - 2 * inset2,
            stroke=1,
            fill=0,
        )
    c.restoreState()


# ---------------------------------------------------------------------------
# Song Card Renderers
# ---------------------------------------------------------------------------


def draw_song_front(
    c: canvas.Canvas,
    x: float,
    y: float,
    song: dict[str, Any],
    icon_reader: ImageReader | None,
) -> None:
    """Front (QR side): FROGSTER header + large QR code with B&W frog icon centered inside."""
    cx = x + CARD_SIZE / 2.0
    draw_card_frame(c, x, y, double_border=False)

    # Top title: FROGSTER
    c.saveState()
    c.setFillColorRGB(0, 0, 0)
    c.setFont("Helvetica-Bold", 11.5)
    c.drawCentredString(cx, y + CARD_SIZE - 9.6 * mm, "F R O G S T E R")

    # Subtle divider line below header
    c.setStrokeColorRGB(0, 0, 0)
    c.setLineWidth(0.5)
    c.line(x + 10 * mm, y + CARD_SIZE - 11.4 * mm, x + CARD_SIZE - 10 * mm, y + CARD_SIZE - 11.4 * mm)

    # Large centered QR Code encoding ONLY raw spotify:track:... URI (ERROR_CORRECT_H)
    qr_size = 41.0 * mm
    qr_x = cx - qr_size / 2.0
    qr_y = y + 9.2 * mm
    qr_cy = qr_y + qr_size / 2.0
    qr_reader = make_qr_image(song["uri"])
    c.drawImage(qr_reader, qr_x, qr_y, width=qr_size, height=qr_size)

    # Crisp white badge in the exact center of the QR code (~23% width -> <6% area, well within 30% ECC)
    badge_size = qr_size * 0.24
    c.setFillColorRGB(1, 1, 1)
    c.setStrokeColorRGB(0, 0, 0)
    c.setLineWidth(0.6)
    c.rect(
        cx - badge_size / 2.0,
        qr_cy - badge_size / 2.0,
        badge_size,
        badge_size,
        stroke=1,
        fill=1,
    )

    # B&W Frog icon centered inside the QR badge
    draw_frog_icon(c, cx, qr_cy, badge_size * 0.80, icon_reader)

    # Clean minimal footer caption
    c.setFillColorRGB(0, 0, 0)
    c.setFont("Helvetica-Bold", 6.2)
    c.drawCentredString(cx, y + 5.6 * mm, "S C A N   T O   P L A Y")
    c.restoreState()


def draw_song_back(c: canvas.Canvas, x: float, y: float, song: dict[str, Any]) -> None:
    """Back (Answer side): Artist above, huge bold YEAR in center, Song Title below."""
    cx = x + CARD_SIZE / 2.0
    inner_w = CARD_SIZE - 2 * SAFE_INSET
    draw_card_frame(c, x, y, double_border=True)

    c.saveState()
    c.setFillColorRGB(0, 0, 0)

    # Top: Artist name (auto-wrap / auto-shrink)
    artist = song.get("artist") or "Unknown Artist"
    draw_fitted_text(
        c,
        artist,
        cx=cx,
        box_bottom=y + CARD_SIZE - 20.5 * mm,
        box_height=13.5 * mm,
        max_width=inner_w,
        font_name="Helvetica-Bold",
        max_font_size=10.5,
        min_font_size=6.5,
        max_lines=3,
        valign="center",
    )

    # Decorative hairline dividers framing the YEAR
    c.setStrokeColorRGB(0, 0, 0)
    c.setLineWidth(0.6)
    c.line(x + 12 * mm, y + CARD_SIZE - 21.8 * mm, x + CARD_SIZE - 12 * mm, y + CARD_SIZE - 21.8 * mm)
    c.line(x + 12 * mm, y + 21.8 * mm, x + CARD_SIZE - 12 * mm, y + 21.8 * mm)

    # Center: Huge bold YEAR
    year_str = str(song.get("year") or "????")
    c.setFont("Helvetica-Bold", 36)
    c.drawCentredString(cx, y + CARD_SIZE / 2.0 - 4.4 * mm, year_str)

    # Bottom: Song Title (auto-wrap / auto-shrink)
    title = song.get("title") or "Unknown Title"
    draw_fitted_text(
        c,
        title,
        cx=cx,
        box_bottom=y + 7.2 * mm,
        box_height=13.5 * mm,
        max_width=inner_w,
        font_name="Helvetica-Oblique",
        max_font_size=10.0,
        min_font_size=6.5,
        max_lines=3,
        valign="center",
    )
    c.restoreState()


# ---------------------------------------------------------------------------
# Rules Card Renderers (65 x 65 mm)
# ---------------------------------------------------------------------------


def draw_rules_front(
    c: canvas.Canvas,
    x: float,
    y: float,
    rule_card: dict[str, Any],
    icon_reader: ImageReader | None,
) -> None:
    """Front cover of a 65x65 mm Frogster Rules card."""
    cx = x + CARD_SIZE / 2.0
    inner_w = CARD_SIZE - 2 * SAFE_INSET
    draw_card_frame(c, x, y, double_border=True)

    c.saveState()
    # Solid black top badge pill
    pill_w = 28 * mm
    pill_h = 5.4 * mm
    pill_x = cx - pill_w / 2.0
    pill_y = y + CARD_SIZE - 12.2 * mm
    c.setFillColorRGB(0, 0, 0)
    c.roundRect(pill_x, pill_y, pill_w, pill_h, 1.5 * mm, stroke=0, fill=1)
    c.setFillColorRGB(1, 1, 1)
    c.setFont("Helvetica-Bold", 7.5)
    c.drawCentredString(cx, pill_y + 1.6 * mm, rule_card["badge"])

    # Frog icon in upper center
    draw_frog_icon(c, cx, y + CARD_SIZE - 22.8 * mm, 13.5 * mm, icon_reader)

    # Card title
    c.setFillColorRGB(0, 0, 0)
    draw_fitted_text(
        c,
        rule_card["title"],
        cx=cx,
        box_bottom=y + 15.5 * mm,
        box_height=14.0 * mm,
        max_width=inner_w,
        font_name="Helvetica-Bold",
        max_font_size=12.5,
        min_font_size=8.5,
        max_lines=2,
        valign="center",
    )

    # Subtitle
    c.setFont("Helvetica-Oblique", 8.0)
    c.drawCentredString(cx, y + 10.5 * mm, rule_card["subtitle"])
    c.restoreState()


def draw_rules_back(c: canvas.Canvas, x: float, y: float, rule_card: dict[str, Any]) -> None:
    """Back (rules text side) of a 65x65 mm Frogster Rules card."""
    cx = x + CARD_SIZE / 2.0
    left = x + SAFE_INSET
    inner_w = CARD_SIZE - 2 * SAFE_INSET
    draw_card_frame(c, x, y, double_border=False)

    c.saveState()
    c.setFillColorRGB(0, 0, 0)

    # Header bar
    c.setFont("Helvetica-Bold", 8.5)
    c.drawCentredString(cx, y + CARD_SIZE - 9.2 * mm, rule_card["title"].upper())
    c.setLineWidth(0.6)
    c.line(left, y + CARD_SIZE - 10.8 * mm, left + inner_w, y + CARD_SIZE - 10.8 * mm)

    # Fit bullet points cleanly into remaining box height
    avail_h = CARD_SIZE - 16.5 * mm
    bullets: list[str] = rule_card["bullets"]

    font_name = "Helvetica"
    chosen_size = 6.0
    chosen_blocks: list[list[str]] = []

    size = 7.4
    while size >= 5.4:
        blocks = [simpleSplit("• " + b, font_name, size, inner_w) for b in bullets]
        line_h = size * 1.22
        para_gap = size * 0.45
        total_h = sum(len(blk) * line_h for blk in blocks) + para_gap * (len(blocks) - 1)
        if total_h <= avail_h:
            chosen_size = size
            chosen_blocks = blocks
            break
        size -= 0.25
    else:
        chosen_size = 5.4
        chosen_blocks = [simpleSplit("• " + b, font_name, 5.4, inner_w) for b in bullets]

    c.setFont(font_name, chosen_size)
    line_h = chosen_size * 1.22
    para_gap = chosen_size * 0.45
    cursor_y = y + CARD_SIZE - 13.0 * mm - chosen_size

    for block in chosen_blocks:
        for line in block:
            c.drawString(left, cursor_y, line)
            cursor_y -= line_h
        cursor_y -= para_gap

    c.restoreState()


# ---------------------------------------------------------------------------
# Printable 5x5 Frogster Bingo Boards (2 half-page boards per A4 sheet)
# ---------------------------------------------------------------------------


def generate_bingo_grid(rng: random.Random) -> list[list[str]]:
    """Create a unique 5x5 Bingo grid with 'FREE FROG SPACE' in the center."""
    pool = BINGO_CATEGORIES.copy()
    rng.shuffle(pool)
    selected = pool[:24]

    grid: list[list[str]] = []
    idx = 0
    for r in range(5):
        row_cells: list[str] = []
        for col in range(5):
            if r == 2 and col == 2:
                row_cells.append("FREE_FROG")
            else:
                row_cells.append(selected[idx])
                idx += 1
        grid.append(row_cells)
    return grid


def draw_bingo_board(
    c: canvas.Canvas,
    board_num: int,
    origin_y: float,
    half_height: float,
    grid: list[list[str]],
    icon_reader: ImageReader | None,
) -> None:
    """Draw one half-A4 5x5 Frogster Bingo board."""
    margin_x = 14 * mm
    margin_y = 9 * mm
    board_w = PAGE_W - 2 * margin_x
    board_h = half_height - 2 * margin_y
    bx = margin_x
    by = origin_y + margin_y

    c.saveState()
    # Outer board border
    c.setStrokeColorRGB(0, 0, 0)
    c.setLineWidth(1.4)
    c.roundRect(bx, by, board_w, board_h, 3 * mm, stroke=1, fill=0)

    # Header section
    header_y = by + board_h - 14.5 * mm
    draw_frog_icon(c, bx + 11 * mm, header_y + 4.2 * mm, 10.5 * mm, icon_reader)

    c.setFillColorRGB(0, 0, 0)
    c.setFont("Helvetica-Bold", 17)
    c.drawString(bx + 19 * mm, header_y + 2.2 * mm, "FROGSTER BINGO")

    c.setFont("Helvetica", 8.5)
    c.drawRightString(bx + board_w - 6 * mm, header_y + 6.5 * mm, f"Board #{board_num}")
    c.drawRightString(bx + board_w - 6 * mm, header_y + 1.5 * mm, "Player: ______________________")

    # 5x5 Grid
    grid_top = header_y - 2.5 * mm
    grid_bottom = by + 9.0 * mm
    grid_h = grid_top - grid_bottom
    grid_w = board_w - 12 * mm
    gx = bx + 6 * mm
    cell_w = grid_w / 5.0
    cell_h = grid_h / 5.0

    c.setLineWidth(1.0)
    c.rect(gx, grid_bottom, grid_w, grid_h, stroke=1, fill=0)

    for r in range(5):
        for col in range(5):
            cx_left = gx + col * cell_w
            cy_bottom = grid_top - (r + 1) * cell_h
            c.setLineWidth(0.6)
            c.rect(cx_left, cy_bottom, cell_w, cell_h, stroke=1, fill=0)

            cell_cx = cx_left + cell_w / 2.0
            label = grid[r][col]

            if label == "FREE_FROG":
                # Subtle shaded center box with frog icon
                c.saveState()
                c.setFillColorRGB(0.93, 0.93, 0.93)
                c.rect(cx_left + 0.5, cy_bottom + 0.5, cell_w - 1, cell_h - 1, stroke=0, fill=1)
                c.restoreState()
                draw_frog_icon(c, cell_cx, cy_bottom + cell_h * 0.58, min(cell_w, cell_h) * 0.46, icon_reader)
                c.setFillColorRGB(0, 0, 0)
                c.setFont("Helvetica-Bold", 7.2)
                c.drawCentredString(cell_cx, cy_bottom + 2.4 * mm, "FREE FROG")
            else:
                lines = label.split("\n")
                c.setFillColorRGB(0, 0, 0)
                c.setFont("Helvetica-Bold", 8.4)
                line_h = 10.5
                total_h = len(lines) * line_h
                start_y = cy_bottom + (cell_h + total_h) / 2.0 - 7.5
                for i, line in enumerate(lines):
                    c.drawCentredString(cell_cx, start_y - i * line_h, line)

    # Footer instructions
    c.setFillColorRGB(0.25, 0.25, 0.25)
    c.setFont("Helvetica", 7.2)
    c.drawCentredString(
        PAGE_W / 2.0,
        by + 3.4 * mm,
        "Pick ONE open square before the 30s chime. Nail it to mark it! First to 5 in a row wins.",
    )
    c.restoreState()


def render_bingo_pages(
    c: canvas.Canvas,
    icon_reader: ImageReader | None,
    num_boards: int = 6,
    seed: int = 42,
) -> None:
    """Append half-page 5x5 Frogster Bingo boards (2 per A4 sheet)."""
    rng = random.Random(seed)
    half_h = PAGE_H / 2.0

    for page_start in range(0, num_boards, 2):
        # Top half board
        grid_top = generate_bingo_grid(rng)
        draw_bingo_board(c, page_start + 1, half_h, half_h, grid_top, icon_reader)

        # Dashed cut line across exact middle of A4 page
        c.saveState()
        c.setStrokeColorRGB(0.6, 0.6, 0.6)
        c.setLineWidth(0.5)
        c.setDash(4, 3)
        c.line(8 * mm, half_h, PAGE_W - 8 * mm, half_h)
        c.restoreState()

        # Bottom half board
        if page_start + 1 < num_boards:
            grid_bottom = generate_bingo_grid(rng)
            draw_bingo_board(c, page_start + 2, 0.0, half_h, grid_bottom, icon_reader)

        c.showPage()


# ---------------------------------------------------------------------------
# Main PDF Assembly
# ---------------------------------------------------------------------------


def build_deck_pdf(
    songs: list[dict[str, Any]],
    output_path: Path,
    icon_path: Path,
    num_bingo_boards: int = 6,
    bingo_seed: int = 42,
) -> None:
    """Generate the complete duplex-aligned Frogster PDF deck + Bingo boards."""
    icon_reader = load_frog_icon(icon_path)

    # Combine 4 rules cards (first 4 slots) + all song cards
    deck_items: list[dict[str, Any]] = list(RULES_CARDS)
    for song in songs:
        deck_items.append({"kind": "song", **song})

    output_path.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(output_path), pagesize=A4)
    c.setTitle("Frogster — Printable Music Party Game Deck")
    c.setAuthor("Frogster Deck Generator")

    total_sheets = (len(deck_items) + CARDS_PER_PAGE - 1) // CARDS_PER_PAGE

    for sheet_idx in range(total_sheets):
        batch = deck_items[
            sheet_idx * CARDS_PER_PAGE : (sheet_idx + 1) * CARDS_PER_PAGE
        ]

        # ---- FRONT PAGE (QR / Cover side) ----
        draw_crop_marks(c, is_back=False)
        for slot_idx, item in enumerate(batch):
            row = slot_idx // COLS
            col = slot_idx % COLS
            x, y = card_origin(col, row)
            if item["kind"] == "rules":
                draw_rules_front(c, x, y, item, icon_reader)
            else:
                draw_song_front(c, x, y, item, icon_reader)
        c.showPage()

        # ---- BACK PAGE (Answer / Rules text side — MIRRORED COLUMNS) ----
        # Mirror Col 0 <-> Col 2 so Flip on Long Edge aligns front & back perfectly!
        draw_crop_marks(c, is_back=True)
        for slot_idx, item in enumerate(batch):
            row = slot_idx // COLS
            col = slot_idx % COLS
            mirrored_col = (COLS - 1) - col
            x, y = card_origin(mirrored_col, row)
            if item["kind"] == "rules":
                draw_rules_back(c, x, y, item)
            else:
                draw_song_back(c, x, y, item)
        c.showPage()

    # ---- FINAL PAGES: 6 Unique 5x5 Frogster Bingo Boards (2 per A4) ----
    if num_bingo_boards > 0:
        render_bingo_pages(
            c, icon_reader, num_boards=num_bingo_boards, seed=bingo_seed
        )

    c.save()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build the duplex-aligned printable A4 Frogster PDF deck."
    )
    parser.add_argument(
        "-i",
        "--input",
        type=Path,
        default=DEFAULT_INPUT,
        help=f"Input songs JSON file (default: {DEFAULT_INPUT}).",
    )
    parser.add_argument(
        "--sample",
        action="store_true",
        help="Use built-in sample_songs.json to test PDF output without Spotify.",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"Output PDF file path (default: {DEFAULT_OUTPUT}).",
    )
    parser.add_argument(
        "--icon",
        type=Path,
        default=DEFAULT_ICON,
        help=f"Path to custom frog icon PNG (default: {DEFAULT_ICON}).",
    )
    parser.add_argument(
        "--bingo-boards",
        type=int,
        default=6,
        help="Number of unique half-page 5x5 Bingo boards to append (default: 6).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for Bingo board layouts (default: 42).",
    )
    args = parser.parse_args()

    input_path = SAMPLE_INPUT if args.sample else args.input
    if not input_path.exists():
        print(
            f"Error: Input file not found: {input_path}\n"
            "Run `python deck_generator/fetch_tracks.py` first, or pass `--sample`.",
            file=sys.stderr,
        )
        sys.exit(1)

    try:
        songs = json.loads(input_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Error reading {input_path}: {exc}", file=sys.stderr)
        sys.exit(1)

    if not isinstance(songs, list) or not songs:
        print("Error: songs JSON must contain a non-empty list of tracks.", file=sys.stderr)
        sys.exit(1)

    build_deck_pdf(
        songs=songs,
        output_path=args.output,
        icon_path=args.icon,
        num_bingo_boards=args.bingo_boards,
        bingo_seed=args.seed,
    )

    total_cards = len(RULES_CARDS) + len(songs)
    card_sheets = (total_cards + CARDS_PER_PAGE - 1) // CARDS_PER_PAGE
    bingo_pages = (args.bingo_boards + 1) // 2
    print(f"Generated Frogster PDF: {args.output}")
    print(
        f"  • {len(RULES_CARDS)} rules cards + {len(songs)} song cards "
        f"= {total_cards} cards ({card_sheets * 2} duplex pages)"
    )
    print(f"  • {args.bingo_boards} unique 5x5 Bingo boards ({bingo_pages} A4 pages)")
    print("  • Print settings: A4, 100% / Actual Size, Double-Sided (Flip on Long Edge)")


if __name__ == "__main__":
    main()
