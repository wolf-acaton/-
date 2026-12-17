import { useParams } from "react-router-dom";
import EmptyPage from "../components/EmptyPage.jsx";

export default function AcCardPage() {
  const { id } = useParams();
  return <EmptyPage title={`כרטיס מזגן ${id}`} issue={35} />;
}
