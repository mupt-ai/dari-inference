import { useEffect } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

import { SiteFooter, SiteHeader } from "./home/Chrome";
import postIndex from "./blog/posts/index.json";

export type BlogPost = {
  slug: string;
  file: string;
  title: string;
  date: string;
  excerpt: string;
  author: string;
  cover: { src: string; alt: string };
  content: string;
};

const markdownFiles = import.meta.glob("./blog/posts/*.md", {
  eager: true,
  import: "default",
  query: "?raw",
}) as Record<string, string>;

function loadPosts(): BlogPost[] {
  try {
    return postIndex.map((metadata) => {
      const path = `./blog/posts/${metadata.file}`;
      const content = markdownFiles[path];

      if (content === undefined) {
        console.error(`Blog post Markdown not found: ${path}`);
        return null;
      }

      return { ...metadata, content };
    }).filter((post): post is BlogPost => post !== null);
  } catch (error) {
    console.error("Failed to load blog posts:", error);
    return [];
  }
}

export const posts: BlogPost[] = loadPosts();

export function getPost(slug: string): BlogPost | undefined {
  return posts.find((post) => post.slug === slug);
}

function formatDate(iso: string): string {
  const date = new Date(`${iso}T00:00:00Z`);
  return date.toLocaleDateString("en-US", {
    year: "numeric",
    month: "long",
    day: "numeric",
    timeZone: "UTC",
  });
}

function Markdown({ children }: { children: string }) {
  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm]}
      components={{
        h1: ({ children }) => (
          <h2 className="mt-12 text-2xl font-medium tracking-tight sm:text-3xl">
            {children}
          </h2>
        ),
        h2: ({ children }) => (
          <h2 className="mt-12 text-2xl font-medium tracking-tight sm:text-3xl">
            {children}
          </h2>
        ),
        h3: ({ children }) => (
          <h3 className="mt-10 text-xl font-medium tracking-tight">
            {children}
          </h3>
        ),
        p: ({ children }) => (
          <p className="mt-5 text-base leading-7 text-foreground/90">
            {children}
          </p>
        ),
        a: ({ href, children }) => {
          const external =
            href?.startsWith("http") &&
            !href.startsWith(window.location.origin);
          return (
            <a
              href={href}
              {...(external ? { target: "_blank", rel: "noreferrer" } : {})}
              className="text-brand underline decoration-brand-dark underline-offset-4 hover:decoration-brand"
            >
              {children}
            </a>
          );
        },
        strong: ({ children }) => (
          <strong className="font-semibold text-foreground">{children}</strong>
        ),
        em: ({ children }) => <em className="italic">{children}</em>,
        blockquote: ({ children }) => (
          <blockquote className="mt-6 border-l-2 border-brand/60 bg-card px-4 py-1 text-foreground/80 [&>p:first-child]:mt-3 [&>p:last-child]:mb-3">
            {children}
          </blockquote>
        ),
        ul: ({ children }) => (
          <ul className="mt-5 list-disc space-y-2 pl-6 text-base leading-7 text-foreground/90 marker:text-brand">
            {children}
          </ul>
        ),
        ol: ({ children }) => (
          <ol className="mt-5 list-decimal space-y-2 pl-6 text-base leading-7 text-foreground/90 marker:text-brand">
            {children}
          </ol>
        ),
        pre: ({ children }) => (
          <pre className="mt-5 overflow-x-auto border border-border bg-card p-4 text-xs leading-6 text-foreground/90">
            {children}
          </pre>
        ),
        code: ({ children, className }) => (
          <code
            className={
              className ??
              "border border-border bg-card px-1.5 py-0.5 text-[0.9em] text-foreground"
            }
          >
            {children}
          </code>
        ),
        img: ({ src, alt }) => (
          <img
            src={src}
            alt={alt ?? ""}
            className="mt-7 w-full border border-border"
          />
        ),
        table: ({ children }) => (
          <div className="mt-6 overflow-x-auto border border-border">
            <table className="w-full border-collapse text-left text-sm">
              {children}
            </table>
          </div>
        ),
        th: ({ children }) => (
          <th className="border-b border-border bg-card px-4 py-3 font-medium text-foreground">
            {children}
          </th>
        ),
        td: ({ children }) => (
          <td className="border-b border-border px-4 py-3 text-foreground/80 last:border-b-0">
            {children}
          </td>
        ),
        hr: () => <hr className="my-10 border-border" />,
      }}
    >
      {children}
    </ReactMarkdown>
  );
}

export function BlogNotFoundPage() {
  useEffect(() => {
    document.title = "Post Not Found — dari.dev Blog";
  }, []);

  return (
    <main className="linear-page min-h-screen bg-background text-foreground">
      <SiteHeader />
      <div className="mx-auto w-full max-w-4xl border-x border-border px-4 py-24 sm:px-8 sm:py-32">
        <div className="text-center">
          <p className="text-4xl font-medium text-muted-foreground">404</p>
          <h1 className="mt-4 text-2xl font-medium tracking-tight">
            Post Not Found
          </h1>
          <p className="mt-3 text-sm text-muted-foreground">
            The blog post you're looking for doesn't exist or has been removed.
          </p>
          <a
            href="/blog"
            className="mt-8 inline-block text-xs uppercase tracking-widest text-brand transition-colors hover:text-brand-light"
          >
            ← Back To Blog
          </a>
        </div>
      </div>
      <SiteFooter />
    </main>
  );
}

export function BlogIndexPage() {
  useEffect(() => {
    document.title = "Blog — dari.dev";
  }, []);

  return (
    <main className="linear-page min-h-screen bg-background text-foreground">
      <SiteHeader />
      <div className="linear-blog-shell linear-blog-index">
        <header className="linear-blog-header">
          <h1>
            Blog
          </h1>
          <p>
            Notes on model routing, agent cost, and building the routing layer
            for AI agents.
          </p>
        </header>

        <ol className="linear-post-list">
          {posts.map((post) => (
            <li key={post.slug}>
              <article className="linear-post-card">
                <a
                  href={`/blog/${post.slug}`}
                  className="linear-post-copy"
                >
                  <div>
                    <p className="linear-post-meta">
                      <time dateTime={post.date}>{formatDate(post.date)}</time>
                      <span aria-hidden="true"> · </span>
                      {post.author}
                    </p>
                    <h2>
                      {post.title}
                    </h2>
                    <p className="linear-post-excerpt">
                      {post.excerpt}
                    </p>
                    <p className="linear-post-link">
                      Read Article <span aria-hidden="true">→</span>
                    </p>
                  </div>
                </a>
                <a href={`/blog/${post.slug}`} className="linear-post-cover" aria-label={`Read ${post.title}`}>
                  <img src={post.cover.src} alt={post.cover.alt} />
                </a>
              </article>
            </li>
          ))}
        </ol>
      </div>
      <SiteFooter />
    </main>
  );
}

export function BlogPostPage({ post }: { post: BlogPost }) {
  useEffect(() => {
    document.title = `${post.title} — dari.dev Blog`;
  }, [post.title]);

  return (
    <main className="linear-page min-h-screen bg-background text-foreground">
      <SiteHeader />
      <article className="linear-blog-article">
        <a
          href="/blog"
          className="linear-blog-back"
        >
          ← Back To Blog
        </a>
        <h1>
          {post.title}
        </h1>
        <p className="linear-blog-byline">
          <time dateTime={post.date}>{formatDate(post.date)}</time> · {post.author}
        </p>
        <div className="linear-blog-content">
          <Markdown>{post.content}</Markdown>
        </div>
      </article>
      <SiteFooter />
    </main>
  );
}
