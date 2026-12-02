export type PlatformRole = "OWNER" | "ADMIN" | "NONE";
export interface CustomerUsageMetric {
  used: number | null;
  limit: number | null;
  unlimited: boolean;
}

export interface PlatformCustomer {
  account_id: string;
  name: string | null;
  status: string | null;
  created_at: string | null;
  setup_status: string | null;
  onboarding_status: string | null;
  owner: { name: string | null; email: string | null } | null;
  active_users: number;
  can_revoke: boolean;
  subscription: {
    plan: string | null;
    status: string | null;
    billing_status: string | null;
    paid_until: number | null;
    cancel_at: number | null;
    renews_at: number | null;
    started_at: number | null;
    activation_recorded_at: string | null;
    ai_period: { end: string; projected: boolean } | null;
    ai_usage: Record<string, CustomerUsageMetric>;
    workspace_usage: Record<string, CustomerUsageMetric>;
  } | null;
}

export interface PlatformCustomerPage {
  items: PlatformCustomer[];
  next_cursor: string | null;
  deletion_ready?: boolean;
}

export type PromptStatus = "DRAFT" | "ACTIVE" | "INACTIVE";

export interface PromptVersion {
  version: number; system_prompt: string; status: PromptStatus;
  created_by: string; created_at: string; activated_at?: string | null;
}

export interface ResolvedPrompt {
  prompt_key: string; resolved_version: number | "CODE_DEFAULT_V1";
  source: "DATABASE" | "CODE_FALLBACK"; system_prompt: string;
}

export interface PromptDefinition {
  prompt_key: string; name: string; description: string; output_contract: string;
  active_version?: number | null; active: ResolvedPrompt; template_variables?: string[];
}
