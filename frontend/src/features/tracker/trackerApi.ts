import { apiDelete, apiGet, apiPatch, apiPost } from "../../lib/api";
import type {
  DashboardResponse,
  Deadline,
  DeadlineKind,
  DeadlineListResponse,
  DeadlineState,
  DocumentItem,
  DocumentListResponse,
  Opportunity,
  OpportunityStatus,
  TimeDisambiguation,
} from "../../lib/types";

export const DASHBOARD_QUERY_KEY = ["dashboard"] as const;

export function opportunityQueryKey(opportunityId: string) {
  return ["opportunity", opportunityId] as const;
}

export function deadlinesQueryKey(opportunityId: string) {
  return ["deadlines", opportunityId] as const;
}

export function documentsQueryKey(opportunityId: string) {
  return ["documents", opportunityId] as const;
}

export function fetchDashboard(signal?: AbortSignal): Promise<DashboardResponse> {
  return apiGet<DashboardResponse>("/api/v1/dashboard", signal);
}

export function fetchOpportunity(
  opportunityId: string,
  signal?: AbortSignal,
): Promise<Opportunity> {
  return apiGet<Opportunity>(`/api/v1/opportunities/${opportunityId}`, signal);
}

export async function fetchAllDeadlines(
  opportunityId: string,
  signal?: AbortSignal,
): Promise<Deadline[]> {
  const items: Deadline[] = [];
  const seenCursors = new Set<string>();
  let cursor: string | null = null;

  do {
    const params = new URLSearchParams({ limit: "100" });
    if (cursor) {
      params.set("cursor", cursor);
    }
    const page: DeadlineListResponse = await apiGet<DeadlineListResponse>(
      `/api/v1/opportunities/${opportunityId}/deadlines?${params.toString()}`,
      signal,
    );
    items.push(...page.items);
    cursor = page.next_cursor;
    if (cursor) {
      if (seenCursors.has(cursor)) {
        throw new Error("Deadline pagination returned a repeated cursor.");
      }
      seenCursors.add(cursor);
    }
  } while (cursor);

  return items;
}

export async function fetchDocuments(
  opportunityId: string,
  signal?: AbortSignal,
): Promise<DocumentItem[]> {
  const response = await apiGet<DocumentListResponse>(
    `/api/v1/opportunities/${opportunityId}/documents`,
    signal,
  );
  return response.items;
}

export interface DeadlinePayload {
  kind: DeadlineKind;
  local_year: number;
  local_month: number;
  local_day: number;
  local_time: string | null;
  time_zone: string;
  state: DeadlineState;
  source_snippet: string | null;
  time_disambiguation?: TimeDisambiguation;
}

export interface DeadlineUpdatePayload {
  kind?: DeadlineKind;
  local_year?: number;
  local_month?: number;
  local_day?: number;
  local_time?: string | null;
  time_zone?: string;
  state?: DeadlineState;
  source_snippet?: string | null;
  time_disambiguation?: TimeDisambiguation;
}

export interface DocumentInlinePayload {
  name: string;
  required: boolean;
  is_complete?: boolean;
  sort_order?: number;
  deadline_index?: number | null;
}

export interface DocumentPayload {
  name: string;
  required: boolean;
  is_complete?: boolean;
  sort_order?: number;
  deadline_id?: string | null;
}

export interface DocumentUpdatePayload {
  name?: string;
  required?: boolean;
  is_complete?: boolean;
  sort_order?: number;
  deadline_id?: string | null;
}

export interface OpportunityFieldsPayload {
  title: string;
  organisation: string | null;
  type: string | null;
  status: OpportunityStatus;
  tags: string[];
  notes: string | null;
  source_url: string | null;
}

export interface OpportunityCreatePayload extends OpportunityFieldsPayload {
  deadlines: DeadlinePayload[];
  documents: DocumentInlinePayload[];
}

export function createOpportunity(payload: OpportunityCreatePayload): Promise<Opportunity> {
  return apiPost<Opportunity>("/api/v1/opportunities", payload);
}

export function updateOpportunity(
  opportunityId: string,
  payload: Partial<OpportunityFieldsPayload>,
): Promise<Opportunity> {
  return apiPatch<Opportunity>(`/api/v1/opportunities/${opportunityId}`, payload);
}

export function archiveOpportunity(opportunityId: string): Promise<Opportunity> {
  return apiDelete<Opportunity>(`/api/v1/opportunities/${opportunityId}`);
}

export function createDeadline(opportunityId: string, payload: DeadlinePayload): Promise<Deadline> {
  return apiPost<Deadline>(`/api/v1/opportunities/${opportunityId}/deadlines`, payload);
}

export function updateDeadline(
  deadlineId: string,
  payload: DeadlineUpdatePayload,
): Promise<Deadline> {
  return apiPatch<Deadline>(`/api/v1/deadlines/${deadlineId}`, payload);
}

export function deleteDeadline(deadlineId: string): Promise<void> {
  return apiDelete(`/api/v1/deadlines/${deadlineId}`);
}

export function createDocument(
  opportunityId: string,
  payload: DocumentPayload,
): Promise<DocumentItem> {
  return apiPost<DocumentItem>(`/api/v1/opportunities/${opportunityId}/documents`, payload);
}

export function updateDocument(
  documentId: string,
  payload: DocumentUpdatePayload,
): Promise<DocumentItem> {
  return apiPatch<DocumentItem>(`/api/v1/documents/${documentId}`, payload);
}

export function deleteDocument(documentId: string): Promise<void> {
  return apiDelete(`/api/v1/documents/${documentId}`);
}

export function parseTagsInput(value: string): string[] {
  const seen = new Set<string>();
  const tags: string[] = [];
  for (const raw of value.split(",")) {
    const tag = raw.trim();
    if (tag && !seen.has(tag)) {
      seen.add(tag);
      tags.push(tag);
    }
  }
  return tags;
}

export function tagsToInput(tags: readonly string[]): string {
  return tags.join(", ");
}

export function emptyToNull(value: string): string | null {
  const trimmed = value.trim();
  return trimmed ? trimmed : null;
}
