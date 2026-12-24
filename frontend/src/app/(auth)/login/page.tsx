import type { Metadata } from "next";
import { Suspense } from "react";

import { AuthForm } from "@/components/auth-form";

export const metadata: Metadata = { title: "Sign in" };

export default function LoginPage() {
  // useSearchParams (for ?next=) reads request data, so it renders behind Suspense.
  return (
    <Suspense>
      <AuthForm mode="login" />
    </Suspense>
  );
}
