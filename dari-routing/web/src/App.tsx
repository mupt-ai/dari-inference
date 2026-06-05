import { Navigate, Route, Routes, useLocation } from "react-router-dom";

import { useAuthState } from "@/lib/auth";
import AuthCallback from "@/routes/AuthCallback";
import DashboardLayout from "@/routes/DashboardLayout";
import Generations from "@/routes/Generations";
import Home from "@/routes/Home";
import Login from "@/routes/Login";
import Models from "@/routes/Models";

export default function App() {
  const auth = useAuthState();

  if (auth.status === "loading") {
    return (
      <div className="flex h-screen items-center justify-center text-muted-foreground">
        loading...
      </div>
    );
  }

  return (
    <Routes>
      <Route path="/auth/callback" element={<AuthCallback />} />
      <Route path="/login" element={<Login />} />
      {auth.status === "signed_out" ? (
        <Route path="*" element={<RedirectToLogin />} />
      ) : (
        <Route element={<DashboardLayout session={auth.session} />}>
          <Route index element={<Home />} />
          <Route path="/logs" element={<Generations />} />
          <Route path="/models" element={<Models />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      )}
    </Routes>
  );
}

function RedirectToLogin() {
  const location = useLocation();
  const next = `${location.pathname}${location.search}${location.hash}`;
  if (next !== "/login") {
    window.sessionStorage.setItem("dari.routing.loginNext", next);
  }
  return <Navigate to="/login" replace />;
}
