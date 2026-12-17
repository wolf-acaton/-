import { useParams } from "react-router-dom";
import EmptyPage from "../components/EmptyPage.jsx";

export default function RoomPage() {
  const { id } = useParams();
  return <EmptyPage title={`חדר ${id}`} issue={24} />;
}
