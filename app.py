import sqlite3
import uuid
from datetime import date, timedelta

import pandas as pd
import streamlit as st

import ai
from pdf_utils import extract_pdf_text

# ---------------------------------------------------------------------------
# Constants — the Four-Gate Revision Engine
# ---------------------------------------------------------------------------

GATES = ["new", "day2", "day7", "day30", "archived"]

GATE_META = {
    "new":      {"label": "To learn", "short": "New", "color": "#3E7BFA"},
    "day2":     {"label": "Day 2",    "short": "D2",  "color": "#E08A2E"},
    "day7":     {"label": "Day 7",    "short": "D7",  "color": "#8C5CE0"},
    "day30":    {"label": "Day 30",   "short": "D30", "color": "#2FAE85"},
    "archived": {"label": "Archived", "short": "Arc", "color": "#7A8296"},
}

NEXT_GATE = {"new": "day2", "day2": "day7", "day7": "day30", "day30": "archived"}
INTERVAL_DAYS = {"day2": 2, "day7": 7, "day30": 30}
WEIGHT_LABEL = {1: "Low", 2: "Medium", 3: "High"}

DB_PATH = "fourgate.db"

# ---------------------------------------------------------------------------
# Date helpers
# ---------------------------------------------------------------------------

def today_iso():
    return date.today().isoformat()

def add_days(iso_str, days):
    return (date.fromisoformat(iso_str) + timedelta(days=days)).isoformat()

def days_between(a, b):
    return (date.fromisoformat(b) - date.fromisoformat(a)).days

def fmt_date(iso_str):
    if not iso_str:
        return "—"
    d = date.fromisoformat(iso_str)
    return d.strftime("%b %-d") if hasattr(d, "strftime") else str(d)

def get_api_key():
    """API key priority: user-entered in this session, then Streamlit secrets."""
    if st.session_state.get("openai_api_key"):
        return st.session_state["openai_api_key"]
    try:
        return st.secrets.get("OPENAI_API_KEY", "")
    except Exception:
        return ""

# ---------------------------------------------------------------------------
# Database layer
# ---------------------------------------------------------------------------

@st.cache_resource
def get_connection():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn

