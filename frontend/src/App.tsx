import { Route, Routes } from "react-router-dom";
import Layout from "./components/Layout";
import Overview from "./pages/Overview";
import Alerts from "./pages/Alerts";
import Station from "./pages/Station";
import Recommendations from "./pages/Recommendations";
import Decisions from "./pages/Decisions";
import Health from "./pages/Health";
import Chaos from "./pages/Chaos";
import Login from "./pages/Login";

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route element={<Layout />}>
        <Route index element={<Overview />} />
        <Route path="alerts" element={<Alerts />} />
        <Route path="stations/:id" element={<Station />} />
        <Route path="recommendations" element={<Recommendations />} />
        <Route path="decisions" element={<Decisions />} />
        <Route path="health" element={<Health />} />
        <Route path="chaos" element={<Chaos />} />
      </Route>
    </Routes>
  );
}
