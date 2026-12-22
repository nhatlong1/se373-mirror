import { ENV } from "@/config/env";
import {
  AuthResponse,
  RevokeSessionsResponse,
  SessionInfo,
  SessionListResponse,
  User,
  WorkspaceInfo,
  UserRole,
} from "@/types/auth";

const TOKEN_KEY = "bizcare_auth_token";
const USER_KEY = "bizcare_auth_user";
const WORKSPACE_KEY = "bizcare_active_workspace";

interface InvalidParamItem {
  name?: unknown;
  reason?: unknown;
}

interface ErrorPayload {
  error?: {
    detail?: unknown;
    invalid_params?: unknown;
  };
  detail?: unknown;
}

function cleanValidationReason(reason: string): string {
  const trimmed = reason.trim();
  const prefix = "Value error, ";
  if (trimmed.startsWith(prefix)) {
    return trimmed.slice(prefix.length).trim();
  }
  return trimmed;
}

export async function parseApiError(
  response: Response,
  fallback: string
): Promise<string> {
  try {
    const data = (await response.json()) as ErrorPayload;
    if (data && typeof data === "object") {
      const errObj = data.error;
      if (errObj && Array.isArray(errObj.invalid_params) && errObj.invalid_params.length > 0) {
        const reasons: string[] = [];
        for (const item of errObj.invalid_params as InvalidParamItem[]) {
          if (item && typeof item.reason === "string" && item.reason.trim()) {
            reasons.push(cleanValidationReason(item.reason));
          }
        }
        if (reasons.length > 0) {
          return reasons.join("; ");
        }
      }
      if (errObj && typeof errObj.detail === "string" && errObj.detail.trim()) {
        return errObj.detail;
      }
      if (typeof data.detail === "string" && data.detail.trim()) {
        return data.detail;
      }
    }
  } catch {
    // Ignore non-JSON error body
  }
  return `${fallback} (${response.status})`;
}

