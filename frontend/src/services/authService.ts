import { ENV } from "@/config/env";
import { AuthResponse, User, WorkspaceInfo, UserRole } from "@/types/auth";

const TOKEN_KEY = "bizcare_auth_token";
const USER_KEY = "bizcare_auth_user";
const WORKSPACE_KEY = "bizcare_active_workspace";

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
    const targetWorkspace = preferredWorkspaceId || (auth.workspaces.length > 0 ? auth.workspaces[0].workspace_id : ENV.DEFAULT_WORKSPACE_ID);
    localStorage.setItem(WORKSPACE_KEY, targetWorkspace);
  },

  logout(): void {
    if (typeof window === "undefined") return;
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(USER_KEY);
    localStorage.removeItem(WORKSPACE_KEY);
  },

  async login(username: string, password: string): Promise<AuthResponse> {
    const response = await fetch(`${ENV.API_BASE_URL}/api/v1/auth/login`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        username: username.trim(),
        password,
      }),
    });

    if (!response.ok) {
      const err = await response.json().catch(() => ({ detail: "Đăng nhập thất bại" }));
      throw new Error(err.detail || `Lỗi đăng nhập: ${response.status}`);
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
    initialWorkspaceName?: string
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
      }),
    });

    if (!response.ok) {
      const err = await response.json().catch(() => ({ detail: "Đăng ký thất bại" }));
      throw new Error(err.detail || `Lỗi đăng ký: ${response.status}`);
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
      throw new Error(`Phiên đăng nhập không hợp lệ hoặc đã hết hạn (${response.status})`);
    }

    const user: User = await response.json();
    if (typeof window !== "undefined") {
      localStorage.setItem(USER_KEY, JSON.stringify(user));
    }
    return user;
  },

  async getWorkspaces(): Promise<WorkspaceInfo[]> {
    const token = this.getToken();
    const headers: Record<string, string> = {};
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }

    const response = await fetch(`${ENV.API_BASE_URL}/api/v1/auth/workspaces`, {
      headers,
    });

    if (!response.ok) {
      throw new Error(`Không thể lấy danh sách workspace (${response.status})`);
    }

    return await response.json();
  },

  async createWorkspace(name: string, greeting?: string, hotline?: string): Promise<WorkspaceInfo> {
    const token = this.getToken();
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
    };
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }

    const response = await fetch(`${ENV.API_BASE_URL}/api/v1/auth/workspaces`, {
      method: "POST",
      headers,
      body: JSON.stringify({
        name: name.trim(),
        greeting: greeting?.trim() || null,
        hotline: hotline?.trim() || null,
      }),
    });

    if (!response.ok) {
      const err = await response.json().catch(() => ({ detail: "Tạo workspace thất bại" }));
      throw new Error(err.detail || `Lỗi tạo workspace: ${response.status}`);
    }

    return await response.json();
  },
};
