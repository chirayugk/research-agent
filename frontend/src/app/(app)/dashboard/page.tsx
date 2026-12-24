"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState, type FormEvent } from "react";
import useSWR, { type KeyedMutator } from "swr";

import { Alert, Button, Card, Input, StatusBadge } from "@/components/ui";
import { UpgradeDialog } from "@/components/upgrade-dialog";
import { ApiError, api, fetcher } from "@/lib/api";
import { duration, usd, when } from "@/lib/format";
import type { RunSummary, Usage } from "@/lib/types";

const EXAMPLES = ["AAPL", "MSFT", "NVDA", "Costco", "JPM"];

export default function DashboardPage() {
  const router = useRouter();
  const [query, setQuery] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const runs = useSWR<RunSummary[]>("/runs", fetcher, {
    // Poll only while something is in progress.
    refreshInterval: (data) =>
      data?.some((r) => r.status === "queued" || r.status === "running") ? 4000 : 0,
  });
  const usage = useSWR<Usage>("/auth/me/usage", fetcher);
  const credits = usage.data?.credits; // null = unlimited (admin), undefined = loading
  const outOfCredits = credits === 0;
  const [upgradeOpen, setUpgradeOpen] = useState(false);

  // Pop the upgrade dialog once per browser session after the free brief is used up.
  const autoShown = useRef(false);
  useEffect(() => {
    if (!outOfCredits || autoShown.current || sessionStorage.getItem("ra_upgrade_seen")) return;
    autoShown.current = true;
    sessionStorage.setItem("ra_upgrade_seen", "1");
    const t = setTimeout(() => setUpgradeOpen(true), 400);
    return () => clearTimeout(t);
  }, [outOfCredits]);

  async function start(q: string) {
    setError(null);
    if (outOfCredits) {
      setUpgradeOpen(true);
      return;
    }
    setSubmitting(true);
    try {
      const run = await api<RunSummary>("/runs", { method: "POST", body: JSON.stringify({ query: q }) });
      router.push(`/briefs/${run.id}`);
    } catch (e) {
      setSubmitting(false);
      if (e instanceof ApiError && e.status === 402) {
        await usage.mutate();
        setUpgradeOpen(true);
        return;
      }
      setError(e instanceof Error ? e.message : "Could not start research");
    }
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (query.trim()) void start(query.trim());
  }

  async function remove(id: string) {
    if (!confirm("Delete this brief? This can't be undone.")) return;
    try {
      await api(`/runs/${id}`, { method: "DELETE" });
      await runs.mutate();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not delete");
    }
  }

  return (
    <div className="space-y-8">
      <Suspense>
        <CheckoutReturn mutateUsage={usage.mutate} />
      </Suspense>
      {usage.data && (
        <UpgradeDialog
          open={upgradeOpen}
          onClose={() => setUpgradeOpen(false)}
          plan={usage.data.plan}
          billingEnabled={usage.data.billing_enabled}
          usedFree={usage.data.runs_total <= usage.data.free_runs}
        />
      )}
      <Card className="p-6 sm:p-8">
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900">Research a company</h1>
        <p className="mt-1 text-sm text-slate-600">
          US-listed companies only. Enter a ticker (most precise) or a company name.
        </p>
        <form onSubmit={onSubmit} className="mt-5 flex flex-col gap-3 sm:flex-row">
          <label htmlFor="query" className="sr-only">
            Ticker or company name
          </label>
          <Input
            id="query"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="e.g. AAPL or Microsoft"
            maxLength={120}
            className="py-2.5 text-base sm:flex-1"
            autoFocus
          />
          <Button type="submit" loading={submitting} disabled={!query.trim()} className="py-2.5">
            Generate brief
          </Button>
        </form>
        <div className="mt-3 flex flex-wrap items-center gap-2 text-sm">
          <span className="text-slate-500">Try:</span>
          {EXAMPLES.map((ex) => (
            <button
              key={ex}
              type="button"
              onClick={() => setQuery(ex)}
              className="rounded-full bg-slate-100 px-3 py-1 text-slate-700 hover:bg-slate-200"
            >
              {ex}
            </button>
          ))}
          {usage.data && (
            <span className="ml-auto flex items-center gap-3 text-slate-500">
              {credits == null
                ? "Unlimited briefs (admin)"
                : credits === 0
                  ? "No briefs left"
                  : `${credits} ${credits === 1 ? "brief" : "briefs"} left${
                      usage.data.runs_total === 0 && credits <= usage.data.free_runs ? " (free)" : ""
                    }`}
              {credits != null && (
                <button
                  type="button"
                  onClick={() => setUpgradeOpen(true)}
                  className="font-medium text-indigo-600 hover:text-indigo-500"
                >
                  Buy more
                </button>
              )}
            </span>
          )}
        </div>
        {error && (
          <div className="mt-4">
            <Alert>{error}</Alert>
          </div>
        )}
        {outOfCredits && (
          <div className="mt-4">
            <Alert tone="warning">
              You&apos;ve used your briefs.{" "}
              <button type="button" onClick={() => setUpgradeOpen(true)} className="font-medium underline">
                Get {usage.data?.plan.credits} more
              </button>{" "}
              to keep researching.
            </Alert>
          </div>
        )}
      </Card>

      <section>
        <h2 className="mb-3 text-sm font-semibold text-slate-900">Your briefs</h2>
        <Card className="overflow-hidden">
          {runs.isLoading ? (
            <p className="p-6 text-sm text-slate-500">Loading…</p>
          ) : runs.error ? (
            <div className="p-6">
              <Alert>Could not load your briefs.</Alert>
            </div>
          ) : !runs.data?.length ? (
            <p className="p-10 text-center text-sm text-slate-500">
              No briefs yet. Your research history will appear here.
            </p>
          ) : (
            <table className="w-full text-sm">
              <thead className="bg-slate-50 text-left text-xs font-medium text-slate-500 uppercase">
                <tr>
                  <th className="px-4 py-3">Company</th>
                  <th className="px-4 py-3">Status</th>
                  <th className="hidden px-4 py-3 text-right sm:table-cell">Time</th>
                  <th className="hidden px-4 py-3 text-right sm:table-cell">Cost</th>
                  <th className="px-4 py-3 text-right">Created</th>
                  <th className="px-2 py-3" />
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {runs.data.map((r) => (
                  <tr key={r.id} className="hover:bg-slate-50">
                    <td className="px-4 py-3">
                      <Link href={`/briefs/${r.id}`} className="font-medium text-slate-900 hover:text-indigo-600">
                        {r.company_name ?? r.query}
                      </Link>
                      {r.ticker && <span className="ml-2 font-mono text-xs text-slate-500">{r.ticker}</span>}
                    </td>
                    <td className="px-4 py-3">
                      <StatusBadge status={r.status} />
                    </td>
                    <td className="hidden px-4 py-3 text-right text-slate-600 tabular-nums sm:table-cell">
                      {duration(r.elapsed_s)}
                    </td>
                    <td className="hidden px-4 py-3 text-right text-slate-600 tabular-nums sm:table-cell">
                      {usd(r.cost_usd)}
                    </td>
                    <td className="px-4 py-3 text-right text-slate-500">{when(r.created_at)}</td>
                    <td className="px-2 py-3 text-right">
                      {r.status !== "queued" && r.status !== "running" && (
                        <Button variant="danger" className="px-2 py-1 text-xs" onClick={() => remove(r.id)}>
                          Delete
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      </section>
    </div>
  );
}

/** Back from Razorpay: confirm the payment (idempotent) and refresh the balance. */
function CheckoutReturn({ mutateUsage }: { mutateUsage: KeyedMutator<Usage> }) {
  const params = useSearchParams();
  const router = useRouter();
  const outcome = params.get("checkout");
  const linkId = params.get("razorpay_payment_link_id"); // appended by Razorpay
  const linkStatus = params.get("razorpay_payment_link_status");
  const [message, setMessage] = useState<{ tone: "info" | "error" | "warning"; text: string } | null>(null);
  const handled = useRef(false);

  useEffect(() => {
    if (!outcome || handled.current) return;
    handled.current = true;
    void (async () => {
      if (outcome === "success" && linkId && linkStatus !== "paid") {
        setMessage({ tone: "warning", text: "The payment wasn't completed. You haven't been charged." });
      } else if (outcome === "success" && linkId) {
        try {
          const r = await api<{ credits: number; added: number }>("/billing/confirm", {
            method: "POST",
            body: JSON.stringify({ payment_link_id: linkId }),
          });
          await mutateUsage();
          setMessage({ tone: "info", text: `Payment received. You now have ${r.credits} briefs.` });
        } catch (e) {
          setMessage({
            tone: "error",
            text: e instanceof Error ? e.message : "We couldn't confirm the payment yet. Refresh in a minute.",
          });
        }
      } else if (outcome === "cancelled") {
        setMessage({ tone: "warning", text: "Checkout cancelled. You haven't been charged." });
      }
      router.replace("/dashboard"); // drop the query so a refresh doesn't repeat this
    })();
  }, [outcome, linkId, linkStatus, mutateUsage, router]);

  return message ? <Alert tone={message.tone}>{message.text}</Alert> : null;
}
