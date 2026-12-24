"use client";

import { useEffect, useRef, useState } from "react";

import { Alert, Button } from "@/components/ui";
import { api } from "@/lib/api";
import type { Plan } from "@/lib/types";

export function price(plan: Plan): string {
  return new Intl.NumberFormat(undefined, {
    style: "currency",
    currency: plan.currency.toUpperCase(),
    minimumFractionDigits: plan.price_minor % 100 ? 2 : 0,
    maximumFractionDigits: 2,
  }).format(plan.price_minor / 100);
}

/** Shown once the free brief is used: offers the credit pack via Razorpay. */
export function UpgradeDialog({
  open,
  onClose,
  plan,
  billingEnabled,
  usedFree,
}: {
  open: boolean;
  onClose: () => void;
  plan: Plan;
  billingEnabled: boolean;
  usedFree: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // A native modal <dialog> gives focus trapping, Escape-to-close and inert background.
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);

  async function buy() {
    setError(null);
    setLoading(true);
    try {
      const { url } = await api<{ url: string }>("/billing/checkout", { method: "POST" });
      window.location.assign(url); // Razorpay-hosted payment page
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not start checkout");
      setLoading(false);
    }
  }

  const perBrief = price({ ...plan, price_minor: Math.round(plan.price_minor / plan.credits) });

  return (
    <dialog
      ref={ref}
      onClose={onClose}
      onClick={(e) => e.target === ref.current && onClose()} // click on the backdrop
      aria-labelledby="upgrade-title"
      className="m-auto w-full max-w-md rounded-2xl bg-white p-0 shadow-xl ring-1 ring-slate-200 backdrop:bg-slate-900/50 backdrop:backdrop-blur-sm"
    >
      <div className="p-6 sm:p-8">
        <p className="text-xs font-semibold tracking-wide text-indigo-600 uppercase">
          {usedFree ? "Free brief used" : "Out of briefs"}
        </p>
        <h2 id="upgrade-title" className="mt-1 text-xl font-semibold text-slate-900">
          Keep researching
        </h2>
        <p className="mt-2 text-sm text-slate-600">
          {usedFree
            ? "You've used your free company brief. Get a pack to research more companies."
            : "You've used all your briefs. Top up to research more companies."}
        </p>

        <div className="mt-6 rounded-xl p-5 ring-2 ring-indigo-600">
          <div className="flex items-baseline justify-between">
            <span className="font-semibold text-slate-900">{plan.name}</span>
            <span className="text-2xl font-semibold text-slate-900 tabular-nums">{price(plan)}</span>
          </div>
          <ul className="mt-3 space-y-1.5 text-sm text-slate-600">
            <li>✓ {plan.credits} company briefs</li>
            <li>✓ About {perBrief} per brief, never expires</li>
            <li>✓ Failed runs don&apos;t use a brief</li>
            <li>✓ One-time payment, no subscription</li>
          </ul>
        </div>

        {error && (
          <div className="mt-4">
            <Alert>{error}</Alert>
          </div>
        )}
        {!billingEnabled && (
          <div className="mt-4">
            <Alert tone="warning">Payments aren&apos;t set up yet. Please check back soon.</Alert>
          </div>
        )}

        <div className="mt-6 flex flex-col-reverse gap-3 sm:flex-row sm:justify-end">
          <Button variant="secondary" onClick={onClose}>
            Not now
          </Button>
          <Button onClick={buy} loading={loading} disabled={!billingEnabled} autoFocus>
            Buy {plan.credits} briefs for {price(plan)}
          </Button>
        </div>
        <p className="mt-4 text-center text-xs text-slate-500">
          Pay with UPI, card or netbanking. Secure payment by Razorpay.
        </p>
      </div>
    </dialog>
  );
}
