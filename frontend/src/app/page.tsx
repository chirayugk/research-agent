import Link from "next/link";

import { Logo } from "@/components/ui";

const FEATURES = [
  {
    title: "Every number is sourced",
    body: "Financials come from SEC XBRL filings and are computed in code. The model never does arithmetic. Each figure links to its source.",
  },
  {
    title: "Peers and valuation",
    body: "P/E and EV/Revenue against three same-industry peers, computed from current prices and reported fundamentals.",
  },
  {
    title: "Watch it work",
    body: "See each research step live, from SEC filings to news and peers, while the brief is being written.",
  },
];

export default function Landing() {
  return (
    <div className="flex min-h-full flex-1 flex-col bg-white">
      <header className="mx-auto flex w-full max-w-6xl items-center justify-between px-6 py-5">
        <Logo />
        <nav className="flex items-center gap-2 text-sm">
          <Link href="/login" className="rounded-lg px-3 py-2 font-medium text-slate-700 hover:bg-slate-100">
            Sign in
          </Link>
          <Link
            href="/register"
            className="rounded-lg bg-indigo-600 px-3 py-2 font-medium text-white shadow-sm hover:bg-indigo-500"
          >
            Try it free
          </Link>
        </nav>
      </header>

      <main className="mx-auto w-full max-w-6xl flex-1 px-6">
        <section className="py-20 text-center sm:py-28">
          <p className="text-sm font-semibold tracking-wide text-indigo-600 uppercase">
            Company research, cited
          </p>
          <h1 className="mx-auto mt-3 max-w-3xl text-4xl font-semibold tracking-tight text-balance text-slate-900 sm:text-5xl">
            A one-page investment brief on any US company in about a minute.
          </h1>
          <p className="mx-auto mt-5 max-w-2xl text-lg text-pretty text-slate-600">
            Enter a ticker or a company name. The agent reads the latest 10-K, pulls five years of
            financials, compares valuation with peers and summarizes the last 90 days of news. Every
            claim is cited.
          </p>
          <div className="mt-8 flex justify-center gap-3">
            <Link
              href="/register"
              className="rounded-lg bg-indigo-600 px-5 py-2.5 text-sm font-medium text-white shadow-sm hover:bg-indigo-500"
            >
              Get your free brief
            </Link>
            <Link
              href="/login"
              className="rounded-lg px-5 py-2.5 text-sm font-medium text-slate-700 ring-1 ring-slate-300 hover:bg-slate-50"
            >
              Sign in
            </Link>
          </div>
          <p className="mt-4 text-sm text-slate-500">
            Sign in with Google. Your first brief is free, then buy packs of 10 briefs.
          </p>
        </section>

        <section className="grid gap-6 pb-24 sm:grid-cols-3">
          {FEATURES.map((f) => (
            <div key={f.title} className="rounded-xl bg-slate-50 p-6 ring-1 ring-slate-200">
              <h2 className="font-semibold text-slate-900">{f.title}</h2>
              <p className="mt-2 text-sm leading-6 text-slate-600">{f.body}</p>
            </div>
          ))}
        </section>
      </main>

      <footer className="border-t border-slate-200 py-6 text-center text-xs text-slate-500">
        For research and education. Not investment advice. No ratings or price targets.
      </footer>
    </div>
  );
}
