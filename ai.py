"""
AI layer for FourGate AI — Phase 2 of the PRD.

Two capabilities:
  1. extract_syllabus_structure() — turns raw syllabus text into
     {subject_name, units: [{unit_name, topics: [{name, weightage}]}]}
  2. generate_quiz() — turns a topic into 5 MCQs for the Practice Test /
     gate-review flow.

Every AI response is validated against a strict schema before it is
trusted — raw LLM output never reaches the database directly, per the
PRD's constraint on AI-generated content.
"""

import json

from openai import OpenAI

DEFAULT_MODEL = "gpt-4o-mini"

SYLLABUS_SYSTEM_PROMPT = """You are an academic syllabus parser for a student revision app.
Given raw text extracted from a syllabus PDF, extract its structure.

Return ONLY valid JSON, no prose, no markdown fences, matching exactly this shape:
{
  "subject_name": "string",
  "units": [
    {
      "unit_name": "string",
      "topics": [
        {"name": "string", "weightage": 1}
      ]
    }
  ]
}

Rules:
- weightage is an integer: 1 = low importance, 2 = medium, 3 = high importance or exam-critical.
  Infer it from marks/credit hints, repetition, or how central the topic sounds; default to 2 if unclear.
- Break each unit into 3-8 concrete, individually revisable topics (not whole chapters).
- Include lab or practical components as their own topics if the syllabus lists them.
- If you cannot find a subject name, use "Untitled subject".
- Do not invent topics that aren't implied by the text.
"""

QUIZ_SYSTEM_PROMPT = """You are a quiz generator for a spaced-repetition student revision app.
Generate exactly 5 multiple-choice questions for the given topic, at a difficulty appropriate
for checking whether a student has retained the topic well enough to move to the next revision gate.

Return ONLY valid JSON, no prose, no markdown fences, matching exactly this shape:
{
  "questions": [
    {"question": "string", "options": ["string", "string", "string", "string"], "correct_index": 0}
  ]
}

Rules:
- Exactly 4 options per question.
- correct_index is 0-based and must point at the correct option.
- Questions should test understanding, not just recall of a single word.
- Do not repeat the same question idea twice.
"""


def _client(api_key):
    if not api_key:
        raise ValueError("No API key set. Add one in the sidebar under AI settings.")
    return OpenAI(api_key=api_key)


def _chat_json(api_key, system_prompt, user_prompt, model=DEFAULT_MODEL, temperature=0.3):
    client = _client(api_key)
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        response_format={"type": "json_object"},
        temperature=temperature,
    )
    raw = resp.choices[0].message.content
    return json.loads(raw)


def extract_syllabus_structure(api_key, syllabus_text, model=DEFAULT_MODEL):
    if not syllabus_text or not syllabus_text.strip():
        raise ValueError("No text could be read from that PDF.")
    data = _chat_json(api_key, SYLLABUS_SYSTEM_PROMPT, syllabus_text[:14000], model=model, temperature=0.2)
    return _validate_syllabus_json(data)


def _validate_syllabus_json(data):
    if not isinstance(data, dict) or "units" not in data:
        raise ValueError("The AI's response was missing the expected structure.")

    subject_name = str(data.get("subject_name") or "Untitled subject").strip() or "Untitled subject"

    units = []
    for u in data.get("units", []) or []:
        if not isinstance(u, dict):
            continue
        unit_name = str(u.get("unit_name") or "Unit").strip() or "Unit"
        topics = []
        for t in u.get("topics", []) or []:
            if not isinstance(t, dict):
                continue
            name = str(t.get("name") or "").strip()
            if not name:
                continue
            try:
                weightage = int(t.get("weightage", 2))
            except (TypeError, ValueError):
                weightage = 2
            weightage = max(1, min(3, weightage))
            topics.append({"name": name, "weightage": weightage})
        if topics:
            units.append({"unit_name": unit_name, "topics": topics})

    if not units:
        raise ValueError("No topics could be extracted from that syllabus. Try a clearer PDF.")

    return {"subject_name": subject_name, "units": units}


def generate_quiz(api_key, topic_name, subject_name, model=DEFAULT_MODEL):
    user_prompt = f"Subject: {subject_name}\nTopic: {topic_name}\nGenerate 5 multiple-choice questions."
    data = _chat_json(api_key, QUIZ_SYSTEM_PROMPT, user_prompt, model=model, temperature=0.5)
    return _validate_quiz_json(data)


def _validate_quiz_json(data):
    if not isinstance(data, dict):
        raise ValueError("The AI's response was not valid JSON.")

    clean = []
    for q in data.get("questions", []) or []:
        if not isinstance(q, dict):
            continue
        question = str(q.get("question") or "").strip()
        options = q.get("options")
        if not question or not isinstance(options, list) or len(options) < 2:
            continue
        options = [str(o).strip() for o in options][:6]
        try:
            correct_index = int(q.get("correct_index", 0))
        except (TypeError, ValueError):
            correct_index = 0
        correct_index = max(0, min(len(options) - 1, correct_index))
        clean.append({"question": question, "options": options, "correct_index": correct_index})

    if not clean:
        raise ValueError("No valid questions were generated. Try again.")

    return clean
