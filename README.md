# FourGate AI — Streamlit app

Phase 1 of the FourGate AI PRD: the Four-Gate Revision Engine (Learn → Day 2 → Day 7 →
Day 30 → Archive, reset-to-Day-2 on any score under 70%), a daily planner, a color-coded
revision calendar, and a subject/topic manager — all backed by a local SQLite database.

## Run locally

```bash
pip install -r requirements.txt
streamlit run app.py
```

Open the URL Streamlit prints (usually http://localhost:8501). Click **Load sample data**
on first run to see the engine working, or add your own subjects under **Subjects**.

## Deploy on Streamlit Community Cloud (free)

1. Push this folder to a GitHub repo (must include `app.py`, `requirements.txt`, and
   `.streamlit/config.toml`).
2. Go to https://share.streamlit.io and sign in with GitHub.
3. Click **New app**, pick the repo/branch, set **Main file path** to `app.py`.
4. Click **Deploy**.

Your app will be live at `https://<your-app-name>.streamlit.app`.

### A note on data persistence
This app stores data in a local SQLite file (`fourgate.db`) next to `app.py`. On
Streamlit Community Cloud, the filesystem is **ephemeral** — data survives while the
app is awake but is wiped on redeploys or after the app sleeps from inactivity and
restarts. That's fine for a demo or personal single-session use. For real multi-user
persistence, swap the SQLite calls in `app.py` for a hosted database (e.g. Supabase,
Postgres, or Turso) — the engine logic (`mark_learned`, `submit_quiz`, etc.) is already
isolated in its own functions so only the DB layer needs to change.

## What's implemented (Phase 1 of the PRD)
- Four-Gate Revision Engine as a standalone, tested service layer
- Daily Planner ranked by overdue-first → exam proximity → topic weight
- Revision Calendar, color-coded by gate
- Dashboard: completion %, streak, average quiz score, gate pipeline, "needs attention" list
- Subject/topic setup and management

## Not yet implemented (Phase 2+ of the PRD)
AI syllabus parsing, AI topic generation, quiz generation, AI notes/flashcards, AI tutor,
weakness detector, adaptive planner, coding workspace, gamification — these need an LLM
API key and a proper backend, and are natural next steps once this foundation is deployed.

## File structure
```
app.py                    # entire app: DB layer, engine, UI
requirements.txt
.streamlit/config.toml    # dark theme
fourgate.db               # created automatically on first run
```
