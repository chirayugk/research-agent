"use client";

import Link from "next/link";
import { useState } from "react";
import useSWR from "swr";

import { useMe } from "@/components/app-shell";
import { Alert, Card, StatusBadge, cx } from "@/components/ui";
import { ApiError, api, fetcher } from "@/lib/api";
import { usd, when } from "@/lib/format";
import type { AdminUserRow, RunSummary, Stats } from "@/lib/types";

export default function AdminPage() {
  const { data: me } = useMe();
  const stats = useSWR<Stats>("/admin/stats", fetcher);
  const users = useSWR<AdminUserRow[]>("/admin/users", fetcher);
  const runs = useSWR<RunSummary[]>("/admin/runs?limit=50", fetcher);
  const [error, setError] = useState<string | null>(null);

  // The UI hides admin from non-admins, but the API is what actually enforces it (403).
  if (stats.error instanceof ApiError && stats.error.status === 403) {
    return <Alert>You need the admin role to view this page.</Alert>;
  }

  async function update(id: string, patch: Record<string, unknown>) {
    setError(null);
    try {
      await api(`/admin/users/${id}`, { method: "PATCH", body: JSON.stringify(patch) });
      await Promise.all([users.mutate(), stats.mutate()]);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Update failed");
    }
  }

  const s = stats.data;
  return (
    <div className="space-y-8">
      <h1 className="text-2xl font-semibold tracking-tight text-slate-900">Admin</h1>

      <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
        <Stat label="Users" value={s?.users} />
        <Stat label="Briefs today" value={s?.runs_today} />
        <Stat label="LLM spend today" value={s ? usd(s.cost_usd_today) : undefined} />
        <Stat label="LLM spend, all time" value={s ? usd(s.cost_usd_total) : undefined} />
      </div>

      {error && <Alert>{error}</Alert>}

      <section>
        <h2 className="mb-3 text-sm font-semibold text-slate-900">Users</h2>
        <Card className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-left text-xs font-medium text-slate-500 uppercase">
              <tr>
                <th className="px-4 py-3">User</th>
                <th className="px-4 py-3">Role</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Briefs left</th>
                <th className="px-4 py-3 text-right">Briefs (today / total)</th>
                <th className="px-4 py-3 text-right">Spend</th>
                <th className="px-4 py-3 text-right">Last sign-in</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {users.data?.map((u) => {
                const self = u.id === me?.id;
                return (
                  <tr key={u.id} className={cx(!u.is_active && "bg-slate-50 text-slate-400")}>
                    <td className="px-4 py-3">
                      <div className="font-medium text-slate-900">{u.name || u.email}</div>
                      {u.name && <div className="text-xs text-slate-500">{u.email}</div>}
                    </td>
                    <td className="px-4 py-3">
                      <select
                        value={u.role}
                        disabled={self}
                        onChange={(e) => update(u.id, { role: e.target.value })}
                        className="rounded-md border-0 bg-white py-1 pr-7 pl-2 text-sm ring-1 ring-slate-300 disabled:opacity-60"
                        aria-label={`Role for ${u.email}`}
                      >
                        <option value="user">User</option>
                        <option value="admin">Admin</option>
                      </select>
                    </td>
                    <td className="px-4 py-3">
                      <button
                        disabled={self}
                        onClick={() => update(u.id, { is_active: !u.is_active })}
                        className={cx(
                          "rounded-full px-2.5 py-0.5 text-xs font-medium disabled:opacity-60",
                          u.is_active ? "bg-emerald-50 text-emerald-700" : "bg-slate-200 text-slate-600",
                        )}
                        title={self ? "You can't disable yourself" : u.is_active ? "Click to disable" : "Click to enable"}
                      >
                        {u.is_active ? "Active" : "Disabled"}
                      </button>
                    </td>
                    <td className="px-4 py-3">
                      {u.role === "admin" ? (
                        <span className="text-xs text-slate-500">Unlimited</span>
                      ) : (
                        <CreditsInput credits={u.credits} onAdd={(n) => update(u.id, { add_credits: n })} />
                      )}
                    </td>
                    <td className="px-4 py-3 text-right tabular-nums">
                      {u.runs_today} / {u.runs_total}
                    </td>
                    <td className="px-4 py-3 text-right tabular-nums">{usd(u.cost_usd_total)}</td>
                    <td className="px-4 py-3 text-right text-slate-500">
                      {u.last_login_at ? when(u.last_login_at) : "Never"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </Card>
      </section>

      <section>
        <h2 className="mb-3 text-sm font-semibold text-slate-900">Recent briefs, all users</h2>
        <Card className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-left text-xs font-medium text-slate-500 uppercase">
              <tr>
                <th className="px-4 py-3">Company</th>
                <th className="px-4 py-3">User</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3 text-right">Cost</th>
                <th className="px-4 py-3 text-right">Created</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {runs.data?.map((r) => (
                <tr key={r.id}>
                  <td className="px-4 py-3">
                    <Link href={`/briefs/${r.id}`} className="font-medium text-slate-900 hover:text-indigo-600">
                      {r.company_name ?? r.query}
                    </Link>
                  </td>
                  <td className="px-4 py-3 text-slate-600">{r.user_email}</td>
                  <td className="px-4 py-3">
                    <StatusBadge status={r.status} />
                  </td>
                  <td className="px-4 py-3 text-right tabular-nums">{usd(r.cost_usd)}</td>
                  <td className="px-4 py-3 text-right text-slate-500">{when(r.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      </section>
    </div>
  );
}

function Stat({ label, value }: { label: string; value: string | number | undefined }) {
  return (
    <Card className="p-4">
      <p className="text-xs text-slate-500">{label}</p>
      <p className="mt-1 text-2xl font-semibold text-slate-900 tabular-nums">{value ?? "—"}</p>
    </Card>
  );
}

/** Shows the balance; admins can add (or, with a negative number, remove) briefs. */
function CreditsInput({ credits, onAdd }: { credits: number; onAdd: (n: number) => void }) {
  const [draft, setDraft] = useState("");
  const n = Math.trunc(Number(draft));
  const valid = draft.trim() !== "" && Number.isFinite(n) && n !== 0 && Math.abs(n) <= 1000;
  return (
    <form
      className="flex items-center gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (!valid) return;
        onAdd(n);
        setDraft("");
      }}
    >
      <span className="w-8 tabular-nums">{credits}</span>
      <input
        type="number"
        min={-1000}
        max={1000}
        value={draft}
        placeholder="+/-"
        onChange={(e) => setDraft(e.target.value)}
        className="w-16 rounded-md border-0 px-2 py-1 text-sm ring-1 ring-slate-300"
        aria-label="Add briefs"
      />
      {valid && <button className="text-xs font-medium text-indigo-600">{n > 0 ? "Add" : "Remove"}</button>}
    </form>
  );
}
