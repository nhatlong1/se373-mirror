export type UserRole = "owner" | "staff" | "customer";

export interface User {
  user_id: string;
  username: string;
  email: string;
  role: UserRole;
  full_name: string;
  created_at: string;
}

export interface WorkspaceInfo {
  workspace_id: string;
  name: string;
  owner_id: string;
  greeting?: string | null;
  hotline?: string | null;
  created_at: string;
}

export interface AuthResponse {
  token: string;
  user: User;
  workspaces: WorkspaceInfo[];
}

/** One active login session of the current account (GET /api/v1/auth/sessions). */
export interface SessionInfo {
  session_id: string;
  created_at: string;
  expires_at: string;
  is_current: boolean;
}

/** Body of GET /api/v1/auth/sessions: a bare array of the account's sessions. */
export type SessionListResponse = SessionInfo[];

export interface RevokeSessionsResponse {
  revoked_count: number;
}

export interface LogoutResponse {
  status: string;
}
