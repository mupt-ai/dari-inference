import React from "react";
import ReactDOM from "react-dom/client";

import Landing, { PricingPage } from "./App";
import "./styles.css";

const APP_ORIGIN = "https://app.dari.dev";
const APP_PATH_PREFIXES = [
  "/admin",
  "/agents",
  "/api-keys",
  "/auth/callback",
  "/credentials",
  "/evals",
  "/invitations",
  "/login",
  "/router",
  "/routers",
  "/settings",
  "/usage",
];

if (isAppPath(window.location.pathname)) {
  window.location.replace(
    `${APP_ORIGIN}${window.location.pathname}${window.location.search}${window.location.hash}`
  );
} else {
  const page =
    window.location.pathname === "/pricing" ? <PricingPage /> : <Landing />;
  ReactDOM.createRoot(document.getElementById("root")!).render(
    <React.StrictMode>{page}</React.StrictMode>
  );
}

function isAppPath(pathname: string): boolean {
  return APP_PATH_PREFIXES.some(
    (prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`)
  );
}
