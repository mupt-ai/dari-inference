import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";

import { Toaster } from "@/components/ui/sonner";
import ConsoleApp from "@/console/ConsoleApp";
import { initPostHog } from "@/lib/posthog";
import "@/styles/globals.css";

initPostHog("console");

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <BrowserRouter>
      <ConsoleApp />
      <Toaster />
    </BrowserRouter>
  </React.StrictMode>
);
