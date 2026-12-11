# 🐸 Frogster

**Frogster** is a DIY music party game (a Hitster Classic + Hitster Bingo hybrid) powered by Python (`deck_generator/`) and a zero-backend, spoiler-free mobile QR scanner hosted on **GitHub Pages** (`docs/index.html`).

## Project Structure

```text
Frogster/
├── deck_generator/
│   ├── fetch_tracks.py       # Fetches Spotify playlist (2026 /items API) + MusicBrainz year cleanup
│   ├── build_pdf.py          # Generates duplex-aligned B&W A4 PDF (rules, song cards, 5x5 Bingo boards)
│   └── sample_songs.json     # Sample deck for quick PDF testing
├── docs/
│   └── index.html            # GitHub Pages spoiler-free QR scanner (Spotify PKCE, zero backend)
├── assets/
│   └── frog_icon.png         # Your custom frog icon (automatically converted to crisp B&W)
├── requirements.txt
└── .env.example
```

---

## 1. Setup & Generate Your Deck (`deck_generator/`)

1. Install Python dependencies:
   ```bash
   pip install -r requirements.txt
   ```
2. Copy `.env.example` to `.env` and add your `SPOTIFY_CLIENT_ID` and `SPOTIFY_CLIENT_SECRET` from the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard).
   - Add `http://127.0.0.1:8000/callback` as a Redirect URI for fetching your playlist.
3. Fetch your playlist and fix remastered release years via MusicBrainz:
   ```bash
   python deck_generator/fetch_tracks.py "https://open.spotify.com/playlist/YOUR_PLAYLIST_ID"
   ```
4. Review or tweak any years in `deck_generator/songs.json`.
5. Generate your printable B&W A4 PDF:
   ```bash
   python deck_generator/build_pdf.py
   ```

### Printing & Fast Cutting Tips
- **Print Settings:** **A4**, **100% / Actual Size** (never "Fit to Page"), **Double-Sided (Flip on Long Edge)**, **Black & White / Grayscale**.
- **Paper Weight:** Use **160–220 gsm cardstock** (or slip cards into square sleeves) so players can't see the bold YEAR through the paper!
- **Fast Cutting (9 straight cuts per page):** Cards are laid out edge-to-edge in a 3 × 4 grid with faint dashed straight cut lines on the Front (QR) side:
  - Make **4 vertical** + **5 horizontal** straight cuts per A4 page = **12 square cards**.
  - A cheap sliding paper trimmer or guillotine cutter lets you cut 3–5 sheets stacked at once (~60 cards in 2 minutes).
- **Bingo Boards:** Print the final 3 pages single-sided and cut each A4 sheet in half along the dashed center line.

---

## 2. Host the Spoiler-Free Scanner on GitHub Pages (`docs/index.html`)

No server, no Vercel, and no ngrok needed — `docs/index.html` uses **Spotify OAuth2 PKCE** directly in your phone's browser over GitHub Pages' free HTTPS!

1. *(Optional, recommended)* Open `docs/index.html` and paste your public `SPOTIFY_CLIENT_ID` into:
   ```js
   const DEFAULT_PKCE_CLIENT_ID = "your_client_id_here";
   ```
   *(Totally safe in a public repo — PKCE never uses your Client Secret.)*
2. Push your repo to GitHub.
3. In your GitHub repo, go to **Settings → Pages → Build and deployment**:
   - **Source:** `Deploy from a branch`
   - **Branch:** `main` → folder **`/docs`** → click **Save**.
4. Copy your live GitHub Pages URL (e.g., `https://<username>.github.io/Frogster/`) and add that **exact URL** (including the trailing `/`) to **Spotify Developer Dashboard → Redirect URIs**.
5. Open the URL on your phone:
   - Tap **Connect Spotify** (only needed once — refreshes automatically).
   - Open Spotify on your speaker/phone and tap Play/Pause once to wake up the device.
   - Scan a Frogster card! Audio jumps to `0:30` automatically with zero spoilers, screen stays awake, and you can toggle **Bingo 30s** for the built-in countdown chime.
