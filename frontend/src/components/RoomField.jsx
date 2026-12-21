// בחירת חדר בהקלדה, במקום רשימה נפתחת של כל החדרים בבניין (#108).
// לפני שמקלידים לא נפתח כלום. בזמן ההקלדה מופיעות עד 6 הצעות ככפתורים קטנים.
// onChange מקבלת את מספר החדר, או "" כשמה שהוקלד הוא עוד לא חדר קיים.

import { useState } from "react";

const MAX_SUGGESTIONS = 6;

export default function RoomField({ rooms, value, onChange }) {
  const [text, setText] = useState(value);
  const query = text.trim().toUpperCase();
  const matches =
    query && !value
      ? rooms.filter((room) => room.id.toUpperCase().startsWith(query) || room.name?.includes(text.trim()))
      : [];

  function type(next) {
    setText(next);
    const exact = rooms.find((room) => room.id.toUpperCase() === next.trim().toUpperCase());
    onChange(exact?.id ?? "");
  }

  function pick(id) {
    setText(id);
    onChange(id);
  }

  return (
    <div className="room-field">
      <label>
        חדר
        <input
          value={text}
          onChange={(e) => type(e.target.value)}
          placeholder="מספר חדר, למשל 101"
          autoComplete="off"
        />
      </label>
      {matches.length > 0 && (
        <div className="chips" role="group" aria-label="חדרים מתאימים">
          {matches.slice(0, MAX_SUGGESTIONS).map((room) => (
            <button key={room.id} type="button" onClick={() => pick(room.id)}>
              {room.name ? `${room.id} · ${room.name}` : room.id}
            </button>
          ))}
        </div>
      )}
      {query && !value && rooms.length > 0 && matches.length === 0 && (
        <span className="error" role="alert">לא נמצא חדר כזה</span>
      )}
    </div>
  );
}
