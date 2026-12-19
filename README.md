# RailYatra Split

Indian Railways **Break-Journey Route Finder** + legal **Manual 10 AM Tatkal Readiness Companion** built on the open-source **DataMeet Indian Railways** community timetable dataset.

## Setup
```powershell
cd backend
pip install -r requirements.txt
python scripts/ingest.py --data-dir ../data
uvicorn app.main:app --reload --port 8000
```

Open **http://localhost:8000/**.

## Tests
```powershell
cd backend
python -m pytest -v
```

## Legal & Limitations
- **No Bots / No CAPTCHA Bypass:** Compliant with Section 143 of the Railways Act, 1989. The 10 AM Tatkal Prep drawer stores passenger details **only in browser `localStorage`** for manual copy-paste on official IRCTC.
- **Historical Timetable:** DataMeet is a community snapshot; always verify live timings and seat availability on **IRCTC / NTES**.
