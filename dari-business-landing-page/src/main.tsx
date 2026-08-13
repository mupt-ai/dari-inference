import React from "react";
import ReactDOM from "react-dom/client";

import "./base.css";
import Threshold from "./versions/threshold";

function App(): React.ReactNode {
  const pathname = window.location.pathname.replace(/\/+$/, "") || "/";

  if (pathname === "/") {
    return <Threshold />;
  }

  return (
    <main className="not-found">
      <a className="not-found-brand" href="/" aria-label="Dari Home">
        <img src="/landing/logo-mark.svg" alt="" />
        <span>Dari</span>
      </a>
      <div>
        <p>404</p>
        <h1>This Page Doesn’t Exist.</h1>
        <a href="/">Return Home <span aria-hidden="true">→</span></a>
      </div>
    </main>
  );
}

// The browser attempts fragment navigation before this client-rendered page has
// mounted its sections. Retry briefly so refreshed and shared deep links work.
function scrollToLocationHash(): void {
  const id = decodeURIComponent(window.location.hash.slice(1));
  if (!id) return;

  let attempts = 0;
  const tryScroll = () => {
    const element = document.getElementById(id);
    if (element) {
      element.scrollIntoView();
      return;
    }
    if (attempts < 20) {
      attempts += 1;
      window.requestAnimationFrame(tryScroll);
    }
  };
  window.requestAnimationFrame(tryScroll);
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);

scrollToLocationHash();
