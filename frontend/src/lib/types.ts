export type Role = "user" | "admin";

export type User = {
  id: string;
  email: string;
  name: string | null;
  role: Role;
  is_active: boolean;
  credits: number;
  created_at: string;
  last_login_at: string | null;
};

export type Plan = { name: string; price_minor: number; currency: string; credits: number }; // price in paise/cents

export type Usage = {
  credits: number | null; // null = unlimited (admin)
  runs_total: number;
  free_runs: number;
  billing_enabled: boolean;
  plan: Plan;
};

export type RunStatus = "queued" | "running" | "succeeded" | "failed" | "needs_input";

export type RunSummary = {
  id: string;
  query: string;
  status: RunStatus;
  ticker: string | null;
  company_name: string | null;
  cost_usd: number;
  tokens: number;
  elapsed_s: number | null;
  created_at: string;
  finished_at: string | null;
  user_email?: string | null;
};

export type Source = {
  id: string;
  kind: "sec_filing" | "sec_facts" | "market" | "news";
  title: string;
  url: string;
  publisher: string | null;
  published: string | null;
  about: string | null;
};

export type Candidate = { cik: number; ticker: string; name: string };

export type RunDetail = RunSummary & {
  brief_md: string | null;
  error: string | null;
  result: {
    sources?: Source[];
    errors?: string[];
    candidates?: Candidate[];
    peers?: string[];
  } | null;
};

export type AdminUserRow = User & { runs_total: number; runs_today: number; cost_usd_total: number };

export type Stats = {
  users: number;
  runs_total: number;
  cost_usd_total: number;
  runs_today: number;
  cost_usd_today: number;
  runs_by_status: Record<string, number>;
};

/** Events streamed from GET /runs/{id}/events */
export type RunEvent =
  | { type: "status"; status: RunStatus; error?: string | null }
  | { type: "node_start" | "node_end"; node: string; t: number }
  | { type: "section_start"; section: string; t: number }
  | { type: "token"; section: string; text: string };
