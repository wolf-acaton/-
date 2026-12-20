// איך כל סוג התראה נראה (#108): אייקון וצבע. tone הוא שם צבע מ-index.css.

const LOOK = {
  empty_room: { icon: "door", tone: "amber" },
  board_command_expired: { icon: "door", tone: "amber" },
  stayed_after_lessons: { icon: "/users", tone: "teal" },
  presence_no_lesson: { icon: "/users", tone: "teal" },
  command_failed: { icon: "bolt", tone: "amber" },
  fault_suspect: { icon: "/faults", tone: "red" },
  sensor_fault: { icon: "sensor", tone: "red" },
  fault_closed: { icon: "/faults", tone: "green" },
  fault_reminder: { icon: "/faults", tone: "amber" },
  cleaning_due: { icon: "/cleaning", tone: "green" },
  room_all_faulty: { icon: "/faults", tone: "red" },
};

export function alertLook(alert) {
  const look = LOOK[alert.type] ?? { icon: "/alerts", tone: "teal" };
  return alert.is_urgent ? { ...look, tone: "red" } : look;
}
