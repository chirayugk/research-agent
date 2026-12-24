"use client";

import { useEffect, useReducer, useRef, useState } from "react";

import { Alert, Card, Spinner, cx } from "@/components/ui";
import type { RunEvent, RunStatus } from "@/lib/types";

const STEPS: { key: string; label: string; parallel?: boolean }[] = [
  { key: "resolve_company", label: "Identify the company" },
  { key: "plan", label: "Plan research and choose peers" },
  { key: "fetch_financials", label: "SEC financials and share price", parallel: true },
  { key: "fetch_filings_text", label: "Latest 10-K filing", parallel: true },
  { key: "fetch_news", label: "News from the last 90 days", parallel: true },
  { key: "fetch_peers", label: "Peer fundamentals and prices", parallel: true },
  { key: "analyze", label: "Compute ratios and valuation" },
  { key: "write_brief", label: "Write the brief" },
];

export const SECTION_LABELS: Record<string, string> = {
  snapshot: "Company snapshot",
  developments: "Top developments",
  bull_bear: "Bull case / Bear case",
  risks: "Key risks",
};

type NodeState = "pending" | "running" | "done";
type State = {
  status: RunStatus | null;
  error: string | null;
  nodes: Record<string, NodeState>;
  sections: Record<string, string>;
  order: string[];
  active: string | null;
};

const initial: State = { status: null, error: null, nodes: {}, sections: {}, order: [], active: null };

function reducer(s: State, ev: RunEvent | { type: "reset" }): State {
  switch (ev.type) {
    case "reset":
      return initial;
    case "status":
      return { ...s, status: ev.status, error: ev.error ?? null };
    case "node_start":
      return { ...s, nodes: { ...s.nodes, [ev.node]: "running" } };
    case "node_end":
      return { ...s, nodes: { ...s.nodes, [ev.node]: "done" } };
    case "section_start":
      return {
        ...s,
        active: ev.section,
        order: s.order.includes(ev.section) ? s.order : [...s.order, ev.section],
        sections: { ...s.sections, [ev.section]: s.sections[ev.section] ?? "" },
      };
    case "token":
      return { ...s, sections: { ...s.sections, [ev.section]: (s.sections[ev.section] ?? "") + ev.text } };
  }
}

const TERMINAL: RunStatus[] = ["succeeded", "failed", "needs_input"];
const EVENT_TYPES = ["status", "node_start", "node_end", "section_start", "token"] as const;

export function LiveProgress({
  runId,
  startedAt,
  onFinished,
}: {
  runId: string;
  startedAt: string;
  onFinished: () => void;
}) {
  const [state, dispatch] = useReducer(reducer, initial);
  const [lost, setLost] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const finished = useRef(onFinished);
  useEffect(() => {
    finished.current = onFinished;
  }, [onFinished]);

  useEffect(() => {
    const es = new EventSource(`/api/backend/runs/${runId}/events`);
    // The server replays all events on (re)connect, so start from a clean slate each time.
    es.onopen = () => {
      setLost(false);
      dispatch({ type: "reset" });
    };
    for (const t of EVENT_TYPES) {
      es.addEventListener(t, (msg) => {
        const ev = JSON.parse((msg as MessageEvent<string>).data) as RunEvent;
        dispatch(ev);
        if (ev.type === "status" && TERMINAL.includes(ev.status)) {
          es.close();
          finished.current();
        }
      });
    }
    es.onerror = () => {
      if (es.readyState === EventSource.CLOSED) setLost(true);
    };
    return () => es.close();
  }, [runId]);

  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);

  const elapsed = Math.max(0, Math.round((now - new Date(startedAt).getTime()) / 1000));
  const streamRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    streamRef.current?.scrollTo({ top: streamRef.current.scrollHeight });
  }, [state.sections]);

  return (
    <div className="grid gap-6 lg:grid-cols-[320px_1fr]">
      <Card className="h-fit p-5">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-semibold text-slate-900">Research progress</h2>
          <span className="text-xs text-slate-500 tabular-nums">{elapsed}s</span>
        </div>
        {state.status === "queued" && (
          <p className="mt-3 text-xs text-slate-500">Waiting for a free research slot…</p>
        )}
        <ol className="mt-4 space-y-1">
          {STEPS.map((step, i) => {
            const st = state.nodes[step.key] ?? "pending";
            const groupStart = step.parallel && !STEPS[i - 1]?.parallel;
            return (
              <li key={step.key}>
                {groupStart && (
                  <p className="mt-2 mb-1 text-[11px] font-medium tracking-wide text-slate-400 uppercase">
                    In parallel
                  </p>
                )}
                <div className={cx("flex items-center gap-3 rounded-md px-2 py-1.5 text-sm", step.parallel && "ml-3")}>
                  <StepIcon state={st} />
                  <span className={cx(st === "pending" ? "text-slate-400" : "text-slate-800", st === "running" && "font-medium")}>
                    {step.label}
                  </span>
                </div>
              </li>
            );
          })}
        </ol>
        {lost && (
          <div className="mt-4">
            <Alert tone="warning">Live connection lost. Refresh the page to reconnect.</Alert>
          </div>
        )}
      </Card>

      <Card className="flex min-h-[420px] flex-col p-0">
        <div className="border-b border-slate-100 px-5 py-3 text-sm font-semibold text-slate-900">
          {state.active ? `Writing: ${SECTION_LABELS[state.active] ?? state.active}` : "Live output"}
        </div>
        <div ref={streamRef} className="max-h-[60vh] flex-1 space-y-6 overflow-y-auto px-5 py-4">
          {state.order.length === 0 ? (
            <div className="flex h-full flex-col items-center justify-center gap-3 py-16 text-sm text-slate-500">
              <Spinner className="size-6 text-indigo-600" />
              Gathering filings, financials and news. The writing will stream here.
            </div>
          ) : (
            state.order.map((sec) => (
              <section key={sec}>
                <h3 className="mb-1 text-xs font-semibold tracking-wide text-slate-500 uppercase">
                  {SECTION_LABELS[sec] ?? sec}
                </h3>
                <p className="font-mono text-[13px] leading-6 whitespace-pre-wrap text-slate-700">
                  {state.sections[sec]}
                  {state.active === sec && <span className="ml-0.5 inline-block h-4 w-1.5 animate-pulse bg-indigo-500 align-middle" />}
                </p>
              </section>
            ))
          )}
        </div>
      </Card>
    </div>
  );
}

function StepIcon({ state }: { state: NodeState }) {
  if (state === "done") {
    return (
      <span className="grid size-5 place-items-center rounded-full bg-emerald-500 text-white">
        <svg viewBox="0 0 20 20" fill="currentColor" className="size-3.5" aria-hidden>
          <path fillRule="evenodd" d="M16.7 5.3a1 1 0 0 1 0 1.4l-8 8a1 1 0 0 1-1.4 0l-4-4a1 1 0 1 1 1.4-1.4L8 12.6l7.3-7.3a1 1 0 0 1 1.4 0Z" clipRule="evenodd" />
        </svg>
      </span>
    );
  }
  if (state === "running") return <Spinner className="size-5 text-indigo-600" />;
  return <span className="size-5 rounded-full ring-2 ring-slate-200 ring-inset" />;
}
