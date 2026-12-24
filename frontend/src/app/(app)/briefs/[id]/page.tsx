import { Suspense } from "react";

import { BriefPage } from "./brief-page";

export default function Page() {
  // The client component reads the route param at request time, so it sits behind Suspense.
  return (
    <Suspense fallback={<p className="text-sm text-slate-500">Loading…</p>}>
      <BriefPage />
    </Suspense>
  );
}
