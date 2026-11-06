import { useEffect } from "react";

import { SiteFooter, SiteHeader } from "./home/Chrome";
import postIndex from "./blog/posts/index.json";
import { Markdown } from "./markdown";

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
