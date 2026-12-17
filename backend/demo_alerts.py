"""הדגמה של מסך ההתראות (אישיו #25): יוצרת התראת "חדר ריק" כדי לראות את החלון הקופץ.

מהתיקייה backend, כשהשרת והממשק רצים ואב הבית מחוברת במסך:
    python demo_alerts.py            התראת חדר ריק בחדר 101
    python demo_alerts.py 205        התראת חדר ריק בחדר אחר
    python demo_alerts.py 101 fault  התראה רגילה (חשד לתקלה), בלי כפתורים

עד שאישיו #21 תיצור את ההתראה הזאת לבד, זו הדרך לבדוק את המסך.
"""

import sys

from alerts import CARETAKER, EMPTY_ROOM, GRADE_SECRETARY, create_alert
from db.database import connect


def main():
    room_id = sys.argv[1] if len(sys.argv) > 1 else "101"
    kind = sys.argv[2] if len(sys.argv) > 2 else "empty"
    with connect() as conn:
        if kind == "fault":
            ids = create_alert(conn, "fault_suspect", f"חשד לתקלה במזגן {room_id}-A (הדגמה)",
                               [CARETAKER], ac_id=f"{room_id}-A", is_evening=False)
        else:
            ids = create_alert(conn, EMPTY_ROOM,
                               f"חדר {room_id} ריק 5 דקות בזמן שיעור. המזגנים ייכבו בעוד 10 דקות",
                               [CARETAKER, GRADE_SECRETARY], room_id=room_id, is_evening=False)
    print(f"נוצרו {len(ids)} התראות. אמורות לקפוץ במסך תוך שנייה-שתיים.")


if __name__ == "__main__":
    main()
