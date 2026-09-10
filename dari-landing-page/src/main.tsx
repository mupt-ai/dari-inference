import React from "react";
import ReactDOM from "react-dom/client";

import { PricingPage } from "./App";
import BenchmarkConcepts from "./BenchmarkConcepts";
import LinearLanding from "./LandingDirections";
import { BlogIndexPage, BlogNotFoundPage, BlogPostPage, getPost } from "./blog";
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

function isAppPath(pathname: string): boolean {
  return APP_PATH_PREFIXES.some(
    (prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`)
  );
}

function renderPage(): React.ReactNode {
  const pathname = window.location.pathname.replace(/\/+$/, "") || "/";

  if (pathname === "/pricing") {
    return <PricingPage />;
  }

  if (pathname === "/benchmark-concepts") {
    return <BenchmarkConcepts />;
  }

  if (pathname === "/blog") {
    return <BlogIndexPage />;
  }

  if (pathname.startsWith("/blog/")) {
    const slug = pathname.slice("/blog/".length);
    const post = getPost(slug);
    if (post) {
      return <BlogPostPage post={post} />;
    }
    return <BlogNotFoundPage />;
  }

  return <LinearLanding />;
}

// The page is client-rendered, so the browser's own fragment scroll runs
// before the target element exists; retry until React has committed it.
function scrollToLocationHash(): void {
  const id = decodeURIComponent(window.location.hash.slice(1));
  if (!id) {
    return;
  }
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

if (isAppPath(window.location.pathname)) {
  window.location.replace(
    `${APP_ORIGIN}${window.location.pathname}${window.location.search}${window.location.hash}`
  );
} else {
  ReactDOM.createRoot(document.getElementById("root")!).render(
    <React.StrictMode>{renderPage()}</React.StrictMode>
  );
  scrollToLocationHash();
}
