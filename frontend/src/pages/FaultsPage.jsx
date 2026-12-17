import AddFaultForm from "../components/AddFaultForm.jsx";
import EmptyPage from "../components/EmptyPage.jsx";

// רשימת התקלות תיבנה ב-#27. בינתיים מוצג כאן רק הטופס של אב הבית (#26).
export default function FaultsPage() {
  return (
    <>
      <EmptyPage title="תקלות" issue={27} />
      <AddFaultForm />
    </>
  );
}