def init_db():
    conn = get_connection()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS subjects (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            exam_date TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS topics (
            id TEXT PRIMARY KEY,
            subject_id TEXT NOT NULL,
            name TEXT NOT NULL,
            weightage INTEGER DEFAULT 2,
            status TEXT DEFAULT 'new',
            due_date TEXT,
            confidence INTEGER DEFAULT 3,
            last_score INTEGER,
            time_spent_min INTEGER DEFAULT 0,
            FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE CASCADE
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            topic_id TEXT NOT NULL,
            date TEXT,
            action TEXT,
            score INTEGER
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS streak (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            count INTEGER DEFAULT 0,
            last_date TEXT
        )
    """)
    conn.execute("INSERT OR IGNORE INTO streak (id, count, last_date) VALUES (1, 0, NULL)")
    conn.commit()

def get_subjects():
    conn = get_connection()
    rows = conn.execute("SELECT id, name, exam_date FROM subjects ORDER BY name").fetchall()
    return [{"id": r[0], "name": r[1], "exam_date": r[2]} for r in rows]

def get_topics():
    conn = get_connection()
    rows = conn.execute("""
        SELECT id, subject_id, name, weightage, status, due_date, confidence, last_score, time_spent_min
        FROM topics
    """).fetchall()
    cols = ["id", "subject_id", "name", "weightage", "status", "due_date", "confidence", "last_score", "time_spent_min"]
    return [dict(zip(cols, r)) for r in rows]

def get_streak():
    conn = get_connection()
    r = conn.execute("SELECT count, last_date FROM streak WHERE id = 1").fetchone()
    return {"count": r[0], "last_date": r[1]}

def bump_streak():
    conn = get_connection()
    s = get_streak()
    t = today_iso()
    if s["last_date"] == t:
        return
    yesterday = add_days(t, -1)
    count = s["count"] + 1 if s["last_date"] == yesterday else 1
    conn.execute("UPDATE streak SET count = ?, last_date = ? WHERE id = 1", (count, t))
    conn.commit()

def add_subject(name, exam_date):
    conn = get_connection()
    new_id = str(uuid.uuid4())[:8]
    conn.execute("INSERT INTO subjects (id, name, exam_date) VALUES (?, ?, ?)",
                 (new_id, name, exam_date or None))
    conn.commit()
    return new_id

def remove_subject(subject_id):
    conn = get_connection()
    conn.execute("DELETE FROM topics WHERE subject_id = ?", (subject_id,))
    conn.execute("DELETE FROM subjects WHERE id = ?", (subject_id,))
    conn.commit()

def add_topic(subject_id, name, weightage):
    conn = get_connection()
    conn.execute("""
        INSERT INTO topics (id, subject_id, name, weightage, status, due_date, confidence, last_score, time_spent_min)
        VALUES (?, ?, ?, ?, 'new', ?, 3, NULL, 0)
    """, (str(uuid.uuid4())[:8], subject_id, name, weightage, today_iso()))
    conn.commit()

def remove_topic(topic_id):
    conn = get_connection()
    conn.execute("DELETE FROM topics WHERE id = ?", (topic_id,))
    conn.execute("DELETE FROM history WHERE topic_id = ?", (topic_id,))
    conn.commit()

def log_history(topic_id, action, score=None):
    conn = get_connection()
    conn.execute("INSERT INTO history (topic_id, date, action, score) VALUES (?, ?, ?, ?)",
                 (topic_id, today_iso(), action, score))
    conn.commit()

def mark_learned(topic_id):
    conn = get_connection()
    due = add_days(today_iso(), INTERVAL_DAYS["day2"])
    conn.execute("UPDATE topics SET status = 'day2', due_date = ? WHERE id = ?", (due, topic_id))
    conn.commit()
    log_history(topic_id, "learned")
    bump_streak()

def submit_quiz(topic_id, current_status, score):
    conn = get_connection()
    passed = score >= 70
    if not passed:
        next_status = "day2"
        next_due = add_days(today_iso(), INTERVAL_DAYS["day2"])
    elif current_status == "day30":
        next_status = "archived"
        next_due = None
    else:
        next_status = NEXT_GATE[current_status]
        next_due = add_days(today_iso(), INTERVAL_DAYS[next_status])

    conf_delta = 1 if passed else -1
    conn.execute("""
        UPDATE topics
        SET status = ?, due_date = ?, last_score = ?,
            confidence = MAX(1, MIN(5, confidence + ?))
        WHERE id = ?
    """, (next_status, next_due, score, conf_delta, topic_id))
    conn.commit()
    log_history(topic_id, "passed" if passed else "reset", score)
    bump_streak()

def load_sample():
    conn = get_connection()
    conn.execute("DELETE FROM topics")
    conn.execute("DELETE FROM subjects")
    conn.execute("DELETE FROM history")
    conn.commit()
    t = today_iso()
    s1, s2 = str(uuid.uuid4())[:8], str(uuid.uuid4())[:8]
    conn.execute("INSERT INTO subjects (id, name, exam_date) VALUES (?, 'Data Structures', ?)", (s1, add_days(t, 45)))
    conn.execute("INSERT INTO subjects (id, name, exam_date) VALUES (?, 'Operating Systems', ?)", (s2, add_days(t, 30)))
    sample_topics = [
        (s1, "Binary search trees", 3, "day2", t, 3, 82, 40),
        (s1, "Heaps and priority queues", 2, "new", t, 3, None, 0),
        (s1, "Graph traversal (BFS/DFS)", 3, "day7", add_days(t, -1), 3, 65, 55),
        (s2, "Process scheduling", 3, "day30", add_days(t, 3), 4, 91, 30),
        (s2, "Deadlock handling", 2, "new", t, 3, None, 0),
        (s2, "Virtual memory", 2, "archived", None, 5, 88, 60),
    ]
    for subj, name, w, status, due, conf, score, mins in sample_topics:
        conn.execute("""
            INSERT INTO topics (id, subject_id, name, weightage, status, due_date, confidence, last_score, time_spent_min)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (str(uuid.uuid4())[:8], subj, name, w, status, due, conf, score, mins))
    conn.commit()

def reset_all():
    conn = get_connection()
    conn.execute("DELETE FROM topics")
    conn.execute("DELETE FROM subjects")
    conn.execute("DELETE FROM history")
    conn.execute("UPDATE streak SET count = 0, last_date = NULL WHERE id = 1")
    conn.commit()

# ---------------------------------------------------------------------------
# Styling
# ---------------------------------------------------------------------------

def inject_css():
    st.markdown("""
    <style>
    .fg-pill {
        display: inline-block; font-family: monospace; font-size: 11px;
        font-weight: 600; padding: 3px 9px; border-radius: 6px; color: white;
    }
    .fg-gate-card {
        border-radius: 12px; padding: 14px 8px; text-align: center;
        border: 1.5px solid; margin-bottom: 4px;
    }
    .fg-gate-count { font-family: monospace; font-size: 22px; font-weight: 700; }
    .fg-gate-label { font-size: 11px; opacity: 0.85; margin-top: 2px; }
    .fg-cal-cell {
        border-radius: 8px; padding: 6px; min-height: 60px; font-size: 11px;
        background: rgba(255,255,255,0.03);
    }
    .fg-cal-cell.today { outline: 1.5px solid #3E7BFA; }
    .fg-dot { display: inline-block; width: 7px; height: 7px; border-radius: 50%; margin-right: 2px; }
    .fg-hint { font-size: 12px; opacity: 0.65; text-align: center; padding: 8px 0; }
    .fg-overdue { color: #E24B4A; font-weight: 600; }
    </style>
    """, unsafe_allow_html=True)

def gate_pill_html(status):
    m = GATE_META[status]
    return f'<span class="fg-pill" style="background:{m["color"]}">{m["short"]}</span>'

# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

def page_dashboard(topics, subjects_by_id):
    gate_counts = {g: 0 for g in GATES}
    for t in topics:
        gate_counts[t["status"]] = gate_counts.get(t["status"], 0) + 1

    total = len(topics)
    completion = round(100 * gate_counts["archived"] / total) if total else 0
    scored = [t["last_score"] for t in topics if t["last_score"] is not None]
    avg_score = round(sum(scored) / len(scored)) if scored else None
    streak = get_streak()

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Syllabus complete", f"{completion}%")
    c2.metric("Study streak", f"{streak['count']} day" + ("s" if streak["count"] != 1 else ""))
    c3.metric("Avg quiz score", f"{avg_score}%" if avg_score is not None else "—")
    c4.metric("Topics tracked", str(total))

    st.markdown("#### Gate pipeline")
    st.caption("Click a gate to filter the table below.")

    cols = st.columns(5)
    if "gate_filter" not in st.session_state:
        st.session_state.gate_filter = None

    for i, g in enumerate(GATES):
        m = GATE_META[g]
        with cols[i]:
            st.markdown(
                f'<div class="fg-gate-card" style="border-color:{m["color"]}">'
                f'<div class="fg-gate-count" style="color:{m["color"]}">{gate_counts[g]}</div>'
                f'<div class="fg-gate-label">{m["label"]}</div></div>',
                unsafe_allow_html=True,
            )
            btn_label = "Clear filter" if st.session_state.gate_filter == g else "View"
            if st.button(btn_label, key=f"gate_btn_{g}", use_container_width=True):
                st.session_state.gate_filter = None if st.session_state.gate_filter == g else g
                st.rerun()

    if st.session_state.gate_filter:
        g = st.session_state.gate_filter
        filtered = [t for t in topics if t["status"] == g]
        st.markdown(f"##### {GATE_META[g]['label']} — {len(filtered)} topic(s)")
        render_topic_table(filtered, subjects_by_id)

    st.markdown("#### Needs attention")
    st.caption("Overdue reviews and topics scoring under 70%.")
    today = today_iso()
    attention = []
    for t in topics:
        if t["status"] == "archived":
            continue
        overdue = t["due_date"] and t["due_date"] < today
        weak = t["last_score"] is not None and t["last_score"] < 70
        if overdue or weak:
            row = dict(t)
            row["overdue_days"] = days_between(t["due_date"], today) if overdue else 0
            attention.append(row)
    attention.sort(key=lambda x: -x["overdue_days"])

    if not attention:
        st.info("Nothing flagged. Keep it up.")
    else:
        render_topic_table(attention, subjects_by_id, show_overdue=True)

def render_topic_table(rows, subjects_by_id, show_overdue=False):
    data = []
    for t in rows:
        due_str = fmt_date(t["due_date"])
        if show_overdue and t.get("overdue_days", 0) > 0:
            due_str += f" (+{t['overdue_days']}d)"
        data.append({
            "Topic": t["name"],
            "Subject": subjects_by_id.get(t["subject_id"], {}).get("name", "—"),
            "Gate": GATE_META[t["status"]]["label"],
            "Due": due_str,
            "Last score": f"{t['last_score']}%" if t["last_score"] is not None else "—",
        })
    st.dataframe(pd.DataFrame(data), use_container_width=True, hide_index=True)

def page_planner(topics, subjects_by_id):
    today = today_iso()
    items = [t for t in topics if t["status"] != "archived" and t["due_date"] and t["due_date"] <= today]

    def sort_key(t):
        overdue_days = max(0, days_between(t["due_date"], today))
        subj = subjects_by_id.get(t["subject_id"], {})
        exam = subj.get("exam_date")
        exam_gap = days_between(today, exam) if exam else 9999
        return (-overdue_days, exam_gap, -t["weightage"])

    items.sort(key=sort_key)

    st.markdown(f"#### Today's queue — {len(items)} item(s)")

    if not items:
        st.info("Nothing due today. Check the calendar for what's coming up.")
        return

    api_key = get_api_key()
    if "active_quiz" not in st.session_state:
        st.session_state.active_quiz = {}

    for t in items:
        subj = subjects_by_id.get(t["subject_id"], {})
        overdue_days = max(0, days_between(t["due_date"], today))
        with st.container(border=True):
            top = st.columns([0.08, 0.52, 0.4])
            top[0].markdown(gate_pill_html(t["status"]), unsafe_allow_html=True)
            meta = f"{subj.get('name', 'No subject')} · weight {WEIGHT_LABEL[t['weightage']]}"
            if overdue_days > 0:
                meta += f' · <span class="fg-overdue">{overdue_days}d overdue</span>'
            top[1].markdown(f"**{t['name']}**  \n<span style='font-size:12px;opacity:0.7'>{meta}</span>", unsafe_allow_html=True)

            quiz_state = st.session_state.active_quiz.get(t["id"])

            with top[2]:
                if t["status"] == "new":
                    if st.button("Mark learned", key=f"learn_{t['id']}", type="primary", use_container_width=True):
                        mark_learned(t["id"])
                        st.rerun()
                elif not quiz_state:
                    sc1, sc2, sc3 = st.columns([0.4, 0.3, 0.3])
                    score = sc1.number_input("Quiz score %", min_value=0, max_value=100, value=70,
                                              key=f"score_{t['id']}", label_visibility="collapsed")
                    if sc2.button("Submit", key=f"submit_{t['id']}", type="primary", use_container_width=True):
                        submit_quiz(t["id"], t["status"], int(score))
                        st.rerun()
                    if sc3.button("AI quiz", key=f"aiquiz_{t['id']}", use_container_width=True, disabled=not api_key,
                                  help=None if api_key else "Add an OpenAI API key in the sidebar first"):
                        with st.spinner("Writing questions…"):
                            try:
                                questions = ai.generate_quiz(api_key, t["name"], subj.get("name", ""))
                                st.session_state.active_quiz[t["id"]] = {"questions": questions, "answers": {}}
                                st.rerun()
                            except Exception as e:
                                st.error(f"Couldn't generate a quiz: {e}")

            if quiz_state:
                st.markdown("---")
                for qi, q in enumerate(quiz_state["questions"]):
                    st.markdown(f"**{qi + 1}. {q['question']}**")
                    choice = st.radio(
                        f"q{qi}", options=list(range(len(q["options"]))),
                        format_func=lambda oi, opts=q["options"]: opts[oi],
                        key=f"quiz_{t['id']}_{qi}", label_visibility="collapsed",
                        index=None,
                    )
                    quiz_state["answers"][qi] = choice

                qc1, qc2 = st.columns(2)
                answered = sum(1 for v in quiz_state["answers"].values() if v is not None)
                if qc1.button(f"Grade quiz ({answered}/{len(quiz_state['questions'])} answered)",
                               key=f"grade_{t['id']}", type="primary", use_container_width=True,
                               disabled=answered < len(quiz_state["questions"])):
                    correct = sum(
                        1 for qi, q in enumerate(quiz_state["questions"])
                        if quiz_state["answers"].get(qi) == q["correct_index"]
                    )
                    score = round(100 * correct / len(quiz_state["questions"]))
                    submit_quiz(t["id"], t["status"], score)
                    del st.session_state.active_quiz[t["id"]]
                    st.success(f"Scored {score}% ({correct}/{len(quiz_state['questions'])} correct).")
                    st.rerun()
                if qc2.button("Cancel quiz", key=f"cancelquiz_{t['id']}", use_container_width=True):
                    del st.session_state.active_quiz[t["id"]]
                    st.rerun()

    st.markdown(
        '<div class="fg-hint">Scoring under 70% resets a topic straight back to the Day 2 gate — '
        'that\'s the Four-Gate rule, not a bug.</div>',
        unsafe_allow_html=True,
    )

def page_calendar(topics):
    if "cal_month" not in st.session_state:
        today = date.today()
        st.session_state.cal_month = (today.year, today.month)

    year, month = st.session_state.cal_month

    nav = st.columns([1, 3, 1])
    if nav[0].button("‹ Prev"):
        month -= 1
        if month == 0:
            month, year = 12, year - 1
        st.session_state.cal_month = (year, month)
        st.rerun()
    nav[1].markdown(f"<h4 style='text-align:center'>{date(year, month, 1).strftime('%B %Y')}</h4>", unsafe_allow_html=True)
    if nav[2].button("Next ›"):
        month += 1
        if month == 13:
            month, year = 1, year + 1
        st.session_state.cal_month = (year, month)
        st.rerun()

    by_date = {}
    for t in topics:
        if t["due_date"]:
            by_date.setdefault(t["due_date"], []).append(t)

    first_weekday, days_in_month = _month_grid_info(year, month)
    today_str = today_iso()

    dow_cols = st.columns(7)
    for i, d in enumerate(["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]):
        dow_cols[i].markdown(f"<div style='text-align:center;font-size:11px;opacity:0.6'>{d}</div>", unsafe_allow_html=True)

    cells = [None] * first_weekday + list(range(1, days_in_month + 1))
    while len(cells) % 7 != 0:
        cells.append(None)

    for week_start in range(0, len(cells), 7):
        week_cols = st.columns(7)
        for i, day_num in enumerate(cells[week_start:week_start + 7]):
            with week_cols[i]:
                if day_num is None:
                    st.markdown("<div class='fg-cal-cell' style='background:transparent'></div>", unsafe_allow_html=True)
                    continue
                iso = date(year, month, day_num).isoformat()
                day_topics = by_date.get(iso, [])
                gates_here = sorted(set(t["status"] for t in day_topics))
                dots = "".join(f'<span class="fg-dot" style="background:{GATE_META[g]["color"]}"></span>' for g in gates_here[:5])
                today_class = " today" if iso == today_str else ""
                st.markdown(
                    f'<div class="fg-cal-cell{today_class}"><div>{day_num}</div><div style="margin-top:8px">{dots}</div></div>',
                    unsafe_allow_html=True,
                )

    st.markdown("<br>", unsafe_allow_html=True)
    legend_cols = st.columns(4)
    for i, g in enumerate(["new", "day2", "day7", "day30"]):
        m = GATE_META[g]
        legend_cols[i].markdown(
            f'<span class="fg-dot" style="background:{m["color"]}"></span> {m["label"]}',
            unsafe_allow_html=True,
        )

def _month_grid_info(year, month):
    first = date(year, month, 1)
    if month == 12:
        next_month = date(year + 1, 1, 1)
    else:
        next_month = date(year, month + 1, 1)
    days_in_month = (next_month - first).days
    first_weekday = (first.weekday() + 1) % 7  # convert Mon=0 to Sun=0
    return first_weekday, days_in_month

def page_subjects(subjects, topics, subjects_by_id):
    st.markdown("#### Add a subject")
    with st.form("add_subject_form", clear_on_submit=True):
        c1, c2, c3 = st.columns([2, 1, 1])
        name = c1.text_input("Subject name", label_visibility="collapsed", placeholder="Subject name")
        exam = c2.date_input("Exam date", value=None, label_visibility="collapsed")
        submitted = c3.form_submit_button("Add subject", type="primary", use_container_width=True)
        if submitted and name.strip():
            add_subject(name.strip(), exam.isoformat() if exam else None)
            st.rerun()

    for s in subjects:
        subj_topics = [t for t in topics if t["subject_id"] == s["id"]]
        with st.container(border=True):
            head = st.columns([3, 1])
            exam_str = f"Exam {fmt_date(s['exam_date'])}" if s["exam_date"] else "No exam date set"
            head[0].markdown(f"**{s['name']}**  \n<span style='font-size:12px;opacity:0.7'>{exam_str} · {len(subj_topics)} topics</span>", unsafe_allow_html=True)
            if head[1].button("Remove subject", key=f"rm_subj_{s['id']}", use_container_width=True):
                remove_subject(s["id"])
                st.rerun()

            with st.form(f"add_topic_form_{s['id']}", clear_on_submit=True):
                tc1, tc2, tc3 = st.columns([2, 1, 1])
                tname = tc1.text_input("Topic name", label_visibility="collapsed", placeholder="Topic name")
                weight = tc2.selectbox("Weight", options=[1, 2, 3], format_func=lambda w: WEIGHT_LABEL[w],
                                        label_visibility="collapsed", index=1)
                tsub = tc3.form_submit_button("Add topic", use_container_width=True)
                if tsub and tname.strip():
                    add_topic(s["id"], tname.strip(), weight)
                    st.rerun()

            if subj_topics:
                for t in subj_topics:
                    row = st.columns([2, 1, 1, 1])
                    row[0].write(t["name"])
                    row[1].markdown(gate_pill_html(t["status"]), unsafe_allow_html=True)
                    row[2].write(fmt_date(t["due_date"]))
                    if row[3].button("Remove", key=f"rm_topic_{t['id']}"):
                        remove_topic(t["id"])
                        st.rerun()

    st.markdown("#### Data")
    st.caption("Stored in this app's local database.")
    d1, d2 = st.columns(2)
    if d1.button("Load sample data", use_container_width=True):
        load_sample()
        st.rerun()
    if "confirm_reset" not in st.session_state:
        st.session_state.confirm_reset = False
    if not st.session_state.confirm_reset:
        if d2.button("Reset all data", use_container_width=True):
            st.session_state.confirm_reset = True
            st.rerun()
    else:
        st.warning("This deletes every subject and topic. This can't be undone.")
        cc1, cc2 = st.columns(2)
        if cc1.button("Confirm delete", type="primary", use_container_width=True):
            reset_all()
            st.session_state.confirm_reset = False
            st.rerun()
        if cc2.button("Cancel", use_container_width=True):
            st.session_state.confirm_reset = False
            st.rerun()

def page_syllabus_ai():
    st.markdown("#### Upload a syllabus")
    st.caption("Upload a syllabus PDF and the AI will break it into units and topics you can add to your plan.")

    api_key = get_api_key()
    if not api_key:
        st.warning("Add an OpenAI API key in the sidebar under **AI settings** to use this.")

    uploaded = st.file_uploader("Syllabus PDF", type=["pdf"], label_visibility="collapsed")

    if uploaded is not None:
        cache_key = f"{uploaded.name}_{uploaded.size}"
        if st.session_state.get("syllabus_cache_key") != cache_key:
            try:
                text = extract_pdf_text(uploaded)
            except Exception as e:
                st.error(f"Couldn't read that PDF: {e}")
                text = ""
            st.session_state["syllabus_cache_key"] = cache_key
            st.session_state["syllabus_text"] = text
            st.session_state.pop("extracted_syllabus", None)

        text = st.session_state.get("syllabus_text", "")
        if text:
            with st.expander(f"Extracted text preview ({len(text)} characters)"):
                st.text_area("Preview", value=text[:3000], height=200, disabled=True, label_visibility="collapsed")

            if st.button("Extract topics with AI", type="primary", disabled=not api_key):
                with st.spinner("Reading the syllabus and structuring topics…"):
                    try:
                        structure = ai.extract_syllabus_structure(api_key, text)
                        st.session_state["extracted_syllabus"] = structure
                    except Exception as e:
                        st.error(f"Extraction failed: {e}")
        else:
            st.error("No readable text found in that PDF. It may be a scanned image without OCR.")

    structure = st.session_state.get("extracted_syllabus")
    if structure:
        st.markdown("#### Review before adding")
        st.caption("Uncheck anything you don't want, adjust weight, then add it to your plan.")

        subj_name = st.text_input("Subject name", value=structure["subject_name"])
        exam_date = st.date_input("Exam date (optional)", value=None)

        if "syllabus_selection" not in st.session_state:
            sel = {}
            for ui, u in enumerate(structure["units"]):
                for ti, t in enumerate(u["topics"]):
                    sel[(ui, ti)] = True
            st.session_state["syllabus_selection"] = sel

        total_selected = 0
        for ui, u in enumerate(structure["units"]):
            with st.container(border=True):
                st.markdown(f"**{u['unit_name']}**")
                for ti, t in enumerate(u["topics"]):
                    key = (ui, ti)
                    cols = st.columns([0.08, 0.62, 0.3])
                    checked = cols[0].checkbox("", value=st.session_state["syllabus_selection"].get(key, True),
                                                key=f"chk_{ui}_{ti}", label_visibility="collapsed")
                    st.session_state["syllabus_selection"][key] = checked
                    cols[1].write(t["name"])
                    new_w = cols[2].selectbox("Weight", options=[1, 2, 3], format_func=lambda w: WEIGHT_LABEL[w],
                                               index=t["weightage"] - 1, key=f"w_{ui}_{ti}", label_visibility="collapsed")
                    t["weightage"] = new_w
                    if checked:
                        total_selected += 1

        st.markdown(f"**{total_selected} topic(s) selected**")

        c1, c2 = st.columns(2)
        if c1.button("Add selected topics to my subjects", type="primary", use_container_width=True, disabled=total_selected == 0):
            if not subj_name.strip():
                st.error("Give the subject a name first.")
            else:
                target_id = add_subject(subj_name.strip(), exam_date.isoformat() if exam_date else None)
                added = 0
                for ui, u in enumerate(structure["units"]):
                    for ti, t in enumerate(u["topics"]):
                        if st.session_state["syllabus_selection"].get((ui, ti), True):
                            add_topic(target_id, t["name"], t["weightage"])
                            added += 1
                st.session_state.pop("extracted_syllabus", None)
                st.session_state.pop("syllabus_selection", None)
                st.session_state.pop("syllabus_text", None)
                st.session_state.pop("syllabus_cache_key", None)
                st.success(f"Added {added} topics under {subj_name.strip()}.")
                st.rerun()

        if c2.button("Discard", use_container_width=True):
            st.session_state.pop("extracted_syllabus", None)
            st.session_state.pop("syllabus_selection", None)
            st.rerun()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    st.set_page_config(page_title="FourGate AI", layout="wide", initial_sidebar_state="expanded")
    inject_css()
    init_db()

    with st.sidebar:
        st.markdown("### FourGate AI")
        st.caption("Learn → Day 2 → Day 7 → Day 30 → Archive")
        page = st.radio("Navigate", ["Dashboard", "Planner", "Calendar", "Syllabus AI", "Subjects"], label_visibility="collapsed")
        st.divider()
        streak = get_streak()
        st.metric("Current streak", f"{streak['count']} day" + ("s" if streak["count"] != 1 else ""))
        st.divider()
        with st.expander("AI settings"):
            st.caption("Needed for syllabus extraction and AI-generated quizzes.")
            key_input = st.text_input("OpenAI API key", type="password",
                                       value=st.session_state.get("openai_api_key", ""))
            st.session_state["openai_api_key"] = key_input
            if get_api_key():
                st.caption("Key set for this session.")
            else:
                st.caption("No key set — those features are disabled until you add one.")

    subjects = get_subjects()
    topics = get_topics()
    subjects_by_id = {s["id"]: s for s in subjects}

    empty_state = not subjects and not topics
    if empty_state and page not in ("Subjects", "Syllabus AI"):
        st.info("Your semester is empty. Add a subject in **Subjects**, upload a syllabus in **Syllabus AI**, "
                "or load sample data to try the Four-Gate engine.")
        if st.button("Load sample data"):
            load_sample()
            st.rerun()
        return

    if page == "Dashboard":
        page_dashboard(topics, subjects_by_id)
    elif page == "Planner":
        page_planner(topics, subjects_by_id)
    elif page == "Calendar":
        page_calendar(topics)
    elif page == "Syllabus AI":
        page_syllabus_ai()
    elif page == "Subjects":
        page_subjects(subjects, topics, subjects_by_id)

if __name__ == "__main__":
    main()
