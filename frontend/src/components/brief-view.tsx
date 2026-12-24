"use client";

import { useMemo, type ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

import { Card } from "@/components/ui";
import type { Source } from "@/lib/types";

const KIND_LABEL: Record<Source["kind"], string> = {
  sec_filing: "SEC filing",
  sec_facts: "SEC data",
  market: "Market data",
  news: "News",
};

/** Prepare the agent's markdown for display: sources render separately as linked cards. */
function prepare(md: string): string {
  return md
    .replace(/^# .*\n+/, "") // title is shown in the page header
    .replace(/\n## 7\. Sources[\s\S]*$/, "\n")
    .replace(/\[(S\d+)\](?!\()/g, "[$1](#src-$1)"); // [S3] -> link to the source card
}

function jumpTo(id: string) {
  const el = document.getElementById(id);
  if (!el) return;
  el.scrollIntoView({ behavior: "smooth", block: "center" });
  el.classList.remove("source-flash");
  void el.offsetWidth; // restart the animation
  el.classList.add("source-flash");
}

export function BriefView({ markdown, sources }: { markdown: string; sources: Source[] }) {
  const byId = useMemo(() => new Map(sources.map((s) => [s.id, s])), [sources]);
  const content = useMemo(() => prepare(markdown), [markdown]);

  const components: Components = {
    a({ href, children }) {
      if (href?.startsWith("#src-")) {
        const sid = href.slice(5);
        const src = byId.get(sid);
        return (
          <a
            href={href}
            className="cite"
            title={src ? `${src.title}${src.publisher ? ` (${src.publisher})` : ""}` : "Unknown source"}
            onClick={(e) => {
              e.preventDefault();
              jumpTo(`src-${sid}`);
            }}
          >
            {children}
          </a>
        );
      }
      return (
        <a href={href} target="_blank" rel="noopener noreferrer">
          {children}
        </a>
      );
    },
    table({ children }) {
      return (
        <div className="not-prose my-4 overflow-x-auto rounded-lg ring-1 ring-slate-200">
          <table className="w-full text-sm [&_td]:border-t [&_td]:border-slate-100 [&_td]:px-3 [&_td]:py-2 [&_td]:tabular-nums [&_th]:bg-slate-50 [&_th]:px-3 [&_th]:py-2 [&_th]:text-xs [&_th]:font-medium [&_th]:text-slate-600">
            {children}
          </table>
        </div>
      );
    },
    blockquote({ children }) {
      return (
        <div className="not-prose my-4 rounded-lg bg-amber-50 px-4 py-3 text-sm text-amber-900 ring-1 ring-amber-200 [&_p]:m-0">
          {children}
        </div>
      );
    },
  };

  return (
    <div className="grid gap-6 lg:grid-cols-[1fr_320px]">
      <Card className="min-w-0 p-6 sm:p-8">
        <article className="prose prose-slate max-w-none prose-headings:scroll-mt-20 prose-h2:mt-10 prose-h2:border-b prose-h2:border-slate-100 prose-h2:pb-2 prose-h2:text-lg prose-a:text-indigo-600 first:prose-h2:mt-0">
          <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
            {content}
          </ReactMarkdown>
        </article>
      </Card>

      <aside className="lg:sticky lg:top-20 lg:max-h-[calc(100vh-6rem)] lg:overflow-y-auto">
        <Card className="p-5">
          <h2 className="text-sm font-semibold text-slate-900">Sources ({sources.length})</h2>
          <ol className="mt-3 space-y-1">
            {sources.map((s) => (
              <li key={s.id} id={`src-${s.id}`} className="scroll-mt-24 rounded-md p-2 text-sm">
                <div className="flex items-baseline gap-2">
                  <span className="cite shrink-0">{s.id}</span>
                  <a
                    href={s.url.split("#")[0]}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="min-w-0 font-medium break-words text-slate-800 hover:text-indigo-600"
                  >
                    {s.title}
                  </a>
                </div>
                <p className="mt-0.5 pl-9 text-xs text-slate-500">
                  {[KIND_LABEL[s.kind], s.publisher, s.published].filter(Boolean).join(" · ")}
                </p>
              </li>
            ))}
          </ol>
        </Card>
      </aside>
    </div>
  );
}

export function Meta({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-xs text-slate-500">{label}</dt>
      <dd className="text-sm font-medium text-slate-900 tabular-nums">{children}</dd>
    </div>
  );
}
