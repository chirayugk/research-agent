"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState, type FormEvent } from "react";

import { Alert, Button, Card, Input, Label, Logo } from "@/components/ui";
import { postJson } from "@/lib/api";
import { safeNext } from "@/lib/safe-next";

const ERRORS: Record<string, string> = {
  google_unavailable: "Google sign-in isn't available right now. Please try again shortly.",
};

/**
 * Sign-in and sign-up both go through Google: one verified Gmail account = one user,
 * so the free brief can't be claimed again with throwaway emails. The password form is
 * only for admin accounts created from the CLI.
 */
export function AuthForm({ mode }: { mode: "login" | "register" }) {
  const router = useRouter();
  const params = useSearchParams();
  const next = safeNext(params.get("next"));
  const urlError = params.get("error");
  const [error, setError] = useState<string | null>(urlError ? (ERRORS[urlError] ?? urlError) : null);
  const [loading, setLoading] = useState(false);
  const isLogin = mode === "login";

  async function onPasswordSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setError(null);
    const form = new FormData(e.currentTarget);
    setLoading(true);
    try {
      await postJson("/api/auth/login", {
        email: String(form.get("email") ?? "").trim(),
        password: String(form.get("password") ?? ""),
      });
      router.replace(next);
      router.refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong");
      setLoading(false);
    }
  }

  return (
    <div className="flex flex-1 flex-col items-center justify-center px-4 py-12">
      <Link href="/" className="mb-8">
        <Logo />
      </Link>
      <Card className="w-full max-w-sm p-8">
        <h1 className="text-xl font-semibold text-slate-900">
          {isLogin ? "Sign in" : "Create your account"}
        </h1>
        <p className="mt-1 text-sm text-slate-500">
          {isLogin
            ? "Welcome back."
            : "Your first company brief is free. No card needed."}
        </p>

        {/* A plain link: the route handler redirects to Google, so this must be a full navigation. */}
        <a
          href={`/api/auth/google/start?next=${encodeURIComponent(next)}`}
          className="mt-6 flex w-full items-center justify-center gap-3 rounded-lg bg-white px-4 py-2.5 text-sm font-medium text-slate-700 shadow-sm ring-1 ring-slate-300 ring-inset hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
        >
          <GoogleIcon />
          {isLogin ? "Continue with Google" : "Sign up with Google"}
        </a>
        <p className="mt-3 text-center text-xs text-slate-500">
          Use your Gmail account. One free brief per account.
        </p>

        {error && (
          <div className="mt-4">
            <Alert>{error}</Alert>
          </div>
        )}

        {isLogin && (
          <details className="group mt-6 border-t border-slate-200 pt-4">
            <summary className="cursor-pointer text-xs font-medium text-slate-500 select-none hover:text-slate-700">
              Admin sign-in with password
            </summary>
            <form onSubmit={onPasswordSubmit} className="mt-4 space-y-4">
              <div>
                <Label htmlFor="email">Email</Label>
                <Input id="email" name="email" type="email" autoComplete="email" required />
              </div>
              <div>
                <Label htmlFor="password">Password</Label>
                <Input
                  id="password"
                  name="password"
                  type="password"
                  autoComplete="current-password"
                  maxLength={128}
                  required
                />
              </div>
              <Button type="submit" variant="secondary" className="w-full" loading={loading}>
                Sign in
              </Button>
            </form>
          </details>
        )}
      </Card>
      <p className="mt-6 text-sm text-slate-600">
        {isLogin ? "New here? " : "Already have an account? "}
        <Link
          href={isLogin ? "/register" : "/login"}
          className="font-medium text-indigo-600 hover:text-indigo-500"
        >
          {isLogin ? "Create an account" : "Sign in"}
        </Link>
      </p>
    </div>
  );
}

function GoogleIcon() {
  return (
    <svg viewBox="0 0 48 48" className="size-5" aria-hidden>
      <path fill="#EA4335" d="M24 9.5c3.5 0 6.6 1.2 9.1 3.6l6.8-6.8C35.8 2.4 30.3 0 24 0 14.6 0 6.6 5.4 2.7 13.3l7.9 6.1C12.5 13.6 17.8 9.5 24 9.5z" />
      <path fill="#4285F4" d="M46.1 24.5c0-1.6-.1-3.1-.4-4.5H24v9h12.4c-.5 2.9-2.2 5.3-4.6 6.9l7.4 5.7c4.3-4 6.9-9.9 6.9-17.1z" />
      <path fill="#FBBC05" d="M10.6 28.6c-.5-1.4-.8-3-.8-4.6s.3-3.2.8-4.6l-7.9-6.1C1 16.6 0 20.2 0 24s1 7.4 2.7 10.7l7.9-6.1z" />
      <path fill="#34A853" d="M24 48c6.5 0 11.9-2.1 15.9-5.8l-7.4-5.7c-2.1 1.4-4.8 2.2-8.5 2.2-6.2 0-11.5-4.1-13.4-9.9l-7.9 6.1C6.6 42.6 14.6 48 24 48z" />
    </svg>
  );
}
