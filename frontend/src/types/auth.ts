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