export const authService = {
  getToken(): string | null {
    if (typeof window === "undefined") return null;
    return localStorage.getItem(TOKEN_KEY);
  },

  getCurrentUser(): User | null {
    if (typeof window === "undefined") return null;
    const raw = localStorage.getItem(USER_KEY);
    if (!raw) return null;
    try {
      return JSON.parse(raw) as User;
    } catch {
      return null;
    }
  },

  getActiveWorkspaceId(): string {
    if (typeof window === "undefined") return ENV.DEFAULT_WORKSPACE_ID;
    const stored = localStorage.getItem(WORKSPACE_KEY);
    return stored && stored.length > 0 ? stored : ENV.DEFAULT_WORKSPACE_ID;
  },

  setActiveWorkspaceId(workspaceId: string): void {
    if (typeof window === "undefined") return;
    localStorage.setItem(WORKSPACE_KEY, workspaceId.trim());
  },

  setSession(auth: AuthResponse, preferredWorkspaceId?: string): void {
    if (typeof window === "undefined") return;
    localStorage.setItem(TOKEN_KEY, auth.token);
    localStorage.setItem(USER_KEY, JSON.stringify(auth.user));
    const targetWorkspace =
      preferredWorkspaceId ||
      (auth.workspaces.length > 0 ? auth.workspaces[0].workspace_id : "");
    if (targetWorkspace) {
      localStorage.setItem(WORKSPACE_KEY, targetWorkspace);
    }
  },

  /** Local-only cleanup. Always safe to call, even after a failed network logout. */
  clearSession(): void {
    if (typeof window === "undefined") return;
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(USER_KEY);
    localStorage.removeItem(WORKSPACE_KEY);
  },

  /**
   * Best-effort server-side logout + guaranteed local cleanup.
   * The user must never be left stuck in an authenticated state because the
   * backend or the network is temporarily unavailable.
   */
  async logout(): Promise<void> {
    try {
      const token = this.getToken();
      if (token) {
        await fetch(`${ENV.API_BASE_URL}/api/v1/auth/logout`, {
          method: "POST",
          headers: {
            Authorization: `Bearer ${token}`,
          },
        });
      }
    } catch {
      // Ignore HTTP/network errors: local cleanup below is unconditional.
    } finally {
      this.clearSession();
    }
  },

  async login(usernameOrEmail: string, password: string): Promise<AuthResponse> {
    const response = await fetch(`${ENV.API_BASE_URL}/api/v1/auth/login`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        username_or_email: usernameOrEmail.trim(),
        password,
      }),
    });

    if (!response.ok) {
      throw new Error(await parseApiError(response, "Đăng nhập thất bại"));
    }

    const data: AuthResponse = await response.json();
    this.setSession(data);
    return data;
  },

  async register(
    username: string,
    email: string,
    password: string,
    role: UserRole = "owner",
    fullName: string = "",
    initialWorkspaceName?: string,
    initialWorkspaceId?: string
  ): Promise<AuthResponse> {
    const response = await fetch(`${ENV.API_BASE_URL}/api/v1/auth/register`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        username: username.trim(),
        email: email.trim(),
        password,
        role,
        full_name: fullName.trim(),
        initial_workspace_name: initialWorkspaceName?.trim() || null,
        initial_workspace_id: initialWorkspaceId?.trim().toLowerCase() || null,
      }),
    });

    if (!response.ok) {
      throw new Error(await parseApiError(response, "Đăng ký thất bại"));
    }

    const data: AuthResponse = await response.json();
    this.setSession(data);
    return data;
  },

  async getMe(): Promise<User> {
    const token = this.getToken();
    const headers: Record<string, string> = {};
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }

    const response = await fetch(`${ENV.API_BASE_URL}/api/v1/auth/me`, {
      headers,
    });

    if (!response.ok) {
      throw new Error(
        await parseApiError(response, "Phiên đăng nhập không hợp lệ hoặc đã hết hạn")
      );
    }

    const user: User = await response.json();
    if (typeof window !== "undefined") {
      localStorage.setItem(USER_KEY, JSON.stringify(user));
    }
    return user;
  },

  /** Active sessions of the current account; the current one is flagged `is_current`. */
  async listSessions(): Promise<SessionInfo[]> {
    const token = this.getToken();
    const headers: Record<string, string> = {};
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }

    const response = await fetch(`${ENV.API_BASE_URL}/api/v1/auth/sessions`, {
      headers,
    });

    if (!response.ok) {
      throw new Error(
        await parseApiError(response, "Không thể tải danh sách phiên đăng nhập")
      );
    }

    const data = (await response.json()) as SessionListResponse | { sessions?: SessionInfo[] };
    if (Array.isArray(data)) {
      return data;
    }
    if (data && Array.isArray(data.sessions)) {
      return data.sessions;
    }
    return [];
  },

  /** Revoke every other device's session, keeping the current one by default. */
  async revokeOtherSessions(keepCurrent = true): Promise<RevokeSessionsResponse> {
    const token = this.getToken();
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
    };
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }

    const response = await fetch(`${ENV.API_BASE_URL}/api/v1/auth/sessions/revoke`, {
      method: "POST",
      headers,
      body: JSON.stringify({ keep_current: keepCurrent }),
    });

    if (!response.ok) {
      throw new Error(
        await parseApiError(response, "Không thể đăng xuất các thiết bị khác")
      );
    }

    return (await response.json()) as RevokeSessionsResponse;
  },

  async getWorkspaces(): Promise<WorkspaceInfo[]> {
    const token = this.getToken();
    const headers: Record<string, string> = {};
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }

    const response = await fetch(`${ENV.API_BASE_URL}/api/v1/workspaces`, {
      headers,
    });

    if (!response.ok) {
      throw new Error(await parseApiError(response, "Không thể lấy danh sách workspace"));
    }

    return await response.json();
  },

  async createWorkspace(
    workspaceId: string,
    name: string,
    greeting?: string,
    hotline?: string
  ): Promise<WorkspaceInfo> {
    const token = this.getToken();
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
    };
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }

    const response = await fetch(`${ENV.API_BASE_URL}/api/v1/workspaces`, {
      method: "POST",
      headers,
      body: JSON.stringify({
        workspace_id: workspaceId.trim().toLowerCase(),
        name: name.trim(),
        greeting: greeting?.trim() || null,
        hotline: hotline?.trim() || null,
      }),
    });

    if (!response.ok) {
      throw new Error(await parseApiError(response, "Tạo workspace thất bại"));
    }

    return await response.json();
  },

  async deleteWorkspace(workspaceId: string): Promise<{ deleted: boolean; workspace_id: string }> {
    const token = this.getToken();
    const headers: Record<string, string> = {};
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }

    const response = await fetch(
      `${ENV.API_BASE_URL}/api/v1/workspaces/${encodeURIComponent(workspaceId.trim().toLowerCase())}`,
      {
        method: "DELETE",
        headers,
      }
    );

    if (!response.ok) {
      throw new Error(await parseApiError(response, "Xóa doanh nghiệp thất bại"));
    }

    return await response.json();
  },
};
