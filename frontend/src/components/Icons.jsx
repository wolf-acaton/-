// אייקונים קטנים לתפריט ולפס העליון (#108). ציור קווי, בצבע הטקסט שמסביב.

const PATHS = {
  "/": (
    <>
      <rect x="3" y="3" width="7" height="7" rx="1.5" />
      <rect x="14" y="3" width="7" height="7" rx="1.5" />
      <rect x="3" y="14" width="7" height="7" rx="1.5" />
      <rect x="14" y="14" width="7" height="7" rx="1.5" />
    </>
  ),
  "/alerts": (
    <>
      <path d="M6 16V11a6 6 0 0 1 12 0v5l2 2H4z" />
      <path d="M10 20a2 2 0 0 0 4 0" />
    </>
  ),
  "/overview": (
    <>
      <path d="M3 12s3-7 9-7 9 7 9 7-3 7-9 7-9-7-9-7z" />
      <circle cx="12" cy="12" r="3" />
    </>
  ),
  "/faults": <path d="M14 6a4 4 0 0 0-5 5L4 16l4 4 5-5a4 4 0 0 0 5-5l-2 2-2-2 2-2z" />,
  "/ac": (
    <>
      <rect x="3" y="5" width="18" height="9" rx="2" />
      <path d="M7 18v2M12 18v2M17 18v2M6 11h12" />
    </>
  ),
  "/cleaning": <path d="M12 3c3 4 6 7 6 10a6 6 0 0 1-12 0c0-3 3-6 6-10z" />,
  "/savings": <path d="M4 19h16M7 16v-5M12 16V7M17 16v-8" />,
  "/maintenance-report": (
    <>
      <rect x="5" y="3" width="14" height="18" rx="2" />
      <path d="M9 8h6M9 12h6M9 16h4" />
    </>
  ),
  "/settings": (
    <>
      <path d="M4 7h10M18 7h2M4 17h4M12 17h8" />
      <circle cx="16" cy="7" r="2" />
      <circle cx="10" cy="17" r="2" />
    </>
  ),
  "/users": (
    <>
      <circle cx="9" cy="8" r="3.5" />
      <path d="M3 20c0-3.5 2.7-6 6-6s6 2.5 6 6M16 11a3 3 0 1 0 0-6M21 20c0-3-1.8-5.3-4.5-5.9" />
    </>
  ),
  logout: <path d="M9 4H5v16h4M14 8l-4 4 4 4M10 12h10" />,
  plus: <path d="M12 5v14M5 12h14" />,
  sensor: (
    <>
      <circle cx="12" cy="12" r="2" />
      <path d="M8.5 8.5a5 5 0 0 0 0 7M15.5 8.5a5 5 0 0 1 0 7M5.6 5.6a9 9 0 0 0 0 12.8M18.4 5.6a9 9 0 0 1 0 12.8" />
    </>
  ),
  message: <path d="M4 5h16v11H9l-5 4z" />,
  close: <path d="M6 6l12 12M18 6L6 18" />,
  door: <path d="M13 4h5v16h-5M4 20V4l9-1v18zM10 12h.01" />,
  bolt: <path d="M13 3L5 14h6l-1 7 8-11h-6z" />,
  moon: <path d="M20 14A8 8 0 0 1 10 4a8 8 0 1 0 10 10z" />,
  sun: (
    <>
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5L19 19M5 19l1.5-1.5M17.5 6.5L19 5" />
    </>
  ),
  sound: <path d="M4 9h4l5-4v14l-5-4H4zM16 9a4 4 0 0 1 0 6M18.5 6.5a8 8 0 0 1 0 11" />,
  "sound-off": <path d="M4 9h4l5-4v14l-5-4H4zM16 9l5 6M21 9l-5 6" />,
  // החלפת סיסמה אישית (#126)
  key: (
    <>
      <circle cx="8" cy="15" r="4" />
      <path d="M11 12l9-9M16 3l3 3M19 6l2 2" />
    </>
  ),
};

export function Icon({ name, size = 18 }) {
  return (
    <svg
      className="icon"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {PATHS[name] ?? PATHS["/"]}
    </svg>
  );
}

// הלוגו של אקלימה: מזגן קיר קטן עם אוויר קר
export function Logo({ size = 24 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true">
      <rect x="3" y="6" width="26" height="13" rx="4" fill="none" stroke="#16566a" strokeWidth="2.4" />
      <line x1="7" y1="15" x2="25" y2="15" stroke="#16566a" strokeWidth="2" strokeLinecap="round" />
      <path
        d="M10 23 q-2 3 0 6 M16 23 q-2 3 0 6 M22 23 q-2 3 0 6"
        stroke="#2b8299"
        strokeWidth="2"
        fill="none"
        strokeLinecap="round"
      />
    </svg>
  );
}
