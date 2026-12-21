"""מיזי קורא את האפיון: חלוקה לצ'אנקים עם חפיפה, וחיפוש הקטעים שקשורים לשאלה.

1. קריאה: האפיון (docs/*.docx) מתחלק לסעיפים לפי הכותרות שלו. שורה בטבלה הופכת לשורת טקסט עם שמות העמודות.
2. צ'אנקים: סעיף ארוך מתחלק לקטעים של עד CHUNK_SIZE תווים. כל קטע מתחיל ב-OVERLAP התווים האחרונים של הקטע
   הקודם, כדי שמשפט שנחתך בין שני קטעים יופיע שלם לפחות באחד מהם.
3. אינדקס: לכל קטע מחשבים embedding (מספרים שמתארים את המשמעות). נשמר ב-INDEX_FILE (לא עולה ל-Git),
   ומחושב מחדש רק כשהאפיון, המודל או אופן החלוקה משתנים.
4. חיפוש: הקטעים שהמשמעות שלהם הכי קרובה לשאלה. בלי חיבור ל-AI: חיפוש לפי מילים משותפות.

בקובץ האפיון יש שתי גרסאות של חלק א'. השנייה (אחרי UPDATED_PART_MARK) היא המעודכנת, והקטעים שלה מסומנים.
"""

import hashlib
import json
import math
import os
import re
import tempfile
import threading
import zipfile
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree

SPEC_FILE = Path(__file__).resolve().parent.parent / "docs" / "אקלימה - אפיון מאוחד.docx"
INDEX_FILE = Path(__file__).resolve().parent / "assistant_docs_index.json"

CHUNK_SIZE = 800
OVERLAP = 150
TOP_CHUNKS = 5
MIN_SIMILARITY = 0.33      # מתחת לזה הקטע לא קשור לשאלה (נבדק על שאלות אמיתיות עם text-embedding-3-large)
EMBED_BATCH = 100

UPDATED_PART_MARK = "מסמך אפיון · אקלימה"
UPDATED_LABEL = "חלק א' המעודכן"
# שאלות שעוד אין להן תשובה: לא נותנים למיזי, כדי שלא יציג אותן כעובדות
SKIP_SECTIONS = ("שאלות פתוחות", "שאלון לבירור", "הנחות שצריך לאמת")

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


@dataclass(frozen=True)
class Chunk:
    section: str          # "6.4 הרשאות", או "חלק א' המעודכן › 6.4 הרשאות"
    text: str

    @property
    def title(self):
        """שם קצר להצגה: רק הכותרת הפנימית ביותר."""
        return self.section.rsplit(" › ", 1)[-1]

    @property
    def full_text(self):
        return f"{self.section}\n{self.text}"


# ---------- קריאה וחלוקה ----------

def _text(element):
    return "".join(t.text or "" for t in element.iter(f"{_W}t")).strip()


def _table_lines(table):
    rows = [[_text(cell) for cell in row.findall(f"{_W}tc")] for row in table.findall(f"{_W}tr")]
    if len(rows) == 1:                    # תיבת הערה, בלי כותרות
        yield "; ".join(cell for cell in rows[0] if cell)
        return
    header = rows[0] if rows else []
    for row in rows[1:]:
        cells = [f"{name}: {value}" if name else value
                 for name, value in zip(header, row, strict=False) if value]
        if cells:
            yield "; ".join(cells)


def read_sections(path):
    """[(שם הסעיף, הטקסט שלו)] לפי סדר המסמך."""
    with zipfile.ZipFile(path) as docx:
        body = ElementTree.fromstring(docx.read("word/document.xml")).find(f"{_W}body")
    sections, headings, updated, lines = [], {}, False, []

    def close():
        title = " › ".join(([UPDATED_LABEL] if updated else []) + [headings[level] for level in sorted(headings)])
        if lines and not any(skip in title for skip in SKIP_SECTIONS):
            sections.append((title or "פתיחה", "\n".join(lines)))
        lines.clear()

    for element in body:
        if element.tag == f"{_W}tbl":
            lines.extend(_table_lines(element))
            continue
        text = _text(element)
        if element.tag != f"{_W}p" or not text:
            continue
        style = element.find(f"{_W}pPr/{_W}pStyle")
        level = re.fullmatch(r"Heading(\d)", style.get(f"{_W}val") if style is not None else "")
        if level:
            close()
            headings = {k: v for k, v in headings.items() if k < int(level[1])} | {int(level[1]): text}
        elif text == UPDATED_PART_MARK:
            close()
            headings, updated = {}, True
        else:
            lines.append(text)
    close()
    return sections


