"""בונה את קובץ הדוגמה לייבוא, samples/acs_sample.xlsx, מאותם מזגנים שיש בנתוני הדמה.

בתיקייה backend:  python -m samples.make_acs_sample
"""

import tempfile
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font

from ac_import import AGE_VALUES, COLUMNS, CONTROL_VALUES
from db.database import connect
from db.seed import seed

SAMPLE_FILE = Path(__file__).with_name("acs_sample.xlsx")


def make_sample(path=SAMPLE_FILE):
    ages = {value: text for text, value in AGE_VALUES.items()}
    controls = {value: text for text, value in CONTROL_VALUES.items()}
    with tempfile.TemporaryDirectory() as tmp:  # מסד זמני, לא המסד שעובדים איתו
        db, _ = seed(Path(tmp) / "sample.db", data="demo")
        with connect(db) as conn:
            acs = conn.execute("SELECT * FROM acs ORDER BY id").fetchall()

    book = Workbook()
    sheet = book.active
    sheet.title = "מזגנים"
    sheet.sheet_view.rightToLeft = True
    sheet.freeze_panes = "A2"
    sheet.append(COLUMNS)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
        sheet.column_dimensions[cell.column_letter].width = 16
    for ac in acs:
        sheet.append([ac["tag"], int(ac["room_id"]), ac["position_in_room"], ac["manufacturer"], ac["model"],
                      ac["year"], ac["power_kw"], ages[ac["is_new"]], controls[ac["control_method"]]])
    book.save(path)
    return len(acs)


if __name__ == "__main__":
    print(f"{make_sample()} ACs -> {SAMPLE_FILE}")
