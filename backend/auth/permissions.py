CARETAKER = "caretaker"
SECRETARY = "secretary"
MANAGEMENT = "management"


def can_see_room(user, room):
    if user["role"] in (CARETAKER, MANAGEMENT):
        return True
    if user["role"] == SECRETARY:
        return room["grade_id"] is not None and room["grade_id"] == user["grade_id"]
    return False


def can_control_room(user, room):
    if user["role"] == CARETAKER:
        return True
    if user["role"] == SECRETARY:
        return can_see_room(user, room)
    return False


def visible_rooms_sql(user):
    if user["role"] in (CARETAKER, MANAGEMENT):
        return "SELECT * FROM rooms ORDER BY id", ()
    if user["role"] == SECRETARY:
        return "SELECT * FROM rooms WHERE grade_id = ? ORDER BY id", (user["grade_id"],)
    return "SELECT * FROM rooms WHERE 0", ()
