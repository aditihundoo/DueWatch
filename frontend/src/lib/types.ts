export const OPPORTUNITY_STATUSES = [
  "interested",
  "preparing",
  "submitted",
  "result_awaited",
  "accepted",
  "rejected",
  "closed",
] as const;

export type OpportunityStatus = (typeof OPPORTUNITY_STATUSES)[number];

export const DEADLINE_KINDS = ["opens", "early", "final", "documents", "result"] as const;

export type DeadlineKind = (typeof DEADLINE_KINDS)[number];

export type DeadlineState = "suggested" | "confirmed";

export type TimeDisambiguation = "earlier" | "later";

export interface MeResponse {
  id: string;
  email: string;
  display_name: string | null;
  avatar_url: string | null;
  time_zone: string | null;
  email_reminders_enabled: boolean;
}

export interface Opportunity {
  id: string;
  title: string;
  organisation: string | null;
  type: string | null;
  status: OpportunityStatus;
  tags: string[];
  notes: string | null;
  source_url: string | null;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface Deadline {
  id: string;
  opportunity_id: string;
  kind: DeadlineKind;
  local_year: number | null;
  local_month: number;
  local_day: number;
  local_time: string | null;
  time_zone: string | null;
  utc_instant: string | null;
  state: DeadlineState;
  source_snippet: string | null;
  created_at: string;
  updated_at: string;
  requires_time_zone_confirmation: boolean;
}

export interface DocumentItem {
  id: string;
  opportunity_id: string;
  deadline_id: string | null;
  name: string;
  required: boolean;
  is_complete: boolean;
  sort_order: number;
  created_at: string;
  updated_at: string;
}

export interface DashboardItem extends Opportunity {
  deadlines: Deadline[];
}

export interface DashboardResponse {
  items: DashboardItem[];
  truncated: boolean;
}

export interface DeadlineListResponse {
  items: Deadline[];
  next_cursor: string | null;
}

export interface DocumentListResponse {
  items: DocumentItem[];
}
