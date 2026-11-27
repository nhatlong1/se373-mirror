"use client";

import React, { useState } from "react";
import { User, WorkspaceInfo, UserRole } from "@/types/auth";
import { authService } from "@/services/authService";
import { Button } from "@/components/ui/Button";

interface AuthModalProps {
  isOpen: boolean;
  onClose: () => void;
  currentUser: User | null;
  workspaces: WorkspaceInfo[];
  activeWorkspaceId: string;
  onAuthSuccess: (user: User, workspaces: WorkspaceInfo[]) => void;
  onWorkspaceChange: (wsId: string) => void;
  onLogout: () => void;
}

function slugifyWorkspaceName(name: string): string {
  const replaced = name.replaceAll("đ", "d").replaceAll("Đ", "D");
  const decomposed = replaced.normalize("NFD").toLowerCase();
  const parts: string[] = [];
  let current = "";
  for (const ch of decomposed) {
    const code = ch.charCodeAt(0);
    // Skip combining diacritic marks (U+0300..U+036F)
    if (code >= 0x0300 && code <= 0x036f) {
      continue;
    }
    const isAlphaNum = (code >= 97 && code <= 122) || (code >= 48 && code <= 57);
    if (isAlphaNum) {
      current += ch;
    } else if (current.length > 0) {
      parts.push(current);
      current = "";
    }
  }
  if (current.length > 0) {
    parts.push(current);
  }
  return parts.join("-").slice(0, 54);
}

