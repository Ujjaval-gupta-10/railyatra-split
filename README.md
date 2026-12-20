<p align="center">
  <img src="backend/app/static/icon-192.png" alt="RailYatra Split Logo" width="84" height="84" />
</p>

<h1 align="center">RailYatra Split</h1>

<p align="center">
  <strong>Indian Railways Break-Journey Route Finder, India-Only Vector Track Map &amp; Manual 10 AM Tatkal Companion</strong>
</p>

<p align="center">
  <a href="https://railyatra-split.onrender.com"><img src="https://img.shields.io/badge/Live_Demo-Render-0B2545?style=flat-square" alt="Live Demo" /></a>
  <a href="https://colab.research.google.com/github/Ujjaval-gupta-10/railyatra-split/blob/main/notebooks/railyatra_demo.ipynb"><img src="https://colab.research.google.com/assets/colab-badge.svg" alt="Open In Colab" /></a>
  <img src="https://img.shields.io/badge/Python-3.11-163A63?style=flat-square&logo=python&logoColor=white" alt="Python 3.11" />
  <img src="https://img.shields.io/badge/FastAPI-0.168-0F766E?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI" />
  <a href="https://github.com/Ujjaval-gupta-10/railyatra-split/actions/workflows/ci.yml"><img src="https://github.com/Ujjaval-gupta-10/railyatra-split/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <img src="https://img.shields.io/badge/Docker-Ready-1D4ED8?style=flat-square&logo=docker&logoColor=white" alt="Docker Ready" />
</p>

<p align="center">
  <a href="https://railyatra-split.onrender.com"><strong>Try Live App → railyatra-split.onrender.com</strong></a><br />
  <sub>Hosted on Render Free Tier — first load after 15 minutes of inactivity may take ~30–60 seconds to wake up.</sub>
</p>

---

## Why I Built This

When direct Indian Railways trains are heavily waitlisted, breaking the journey at an intermediate junction (`A → B → C`) often opens up confirmed seats on each leg. Checking every junction manually across timetables is tedious — and many naive split-route scripts pick absurd detours or risky 10-minute transfers.

**RailYatra Split** solves that using real open-source **DataMeet Indian Railways** schedules (`8,990` stations, `5,208` trains, `417,080` stops), ranking realistic 2-leg connections with safe buffers, corridor pruning, an India-only vector track map, a `Where Is My Train`–style schedule/GPS tracker, and a manual 10 AM Tatkal prep drawer.

---

## Screenshots

| Landing Page (Paper Timetable UI) | Break-Journey Split Tickets |
| --- | --- |
| ![RailYatra Split Landing Page](docs/home.png) | ![Perforated 2-Leg Split Ticket Cards](docs/splits.png) |

| India-Only Vector Map (`SOI` GeoJSON) | Track Train (`Live Track` Timeline + GPS) |
| --- | --- |
| ![India-Only Survey of India Map with Route Curve](docs/india-map.png) | ![Track Train Timeline and Route Scrubber](docs/track-train.png) |

---

## Key Features

- **Smart 2-Leg Break-Journey Routing (`A → B → C`):**
  - Ranks hubs using **geographic corridor ellipse pruning** (prevents absurd cross-country detours like `DBG → BSL → RXL` and suburban hop traps).
  - Handles circular overnight waits (`23:30 → 00:30 = 60m`), flags late-night transfers (`00:30–04:30`), and labels **`Safe Buffer`** (≥ 90m) vs **`Tight Buffer`** (< 90m).
  - Filter by `Min Buffer`, `Max Wait`, `Travel Class` (`SL`, `CC`, `3A`, `2A`, `1A`), `Hide late-night`, and `Skip Passenger`.
- **India-Only Vector Atlas (Zero External Tiles / Zero API Keys):**
  - Uses a simplified `18.6 KB` **Survey of India–aligned DataMeet GeoJSON** (`india.geojson`) rendered directly in Leaflet with `maxBounds` locked strictly to India (`6.76°N–37.08°N`, `68.20°E–97.42°E`) and clean English reference city labels.
  - Plots real intermediate track curves (Leg 1 solid teal, Leg 2 dashed amber) instead of straight lines.
- **Track Train (`Where Is My Train`–Style View):**
  - Vertical timeline of passed, current, and upcoming stations paired with a synced India-only route map and a `22×22` locomotive pin.
  - **Route Scrubber:** slide along any train's full run (`+0m` to destination) and watch the timeline + map update together.
  - **`I'm on this train (GPS)`:** snaps your browser `navigator.geolocation` coordinates locally to the nearest station along the route (**zero coordinates sent to any server**).
  - **Pluggable Live Delay Hook:** ready for an optional RapidAPI key (`RAPIDAPI_KEY`) with 120s TTL caching; falls back honestly to scheduled IST position otherwise.
- **IRCTC-Style Train Schedule Modal:**
  - Shows scheduled halts by default (with a `Show passing stations` toggle for curve points), halt durations (`mm:ss`), and Haversine-scaled cumulative distances.