def split_text(text, size=CHUNK_SIZE, overlap=OVERLAP):
    """קטעים של עד size תווים, עם חפיפה. חותכים בסוף שורה, ואם אין אז בסוף משפט או בין מילים."""
    pieces, start = [], 0
    while len(text) - start > size:
        window = text[start:start + size]
        cut = next((pos + len(end) for end in ("\n", ". ", " ") if (pos := window.rfind(end)) >= size // 2), size)
        pieces.append(window[:cut].strip())
        end = start + cut
        start = end - overlap
        space = re.search(r"\s", text[start:end])      # החפיפה מתחילה במילה שלמה
        start += space.end() if space else 0
    pieces.append(text[start:].strip())
    return pieces


def load_chunks(path=None):
    return [Chunk(section, piece) for section, text in read_sections(path or SPEC_FILE) for piece in split_text(text)]


# ---------- אינדקס ----------

_lock = threading.Lock()
_loaded = {}              # {"stamp", "chunks"} ואחרי חישוב גם {"key", "vectors"}


def _chunks():
    stamp = (str(SPEC_FILE), SPEC_FILE.stat().st_mtime_ns)
    if _loaded.get("stamp") != stamp:
        chunks = load_chunks()
        _loaded.clear()
        _loaded.update(stamp=stamp, chunks=chunks)
    return _loaded["chunks"]


def _normalize(vector):
    length = math.sqrt(sum(x * x for x in vector)) or 1.0
    return [round(x / length, 6) for x in vector]


def _vectors(chunks, embed, model):
    """ה-embeddings של הקטעים: מהזיכרון, מהקובץ, או חישוב חדש."""
    key = hashlib.sha256(json.dumps([model, [c.full_text for c in chunks]]).encode()).hexdigest()
    if _loaded.get("key") == key:
        return _loaded["vectors"]
    try:
        saved = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
        vectors = saved["vectors"] if saved["key"] == key else None
    except (OSError, ValueError, KeyError, TypeError):
        vectors = None
    if vectors is None:
        vectors = []
        for i in range(0, len(chunks), EMBED_BATCH):
            vectors += [_normalize(v) for v in embed([c.full_text for c in chunks[i:i + EMBED_BATCH]])]
        _save_index({"key": key, "vectors": vectors})
    _loaded.update(key=key, vectors=vectors)
    return vectors


def _save_index(data):
    """כתיבה לקובץ זמני והחלפה, כדי שלא יישאר קובץ חצי כתוב. אם אי אפשר לשמור, עובדים מהזיכרון."""
    try:
        fd, temp = tempfile.mkstemp(dir=INDEX_FILE.parent, prefix=INDEX_FILE.stem, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(temp, INDEX_FILE)
    except OSError:
        pass


# ---------- חיפוש ----------

def search(question, embed, model):
    """הקטעים מהאפיון שקשורים לשאלה, מהקרוב לרחוק. embed: פונקציה שמקבלת טקסטים ומחזירה embeddings."""
    with _lock:
        chunks = _chunks()
        vectors = _vectors(chunks, embed, model)
    target = _normalize(embed([question])[0])
    scored = sorted(((sum(a * b for a, b in zip(target, v, strict=True)), i) for i, v in enumerate(vectors)),
                    reverse=True)
    return [chunks[i] for score, i in scored[:TOP_CHUNKS] if score >= MIN_SIMILARITY]


# מילים שיש כמעט בכל שאלה, ולא אומרות על מה שואלים
COMMON_WORDS = {"איך", "מתי", "כמה", "האם", "למה", "איזה", "אילו", "צריך", "אפשר", "קורה", "זמן", "יש", "היום", "מחר"}


def _words(text):
    """מילים בלי אותיות שימוש ("בלילה" -> "לילה"), כדי להשוות גם כשהניסוח קצת שונה."""
    found = {re.sub(r"^[הבלוושמכ]{1,2}(?=.{3})", "", w) for w in re.findall(r"[\u0590-\u05FF]{3,}", text)}
    return found - COMMON_WORDS


def search_words(question, limit=2):
    """חיפוש בלי AI: הקטעים עם הכי הרבה מילים משותפות (לפחות שתיים), ומילה נדירה שווה יותר."""
    with _lock:
        chunks = _chunks()
    words = [_words(c.full_text) for c in chunks]
    asked = _words(question)
    weight = {w: math.log(len(chunks) / n) for w in asked if (n := sum(w in found for found in words))}
    scored = sorted(((sum(weight[w] for w in weight if w in found), i) for i, found in enumerate(words)
                     if sum(w in found for w in weight) >= 2), reverse=True)
    return [chunks[i] for _, i in scored[:limit]]
