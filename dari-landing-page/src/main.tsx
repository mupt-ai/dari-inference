import React from "react";
import ReactDOM from "react-dom/client";

import { BlogIndexPage, BlogNotFoundPage, BlogPostPage, getPost } from "./blog";
import Home from "./home/Home";
import { PrivacyPolicyPage, TermsOfServicePage } from "./legal";
import { PricingPage } from "./Pricing";
import { Scrollbar } from "./Scrollbar";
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

  // /blog/index.html is served as a static file, so it must show the index
  // rather than being read as a post slug.
  if (pathname === "/blog" || pathname === "/blog/index.html") {
    return <BlogIndexPage />;
  }

  if (pathname === "/privacy") {
    return <PrivacyPolicyPage />;
  }

  if (pathname === "/terms") {
    return <TermsOfServicePage />;
  }

  if (pathname.startsWith("/blog/")) {
    const slug = pathname.slice("/blog/".length);
    const post = getPost(slug);
    if (post) {
      return <BlogPostPage post={post} />;
    }
    return <BlogNotFoundPage />;
  }

  return <Home />;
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
    <React.StrictMode>
      {renderPage()}
      <Scrollbar />
    </React.StrictMode>
  );
  scrollToLocationHash();
}
