"""Split one message (typed or dictated) into a list of separate tasks.

Voice transcripts usually arrive as one long sentence, so besides plain
newlines and bullets we also recognise numbered lists ("1. ... 2. ..."),
sentence-style dictation ("Позвонить в банк. Купить хлеб.") and comma lists
where every part starts with a verb ("позвонить в банк, купить хлеб").
"""

from __future__ import annotations

import re

MAX_TASKS = 20

# Leading list markers: -, –, —, *, •, ▪, ☐, 1., 1), 1]
_MARKER_RE = re.compile(r"^(?:[-–—*•·▪●○☐✅✔]+|\d{1,2}\s*[.)\]])\s*")

# Inline numbered items: "1. купить хлеб 2. позвонить маме"
_INLINE_NUM_RE = re.compile(r"(?:^|(?<=[\s,;]))(\d{1,2})\s*[.)\]]\s+")

_LINE_SPLIT_RE = re.compile(r"[\n\r]+|;+")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_COMMA_SPLIT_RE = re.compile(r"\s*,\s*")
_AND_SPLIT_RE = re.compile(r"\s+(?:и|and)\s+", re.I)

# "задачи: ...", "список дел: ...", "план на день: ..."
_CUE_RE = re.compile(
    r"^(?:задачи|задач|список\s+дел|список\s+задач|план\s+на\s+(?:день|завтра|неделю)"
    r"|план|todo|to-?do|tasks?|my\s+tasks)\s*[:\-–—.]\s*",
    re.I,
)

_FILLER_RE = re.compile(
    r"^(?:и|а|потом|затем|также|ещё|еще|дальше|and|then|also|next)\s+", re.I
)

# Money mentions mean "this is an expense", not a task.
_MONEY_RE = re.compile(
    r"(?:[$€₽£¥₹฿]|\b(?:rub|usd|eur|thb|vnd|cny|jpy|krw|inr|gbp|aed|"
    r"руб\w*|бат\w*|доллар\w*|евро|донг\w*|юан\w*|тенге|лари|батов|бата)\b)",
    re.I,
)

# Questions, commands, reminders and events must not become plain tasks.
_NOT_TASK_RE = re.compile(
    r"\b(?:сколько|покажи|расскажи|посчитай|переведи|отмени|удали"
    r"|напомн\w*|напомин\w*|напомяну\w*|remind\w*|reminder"
    r"|встреч\w*|созвон\w*|meeting|событи\w*|event|календар\w*|calendar"
    r"|потратил\w*|заплатил\w*|купил\w*|оплатил\w*|spent|paid|bought)\b",
    re.I,
)

# A time ("15:00", "в 10", "10 утра") is fine inside a task title.
_TIME_RE = re.compile(
    r"\b\d{1,2}[:.]\d{2}\b|\b(?:в|к|at|by)\s*\d{1,2}\b"
    r"|\b\d{1,2}\s*(?:ч|час\w*|am|pm|утра|дня|вечера)\b",
    re.I,
)

# Russian infinitives (позвонить, купить, печь) and imperatives (купи, проверь).
_RU_VERB_RE = re.compile(
    r"^[а-яё]{2,}(?:ть|ться|ти|чь|й|и|ь|ай|уй|ей|ой)\b", re.I
)

_EN_VERBS = {
    "ask", "book", "buy", "call", "check", "clean", "confirm", "contact",
    "deploy", "download", "email", "finish", "fix", "follow", "get", "mail",
    "meet", "message", "order", "pay", "pick", "plan", "prepare", "print",
    "read", "renew", "reply", "request", "review", "send", "sign", "submit",
    "tell", "test", "text", "update", "upload", "write",
}


def starts_with_verb(text: str) -> bool:
    words = text.strip().split()
    if not words:
        return False
    first = words[0].lower().strip("\"'«».,:;!?")
    if first in _EN_VERBS:
        return True
    return bool(_RU_VERB_RE.match(first))


def clean_task(raw: str) -> str:
    """Strip bullets, numbering, filler words and stray punctuation."""
    s = (raw or "").strip()
    for _ in range(3):
        stripped = _MARKER_RE.sub("", s, count=1).strip()
        if stripped == s:
            break
        s = stripped
    prev = None
    while prev != s:
        prev = s
        s = _FILLER_RE.sub("", s, count=1).strip()
    s = s.strip(" \t\"'«»“”„`")
    s = s.strip(".,;:!?—–- ")
    s = re.sub(r"\s+", " ", s)
    if s and s[0].isalpha() and s[0].islower():
        s = s[0].upper() + s[1:]
    return s


def is_plain_task(item: str) -> bool:
    """True when the item is a task title, not an expense/question/reminder."""
    if len(item) < 2:
        return False
    if _NOT_TASK_RE.search(item):
        return False
    if _MONEY_RE.search(item):
        return False
    if re.search(r"\d", item):
        return bool(_TIME_RE.search(item)) or starts_with_verb(item)
    return True


def _mostly_verbs(chunks: list[str]) -> bool:
    if len(chunks) < 2:
        return False
    hits = sum(1 for c in chunks if starts_with_verb(c))
    return hits >= 2 and hits >= len(chunks) * 0.8


def _numbered_parts(text: str) -> list[str]:
    marks = list(_INLINE_NUM_RE.finditer(text))
    if len(marks) < 2:
        return []
    parts: list[str] = []
    for i, m in enumerate(marks):
        start = m.end()
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        seg = text[start:end].strip(" ,;")
        if seg:
            parts.append(seg)
    return parts


def split_tasks(text: str) -> list[str]:
    """Best-effort split of free-form text into task-sized chunks."""
    t = (text or "").strip()
    if not t:
        return []

    cue = _CUE_RE.match(t)
    if cue:
        rest = t[cue.end():].strip()
        if not rest:
            return [t]
        parts = [p.strip(" ,;") for p in re.split(r"[\n\r;]+|\s*,\s*", rest)]
        parts = [p for p in parts if p]
        if len(parts) < 2:
            # "задачи: позвонить в банк и купить хлеб и написать отчёт"
            and_parts = [p.strip(" ,;") for p in _AND_SPLIT_RE.split(rest)]
            and_parts = [p for p in and_parts if p]
            if len(and_parts) >= 2 and _mostly_verbs(and_parts):
                return and_parts
        return parts or [rest]

    lines = [p for p in _LINE_SPLIT_RE.split(t) if p.strip()]
    if len(lines) >= 2:
        return lines

    numbered = _numbered_parts(t)
    if len(numbered) >= 2:
        return numbered

    sentences = [p for p in _SENTENCE_SPLIT_RE.split(t) if p.strip()]
    if len(sentences) >= 2 and _mostly_verbs(sentences):
        return sentences

    chunks = [p for p in _COMMA_SPLIT_RE.split(t) if p.strip()]
    if len(chunks) >= 2 and _mostly_verbs(chunks):
        return chunks

    return [t]


def extract_task_list(text: str) -> list[str] | None:
    """Return cleaned task titles when the message really is a list of tasks.

    Returns None when the text is a single task or when any item looks like an
    expense, reminder, event or question, so other handlers keep working.
    """
    parts = split_tasks(text)
    if len(parts) < 2:
        return None

    tasks: list[str] = []
    seen: set[str] = set()
    for part in parts:
        title = clean_task(part)
        if not title:
            continue
        if not is_plain_task(title):
            return None
        key = title.lower()
        if key in seen:
            continue
        seen.add(key)
        tasks.append(title)
        if len(tasks) >= MAX_TASKS:
            break

    return tasks if len(tasks) >= 2 else None