- **Manual 10 AM Tatkal Prep Drawer:**
  - Live IST clock, AC (`10:00`) & Sleeper (`11:00`) countdowns, optional `09:50`/`10:50` chime alert, quick-copy passenger card stored **only in browser `localStorage`**, manual checklist, and one-click handoff to official IRCTC (`Book L1 ↗` / `Book L2 ↗`).
- **Shareable Route Links & Custom Branding:**
  - Every search syncs into URL query parameters (`?from=&to=&date=&min_buffer=&max_buffer=&class=&exclude_passenger=`).
  - Full custom locomotive + rail favicon suite (`favicon.svg`, multi-size `favicon.ico`, `favicon-48x48.png`, `apple-touch-icon.png`, `icon-192.png`, `icon-512.png`, `site.webmanifest`).

---

## Architecture

```mermaid
flowchart LR
  UI["Warm Paper Timetable UI\n(HTML + Tailwind + Leaflet)"] --> API["FastAPI Backend\n(app/main.py)"]
  API --> Router["2-Leg Corridor Router\n(services/router.py)"]
  API --> Track["Position & Live Hook\n(services/live_status.py)"]
  API --> Fare["Pluggable Fare Estimator\n(services/fare.py)"]
  Router --> DB[("SQLite / SQLAlchemy\n8,990 stations · 5,208 trains\n417,080 stops")]
  Track --> DB
  Track -. "Optional env var" .-> Rapid["RapidAPI Live Feed\n(120s TTL cache)"]
  UI --> Geo["Local india.geojson\n(18.6 KB SOI outline)"]
```

---

## Design Decisions

The notes below reflect what `backend/app/services/router.py` actually implements.

### Geographic Corridor Ellipse Pruning
- `find_routes` computes great-circle Haversine distances `total_km` (`origin → destination`), `d_orig` (`origin → hub`), and `d_dst` (`hub → destination`).
- Candidate hubs are dropped if coordinates are missing, if `d_orig < min_hub_km` or `d_dst < min_hub_km` (where `min_hub_km = max(50.0, total_km * 0.12)` for `total_km >= 200`, else `15.0`), or if `detour = (d_orig + d_dst) / total_km` exceeds `max_detour`.
- Detour thresholds in code:
  - `max_detour = 1.95` when `total_km < 250`
  - `max_detour = 1.75` otherwise
- Per the inline comment, pruning prevents routing short trips (such as `DBG -> RXL`) through distant mega-junctions (like Bhusaval or Lucknow) solely because they have a higher `train_count`.
- Remaining hubs are scored by `(st_hub.train_count + 1) / (detour ** 3)` and capped at the top `80` hubs (`scored_hubs[:80]`) before querying leg 2.
- Why the exact constants `1.95`, `1.75`, `50.0`, `0.12`, `15.0`, exponent `3`, and top-`80` cap were chosen: `TODO: author to confirm`.

### 90-Minute Safe-Buffer Threshold
- `score_break_journey` labels transfers with `wait_min >= 90` as `"Safe Buffer"` (`0.0` buffer penalty).
- Transfers with `wait_min < 90` are labeled `"Tight Buffer"` (with `+15.0` penalty for `60 <= wait_min < 90`, and `+45.0` penalty for `wait_min < 60`).
- Why `60` and `90` minutes specifically were chosen (e.g., heuristic vs. empirical delay data): `TODO: author to confirm`.

### Scoring Penalties in `score_break_journey`
Lower score ranks better: `score = round(total_min + risk_penalty, 1)`, where `total_min = leg1_dur + wait_min + leg2_dur`.

| Condition | Penalty Added | Effect |
| --- | --- | --- |
| `wait_min < 60` | `+45.0` | Labeled `"Tight Buffer"` |
| `60 <= wait_min < 90` | `+15.0` | Labeled `"Tight Buffer"` |
| `wait_min >= 90` | `+0.0` | Labeled `"Safe Buffer"` |
| `is_awkward_overnight(arr_tod)` (`00:30`–`04:30`, i.e., `30 <= m <= 270`) | `+60.0` | Sets `overnight_warning = True` |
| `detour_ratio > 1.15` | `+(detour_ratio - 1.15) * 240.0` | Penalizes geographic detours (inline comment: e.g., routing Bihar→Bihar via Maharashtra) |

Why those exact numeric weights (`45.0`, `15.0`, `60.0`, `1.15`, `240.0`) and the `00:30`–`04:30` window were chosen: `TODO: author to confirm`.

