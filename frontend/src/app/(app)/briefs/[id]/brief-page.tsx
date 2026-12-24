"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useState } from "react";
import useSWR from "swr";

import { BriefView, Meta } from "@/components/brief-view";
import { LiveProgress } from "@/components/live-progress";
import { Alert, Button, Card, StatusBadge } from "@/components/ui";
import { ApiError, api, fetcher } from "@/lib/api";
import { duration, usd, when } from "@/lib/format";
import type { RunDetail, RunSummary } from "@/lib/types";

export function BriefPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { data: run, error, mutate } = useSWR<RunDetail>(`/runs/${id}`, fetcher);
  const [startError, setStartError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [copied, setCopied] = useState(false);
  const refresh = useCallback(() => void mutate(), [mutate]);

  async function start(query: string) {
    setStartError(null);
    setStarting(true);
    try {
      const r = await api<RunSummary>("/runs", { method: "POST", body: JSON.stringify({ query }) });
      router.push(`/briefs/${r.id}`);
    } catch (e) {
      setStartError(e instanceof Error ? e.message : "Could not start research");
      setStarting(false);
    }
  }

  if (error) {
    return (
      <div className="space-y-4">
        <Alert>{error instanceof ApiError && error.status === 404 ? "This brief doesn't exist or you don't have access to it." : "Could not load this brief."}</Alert>
        <Link href="/dashboard" className="text-sm font-medium text-indigo-600">
          ← Back to your briefs
        </Link>
      </div>
    );
  }
  if (!run) return <p className="text-sm text-slate-500">Loading…</p>;

  const inProgress = run.status === "queued" || run.status === "running";
  const title = run.company_name ? `${run.company_name} (${run.ticker})` : run.query;

  function download() {
    if (!run?.brief_md) return;
    const url = URL.createObjectURL(new Blob([run.brief_md], { type: "text/markdown" }));
    const a = Object.assign(document.createElement("a"), {
      href: url,
      download: `${run.ticker ?? "brief"}_${run.created_at.slice(0, 10)}.md`,
    });
    a.click();
    URL.revokeObjectURL(url);
  }

  async function copy() {
    if (!run?.brief_md) return;
    await navigator.clipboard.writeText(run.brief_md);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  }

  return (
    <div className="space-y-6">
      <div>
        <Link href="/dashboard" className="text-sm font-medium text-slate-500 hover:text-slate-800">
          ← Your briefs
        </Link>
        <div className="mt-2 flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="flex items-center gap-3">
              <h1 className="text-2xl font-semibold tracking-tight text-slate-900">{title}</h1>
              <StatusBadge status={run.status} />
            </div>
            <p className="mt-1 text-sm text-slate-500">
              Requested {when(run.created_at)} for “{run.query}”
              {run.result?.peers?.length ? ` · Peers: ${run.result.peers.join(", ")}` : ""}
            </p>
          </div>
          {run.status === "succeeded" && (
            <div className="flex gap-2">
              <Button variant="secondary" onClick={copy}>
                {copied ? "Copied" : "Copy markdown"}
              </Button>
              <Button variant="secondary" onClick={download}>
                Download .md
              </Button>
              <Button variant="secondary" onClick={() => start(run.ticker ?? run.query)} loading={starting}>
                Refresh brief
              </Button>
            </div>
          )}
        </div>
        {!inProgress && (
          <dl className="mt-4 flex flex-wrap gap-x-8 gap-y-2">
            <Meta label="Time">{duration(run.elapsed_s)}</Meta>
            <Meta label="LLM cost">{usd(run.cost_usd)}</Meta>
            <Meta label="Tokens">{run.tokens.toLocaleString()}</Meta>
            <Meta label="Sources">{run.result?.sources?.length ?? 0}</Meta>
          </dl>
        )}
      </div>

      {startError && <Alert>{startError}</Alert>}

      {inProgress && <LiveProgress runId={run.id} startedAt={run.created_at} onFinished={refresh} />}

      {run.status === "succeeded" && run.brief_md && (
        <BriefView markdown={run.brief_md} sources={run.result?.sources ?? []} />
      )}

      {run.status === "needs_input" && (
        <Card className="p-6">
          <h2 className="font-semibold text-slate-900">Which company did you mean?</h2>
          <p className="mt-1 text-sm text-slate-600">
            “{run.query}” matches several companies. Pick one to start the research.
          </p>
          <div className="mt-4 grid gap-2 sm:grid-cols-2">
            {run.result?.candidates?.map((c) => (
              <button
                key={c.cik}
                onClick={() => start(c.ticker)}
                disabled={starting}
                className="flex items-center justify-between rounded-lg px-4 py-3 text-left text-sm ring-1 ring-slate-200 hover:bg-slate-50 hover:ring-indigo-300 disabled:opacity-60"
              >
                <span className="font-medium text-slate-900">{c.name}</span>
                <span className="font-mono text-xs text-slate-500">{c.ticker}</span>
              </button>
            ))}
          </div>
        </Card>
      )}

      {run.status === "failed" && (
        <Card className="space-y-4 p-6">
          <Alert>{run.error ?? "The research failed."}</Alert>
          <Button onClick={() => start(run.query)} loading={starting}>
            Try again
          </Button>
        </Card>
      )}
    </div>
  );
}
