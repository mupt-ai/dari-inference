import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";

import { Toaster } from "@/components/ui/sonner";
import LinkApp from "@/link-app/LinkApp";
import { initPostHog } from "@/lib/posthog";
import "@/styles/globals.css";

initPostHog("link");

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <BrowserRouter>
      <LinkApp />
      <Toaster />
    </BrowserRouter>
  </React.StrictMode>
);
