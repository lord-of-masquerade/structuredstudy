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

## What's implemented

**Phase 1 — Foundation**
- Four-Gate Revision Engine as a standalone, tested service layer
- Daily Planner ranked by overdue-first → exam proximity → topic weight
- Revision Calendar, color-coded by gate
- Dashboard: completion %, streak, average quiz score, gate pipeline, "needs attention" list
- Subject/topic setup and management

**Phase 2 — AI layer (new)**
- **Syllabus AI page**: upload a syllabus PDF, extract its text, and have an LLM structure
  it into units and topics with an inferred importance weight. Nothing is written to your
  plan until you review it — every topic is shown with a checkbox and an editable weight
  so you can drop or adjust anything before it's added.
- **AI-generated quizzes**: in the Planner, any topic that's due for a gate review can
  either be scored manually or handed to "AI quiz" to generate 5 multiple-choice questions
  on the spot. Answering and grading it calls the same `submit_quiz()` function as manual
  scoring, so it drives the Four-Gate engine identically — pass advances the gate, fail
  resets to Day 2.
- All AI output is parsed as JSON and validated field-by-field before it touches the
  database or the engine — malformed or partial model output is dropped rather than
  trusted (see `ai.py`).

### Setting up the AI features
You need an OpenAI API key. Two ways to provide it:
1. **Per-session (quick)**: paste it into the sidebar under **AI settings**. It's kept only
   in that browser session's memory, never written to disk.
2. **Permanent (for your own deployment)**: in Streamlit Cloud, go to your app's
   **Settings → Secrets** and add:
   ```toml
   OPENAI_API_KEY = "sk-..."
   ```
   The app reads this automatically if no per-session key is set.

Without a key, everything else in the app (engine, planner, calendar, manual quiz scoring,
subject management) still works fully — only the two AI features are disabled.

## Not yet implemented (later PRD phases)
AI notes/flashcards/mind maps, AI tutor chat, weakness detector, adaptive re-planning,
coding workspace, gamification, voice assistant, collaborative study groups.

## File structure
```
app.py                    # DB layer, Four-Gate engine, and all Streamlit pages
ai.py                     # syllabus extraction + quiz generation, with strict JSON validation
pdf_utils.py              # PDF text extraction for syllabus uploads
requirements.txt
.streamlit/config.toml    # dark theme
fourgate.db               # created automatically on first run
```
