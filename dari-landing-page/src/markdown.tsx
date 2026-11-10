import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { CacheCurve } from "./blog/CacheCurve";
import { BenchmarkExplorer } from "./home/Home";

type HastNode = { type: string; value?: string; children?: HastNode[] };

// A heading's id comes from its text, so a post can link to its own sections.
function headingId(node: HastNode | undefined): string | undefined {
  if (!node) return undefined;
  const text = (n: HastNode): string => (n.type === "text" ? n.value ?? "" : (n.children ?? []).map(text).join(""));
  return text(node).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
}

// The site's Markdown renderer, shared by the blog and the legal pages.
export function Markdown({ children }: { children: string }) {
  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm]}
      components={{
        h1: ({ children, node }) => (
          <h2 id={headingId(node)} className="mt-12 scroll-mt-24 text-2xl font-medium tracking-tight sm:text-3xl">
            {children}
          </h2>
        ),
        h2: ({ children, node }) => (
          <h2 id={headingId(node)} className="mt-12 scroll-mt-24 text-2xl font-medium tracking-tight sm:text-3xl">
            {children}
          </h2>
        ),
        h3: ({ children, node }) => (
          <h3 id={headingId(node)} className="mt-10 scroll-mt-24 text-xl font-medium tracking-tight">
            {children}
          </h3>
        ),
        p: ({ children }) =>
          // A paragraph holding only one of these tokens is replaced by an interactive embed.
          children === "{{benchmarks}}" ? (
            <div className="dc dc-proof dc-embed">
              <BenchmarkExplorer />
            </div>
          ) : children === "{{cache-curve}}" ? (
            <CacheCurve />
          ) : (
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
        pre: ({ children, node }) => {
          // A fence opened as ```collapsed <summary> renders closed, under its summary.
          const code = node?.children[0];
          const collapsed =
            code?.type === "element" &&
            (code.properties.className as string[] | undefined)?.includes("language-collapsed");
          const summary = collapsed ? (code.data as { meta?: string } | undefined)?.meta : undefined;
          if (!collapsed) {
            return (
              <pre className="mt-5 overflow-x-auto border border-border bg-card p-4 text-xs leading-6 text-foreground/90 [&_code]:border-0 [&_code]:p-0">
                {children}
              </pre>
            );
          }
          return (
            <details className="blog-collapsed mt-5 border border-border bg-card">
              <summary className="cursor-pointer px-4 py-3 text-base text-foreground">
                {summary ?? "Show"}
              </summary>
              <pre className="overflow-x-auto border-t border-border p-4 text-xs leading-6 text-foreground/90 [&_code]:border-0 [&_code]:p-0">
                {children}
              </pre>
            </details>
          );
        },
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