export function AuthModal({
  isOpen,
  onClose,
  currentUser,
  onAuthSuccess,
  onWorkspaceChange,
  onLogout,
}: AuthModalProps) {
  const [tab, setTab] = useState<"login" | "register" | "create_ws">("login");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  // Login form state
  const [loginUsername, setLoginUsername] = useState("");
  const [loginPassword, setLoginPassword] = useState("");

  // Register form state
  const [regUsername, setRegUsername] = useState("");
  const [regEmail, setRegEmail] = useState("");
  const [regPassword, setRegPassword] = useState("");
  const [regRole, setRegRole] = useState<UserRole>("owner");
  const [regFullName, setRegFullName] = useState("");
  const [regWsName, setRegWsName] = useState("");
  const [regWsId, setRegWsId] = useState("");
  const [regWsIdEdited, setRegWsIdEdited] = useState(false);

  // Create workspace state
  const [newWsName, setNewWsName] = useState("");
  const [newWsId, setNewWsId] = useState("");
  const [newWsIdEdited, setNewWsIdEdited] = useState(false);
  const [newWsGreeting, setNewWsGreeting] = useState("");
  const [newWsHotline, setNewWsHotline] = useState("");

  if (!isOpen) return null;

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      if (!loginUsername.trim() || !loginPassword) {
        throw new Error("Vui lòng nhập đầy đủ tên đăng nhập và mật khẩu.");
      }
      const res = await authService.login(loginUsername, loginPassword);
      setSuccessMsg(`Đăng nhập thành công với vai trò: ${res.user.role.toUpperCase()}`);
      onAuthSuccess(res.user, res.workspaces);
      setTimeout(() => {
        onClose();
        setSuccessMsg(null);
      }, 600);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Đăng nhập thất bại");
    } finally {
      setLoading(false);
    }
  };

  const handleRegister = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      if (!regUsername.trim() || !regPassword) {
        throw new Error("Tên đăng nhập và mật khẩu không được để trống.");
      }
      if (!regEmail.includes("@")) {
        throw new Error("Email không hợp lệ (cần chứa ký tự @).");
      }
      const res = await authService.register(
        regUsername,
        regEmail,
        regPassword,
        regRole,
        regFullName,
        regWsName || undefined,
        regWsId || undefined
      );
      setSuccessMsg(`Đăng ký tài khoản thành công! Quyền: ${res.user.role}`);
      onAuthSuccess(res.user, res.workspaces);
      setTimeout(() => {
        onClose();
        setSuccessMsg(null);
      }, 600);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Đăng ký thất bại");
    } finally {
      setLoading(false);
    }
  };

  const handleCreateWorkspace = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      const slug = (newWsId || slugifyWorkspaceName(newWsName)).trim().toLowerCase();
      if (!newWsName.trim()) {
        throw new Error("Tên workspace không được để trống.");
      }
      if (slug.length < 3 || slug.length > 60) {
        throw new Error("Mã workspace (slug) phải dài 3-60 ký tự chữ thường, số hoặc dấu gạch ngang.");
      }
      const newWs = await authService.createWorkspace(
        slug,
        newWsName,
        newWsGreeting,
        newWsHotline
      );
      const updatedList = await authService.getWorkspaces();
      onWorkspaceChange(newWs.workspace_id);
      if (currentUser) {
        onAuthSuccess(currentUser, updatedList);
      }
      setSuccessMsg(`Tạo workspace '${newWs.name}' (${newWs.workspace_id}) thành công!`);
      setTimeout(() => {
        setTab("login");
        setNewWsName("");
        setNewWsId("");
        setNewWsIdEdited(false);
        setNewWsGreeting("");
        setNewWsHotline("");
        setSuccessMsg(null);
        onClose();
      }, 600);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Tạo workspace thất bại");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4">
      <div className="relative w-full max-w-md bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 rounded-2xl shadow-2xl p-6 text-zinc-900 dark:text-zinc-100 max-h-[90vh] overflow-y-auto">
        <button
          onClick={onClose}
          className="absolute top-4 right-4 text-zinc-400 hover:text-zinc-600 dark:hover:text-zinc-200 text-lg font-bold"
        >
          ✕
        </button>

        {/* Tab selection */}
        <div className="flex border-b border-zinc-200 dark:border-zinc-800 mb-5">
          <button
            onClick={() => {
              setTab("login");
              setError(null);
            }}
            className={`pb-2.5 px-3 text-sm font-semibold transition-colors border-b-2 ${
              tab === "login"
                ? "border-blue-600 text-blue-600 dark:text-blue-400"
                : "border-transparent text-zinc-500 hover:text-zinc-700 dark:hover:text-zinc-300"
            }`}
          >
            Đăng nhập
          </button>
          <button
            onClick={() => {
              setTab("register");
              setError(null);
            }}
            className={`pb-2.5 px-3 text-sm font-semibold transition-colors border-b-2 ${
              tab === "register"
                ? "border-blue-600 text-blue-600 dark:text-blue-400"
                : "border-transparent text-zinc-500 hover:text-zinc-700 dark:hover:text-zinc-300"
            }`}
          >
            Đăng ký Doanh nghiệp
          </button>
          {currentUser && currentUser.role === "owner" && (
            <button
              onClick={() => {
                setTab("create_ws");
                setError(null);
              }}
              className={`pb-2.5 px-3 text-sm font-semibold transition-colors border-b-2 ${
                tab === "create_ws"
                  ? "border-blue-600 text-blue-600 dark:text-blue-400"
                  : "border-transparent text-zinc-500 hover:text-zinc-700 dark:hover:text-zinc-300"
              }`}
            >
              + Tạo Workspace
            </button>
          )}
        </div>

        {error && (
          <div className="mb-4 p-3 bg-red-50 dark:bg-red-950/40 border border-red-200 dark:border-red-900/60 rounded-xl text-xs text-red-600 dark:text-red-400">
            {error}
          </div>
        )}

        {successMsg && (
          <div className="mb-4 p-3 bg-emerald-50 dark:bg-emerald-950/40 border border-emerald-200 dark:border-emerald-900/60 rounded-xl text-xs text-emerald-600 dark:text-emerald-400">
            {successMsg}
          </div>
        )}

        {/* Current user badge if logged in */}
        {currentUser && (
          <div className="mb-4 p-3 bg-zinc-50 dark:bg-zinc-800/60 rounded-xl flex items-center justify-between text-xs">
            <div>
              <span className="font-semibold">
                {currentUser.full_name || currentUser.username}
              </span>
              <span className="ml-2 px-1.5 py-0.5 rounded text-[10px] font-bold bg-blue-100 text-blue-700 dark:bg-blue-900/40 dark:text-blue-300 uppercase">
                {currentUser.role}
              </span>
            </div>
            <button
              onClick={onLogout}
              className="text-red-600 hover:text-red-700 font-semibold"
            >
              Đăng xuất
            </button>
          </div>
        )}

        {/* Tab 1: Login */}
        {tab === "login" && (
          <form onSubmit={handleLogin} className="space-y-4 text-sm">
            <div>
              <label className="block text-xs font-semibold mb-1 text-zinc-600 dark:text-zinc-400">
                Tên đăng nhập hoặc Email
              </label>
              <input
                type="text"
                value={loginUsername}
                onChange={(e) => setLoginUsername(e.target.value)}
                placeholder="VD: owner_mocmien hoặc owner_ironviet"
                className="w-full px-3 py-2 rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
                required
              />
            </div>
            <div>
              <label className="block text-xs font-semibold mb-1 text-zinc-600 dark:text-zinc-400">
                Mật khẩu
              </label>
              <input
                type="password"
                value={loginPassword}
                onChange={(e) => setLoginPassword(e.target.value)}
                placeholder="••••••••"
                className="w-full px-3 py-2 rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
                required
              />
            </div>
            <div className="pt-2">
              <Button type="submit" className="w-full" disabled={loading}>
                {loading ? "Đang xử lý..." : "Đăng nhập Portal"}
              </Button>
            </div>
            <div className="text-[11px] text-zinc-500 text-center pt-2 space-y-1">
              <div>
                Owner mẫu:{" "}
                <code className="bg-zinc-100 dark:bg-zinc-800 px-1 py-0.5 rounded">
                  owner_mocmien
                </code>{" "}
                /{" "}
                <code className="bg-zinc-100 dark:bg-zinc-800 px-1 py-0.5 rounded">
                  password123
                </code>
              </div>
              <div>
                Thử RBAC Staff:{" "}
                <code className="bg-zinc-100 dark:bg-zinc-800 px-1 py-0.5 rounded">
                  staff_mocmien
                </code>{" "}
                /{" "}
                <code className="bg-zinc-100 dark:bg-zinc-800 px-1 py-0.5 rounded">
                  password123
                </code>
              </div>
            </div>
          </form>
        )}

        {/* Tab 2: Register */}
        {tab === "register" && (
          <form onSubmit={handleRegister} className="space-y-3 text-sm">
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="block text-[11px] font-semibold mb-1 text-zinc-600 dark:text-zinc-400">
                  Tên đăng nhập
                </label>
                <input
                  type="text"
                  value={regUsername}
                  onChange={(e) => setRegUsername(e.target.value)}
                  placeholder="new_owner"
                  className="w-full px-3 py-1.5 text-xs rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-800 focus:ring-2 focus:ring-blue-500"
                  required
                />
              </div>
              <div>
                <label className="block text-[11px] font-semibold mb-1 text-zinc-600 dark:text-zinc-400">
                  Vai trò (RBAC)
                </label>
                <select
                  value={regRole}
                  onChange={(e) => setRegRole(e.target.value as UserRole)}
                  className="w-full px-2 py-1.5 text-xs rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-800 focus:ring-2 focus:ring-blue-500"
                >
                  <option value="owner">Chủ doanh nghiệp (Owner)</option>
                  <option value="staff">Nhân viên CSKH (Staff)</option>
                  <option value="customer">Khách hàng (Customer)</option>
                </select>
              </div>
            </div>

            <div>
              <label className="block text-[11px] font-semibold mb-1 text-zinc-600 dark:text-zinc-400">
                Họ và tên
              </label>
              <input
                type="text"
                value={regFullName}
                onChange={(e) => setRegFullName(e.target.value)}
                placeholder="Nguyễn Văn A"
                className="w-full px-3 py-1.5 text-xs rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-800 focus:ring-2 focus:ring-blue-500"
              />
            </div>

            <div>
              <label className="block text-[11px] font-semibold mb-1 text-zinc-600 dark:text-zinc-400">
                Email
              </label>
              <input
                type="email"
                value={regEmail}
                onChange={(e) => setRegEmail(e.target.value)}
                placeholder="owner@business.vn"
                className="w-full px-3 py-1.5 text-xs rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-800 focus:ring-2 focus:ring-blue-500"
                required
              />
            </div>

            <div>
              <label className="block text-[11px] font-semibold mb-1 text-zinc-600 dark:text-zinc-400">
                Mật khẩu
              </label>
              <input
                type="password"
                value={regPassword}
                onChange={(e) => setRegPassword(e.target.value)}
                placeholder="Tối thiểu 6 ký tự"
                className="w-full px-3 py-1.5 text-xs rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-800 focus:ring-2 focus:ring-blue-500"
                required
              />
            </div>

            {regRole === "owner" && (
              <div className="space-y-2 pt-1 border-t border-zinc-200 dark:border-zinc-800">
                <div>
                  <label className="block text-[11px] font-semibold mb-1 text-zinc-600 dark:text-zinc-400">
                    Tên Doanh nghiệp / Cửa hàng ban đầu (tùy chọn)
                  </label>
                  <input
                    type="text"
                    value={regWsName}
                    onChange={(e) => {
                      const val = e.target.value;
                      setRegWsName(val);
                      if (!regWsIdEdited) {
                        setRegWsId(slugifyWorkspaceName(val));
                      }
                    }}
                    placeholder="VD: Tiệm Cà Phê Mùa Thu"
                    className="w-full px-3 py-1.5 text-xs rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-800 focus:ring-2 focus:ring-blue-500"
                  />
                </div>
                {regWsName.trim().length > 0 && (
                  <div>
                    <label className="block text-[11px] font-semibold mb-1 text-zinc-600 dark:text-zinc-400">
                      Mã Workspace (Slug)
                    </label>
                    <input
                      type="text"
                      value={regWsId}
                      onChange={(e) => {
                        setRegWsIdEdited(true);
                        setRegWsId(e.target.value);
                      }}
                      placeholder="tiem-ca-phe-mua-thu"
                      className="w-full px-3 py-1.5 text-xs font-mono rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-800 focus:ring-2 focus:ring-blue-500"
                    />
                  </div>
                )}
              </div>
            )}

            <div className="pt-2">
              <Button type="submit" className="w-full" disabled={loading}>
                {loading ? "Đang đăng ký..." : "Hoàn tất đăng ký"}
              </Button>
            </div>
          </form>
        )}

        {/* Tab 3: Create Workspace */}
        {tab === "create_ws" && (
          <form onSubmit={handleCreateWorkspace} className="space-y-3 text-sm">
            <div>
              <label className="block text-xs font-semibold mb-1 text-zinc-600 dark:text-zinc-400">
                Tên Doanh nghiệp / Cửa hàng *
              </label>
              <input
                type="text"
                value={newWsName}
                onChange={(e) => {
                  const val = e.target.value;
                  setNewWsName(val);
                  if (!newWsIdEdited) {
                    setNewWsId(slugifyWorkspaceName(val));
                  }
                }}
                placeholder="VD: Tiệm Hoa Lan"
                className="w-full px-3 py-2 rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
                required
              />
            </div>
            <div>
              <label className="block text-xs font-semibold mb-1 text-zinc-600 dark:text-zinc-400">
                Mã Workspace (Slug chữ thường &amp; gạch ngang) *
              </label>
              <input
                type="text"
                value={newWsId}
                onChange={(e) => {
                  setNewWsIdEdited(true);
                  setNewWsId(e.target.value);
                }}
                placeholder="VD: tiem-hoa-lan"
                className="w-full px-3 py-2 font-mono text-xs rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
                required
              />
            </div>
            <div>
              <label className="block text-xs font-semibold mb-1 text-zinc-600 dark:text-zinc-400">
                Lời chào CSKH mặc định
              </label>
              <input
                type="text"
                value={newWsGreeting}
                onChange={(e) => setNewWsGreeting(e.target.value)}
                placeholder="Xin chào quý khách, em có thể hỗ trợ gì ạ?"
                className="w-full px-3 py-2 rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
              />
            </div>
            <div>
              <label className="block text-xs font-semibold mb-1 text-zinc-600 dark:text-zinc-400">
                Hotline hỗ trợ
              </label>
              <input
                type="text"
                value={newWsHotline}
                onChange={(e) => setNewWsHotline(e.target.value)}
                placeholder="1900 xxxx"
                className="w-full px-3 py-2 rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
              />
            </div>
            <div className="pt-2">
              <Button type="submit" className="w-full" disabled={loading}>
                {loading ? "Đang tạo..." : "Khởi tạo Workspace"}
              </Button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