### Known Trade-offs & Limitations
- **Daily circular wait math (no running days):** `compute_transfer_wait` computes `(dep_tod - arr_tod) % 1440` (`0..1439` min) without checking day-of-week service patterns, so a returned leg pair is not guaranteed to operate on the same calendar date.
- **2-leg limit & per-hub cap:** Only 2-leg splits (`A → B → C`) are evaluated. `best_per_hub` keeps only the single lowest-scoring `(leg1, leg2)` pair per hub, and at most `max_splits = 12` hubs (`max_direct = 12`) are returned.
- **Candidate hub cutoff:** Only the top `80` corridor-scored hubs are queried for leg 2; valid connections via lower-ranked hubs or hubs missing `lat`/`lng` (when `total_km > 1.0`) are skipped.
- **Minimum leg duration filter:** Requires each leg to be at least `60` min when `min_direct_dur >= 240` or `total_km >= 350`, else `25` min. Why `60`, `240`, `350`, and `25` were chosen: `TODO: author to confirm`.
- **Leg duration & distance approximations:** `_leg_duration` falls back to `60` min when `dep_min`/`arr_min` are missing and circular `arr_tod - dep_tod == 0`. `_build_leg` estimates track distance as `haversine_km * 1.22` (`TODO: author to confirm` basis for `1.22`).
- **Class filter behavior:** When a class filter is active, `has_travel_class` excludes trains with an empty `classes` string.
- **Independent per-leg fare estimates:** `combined_fares` sums `leg1_out.approx_fares[cls] + leg2_out.approx_fares[cls]` for classes present on both legs (no telescopic through-fare calculation).

---

## Dataset, Benchmarks & Tests

| Metric | Value |
| --- | --- |
| Stations loaded | `8,990` |
| Trains loaded | `5,208` |
| Normalized stops | `417,080` |
| 10-corridor search latency (`scripts/benchmark.py`) | `p50 = 493.5 ms` · `p95 = 842.1 ms` · `max = 842.1 ms` |
| Automated tests (`python -m pytest -v`) | **10 passed** (routing, overnight wrap, corridor ellipse, booking dates, fares, train schedules, status interpolation) |

---

## Local Setup (Windows PowerShell)

```powershell
git clone https://github.com/Ujjaval-gupta-10/railyatra-split.git
cd railyatra-split\backend
python -m pip install -r requirements.txt

# Download & ingest open-source DataMeet Indian Railways JSONs
python scripts/download_data.py --out-dir ../data
python scripts/ingest.py --data-dir ../data

# Start dev server
python -m uvicorn app.main:app --reload --port 8000
```

Open **http://localhost:8000/**.

### Run Tests & Benchmark
```powershell
cd railyatra-split\backend
python -m pytest -v
python scripts/benchmark.py
```

---

## API Endpoints

| Endpoint | Purpose |
| --- | --- |
| `GET /health` | Health check + live station, train, and stop counts |
| `GET /stations/suggest?q=ND` | 2-letter code/name autocomplete ranked by junction degree |
| `GET /routes/search?from=NDLS&to=PNBE&date=2026-12-25` | Direct trains + ranked 2-leg splits, booking window, fare estimates & map paths |
| `GET /trains/suggest?q=1262` | Train number/name autocomplete |
| `GET /trains/{train_number}` | Full stop schedule, halt durations, scaled distances & coordinates |
| `GET /trains/{train_number}/status?at_min=420` | Live delay (when RapidAPI is configured) or honest scheduled position |
| `GET /india.geojson` | Compact Survey of India–aligned country outline for Leaflet |

### Optional Live Delay Provider (Environment Variables)
Leave unset to run 100% free on scheduled estimates + phone GPS mode, or configure in Render → **Environment**:

| Variable | Description |
| --- | --- |
| `RAPIDAPI_KEY` | Your RapidAPI subscription key (never commit to Git) |
| `RAPIDAPI_LIVE_URL` | Endpoint URL containing `{train_number}` placeholder |
| `RAPIDAPI_HOST` | Optional `X-RapidAPI-Host` header |

---

## Deploy on Render (Docker)

The repo includes a ready-to-deploy `Dockerfile` and `render.yaml`:
- Downloads and ingests DataMeet JSONs at **Docker build time**, then deletes raw downloads to keep the container slim (~80 MB RAM usage at runtime).
- Health check endpoint: `/health` (port `10000`).

---

## Notice & Honest Limitations

- **Booking Scope:** This tool does not automate booking, log in to IRCTC, or bypass CAPTCHA. It shows timings and a manual checklist only. The 10 AM Tatkal Prep drawer stores passenger details **strictly in your browser's `localStorage`** for manual copy-paste on official IRCTC.
- **Not Affiliated with Indian Railways / IRCTC:** RailYatra Split is an independent educational/portfolio project.
- **Timetable Snapshot:** Built on the open-source DataMeet community snapshot, which does **not** include live delays, live seat availability, or `MON–SUN` running days — always verify on official **IRCTC / NTES** before travel.
- **Illustrative Fares:** Shown INR values are distance-based estimates labeled `est.`, not official IRCTC fares.

---

## Author

Built by **Ujjaval Gupta** — B.Tech CSE (AI & ML), VIT Bhopal · [GitHub](https://github.com/Ujjaval-gupta-10)
