/**
 * Customer Profile API types matching backend/src/api/v1/endpoints/profile.py (UC-06).
 */

export interface CustomerProfileResponse {
  workspace_id: string;
  customer_id: string;
  full_name: string | null;
  salutation: string | null;
  preferred_services: string[];
  ticket_history: string[];
  attributes: Record<string, unknown>;
  created_at: string;
  updated_at: string;
  last_interaction_at: string;
  retention_days: number;
}

export interface DeleteProfileResponse {
  status: string;
  workspace_id: string;
  customer_id: string;
  message: string;
}
