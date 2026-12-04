"use client";

import React, { useEffect, useState } from "react";
import { User, WorkspaceInfo, UserRole } from "@/types/auth";
import { authService } from "@/services/authService";
import { Button } from "@/components/ui/Button";
import { Avatar } from "@/components/ui/Avatar";
import { Spinner } from "@/components/ui/Spinner";
import { SlidingTabs, SlidingTabItem } from "@/components/ui/SlidingTabs";
import { UI_LABELS } from "@/config/constants";

interface AuthModalProps {
  isOpen: boolean;
  onClose: () => void;
  currentUser: User | null;
  workspaces: WorkspaceInfo[];
  activeWorkspaceId: string;
  onAuthSuccess: (user: User, workspaces: WorkspaceInfo[]) => void;
  onWorkspaceChange: (wsId: string) => void;
  onLogout: () => void | Promise<void>;
}

type AuthTab = "login" | "register" | "create_ws";

const FIELD =
  "w-full rounded-xl border border-slate-200 bg-white/90 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 " +
  "motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/80 " +
  "dark:border-white/10 dark:bg-ink-850/90 dark:text-slate-100";

const CARD =
  "relative w-full max-w-md max-h-[90vh] overflow-y-auto rounded-2xl border border-slate-900/[0.08] bg-white/85 p-6 text-slate-900 shadow-glass backdrop-blur-xl motion-safe:animate-popover dark:border-white/[0.08] dark:bg-ink-900/90 dark:text-slate-100";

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
  const [tab, setTab] = useState<AuthTab>("login");
  const [loading, setLoading] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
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

  useEffect(() => {
    if (!isOpen) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  const tabs: SlidingTabItem<AuthTab>[] = [
    { id: "login", label: "Đăng nhập" },
    { id: "register", label: "Đăng ký Doanh nghiệp" },
    ...(currentUser && currentUser.role === "owner"
      ? [{ id: "create_ws" as const, label: "+ Tạo Workspace" }]
      : []),
  ];

  const handleTabChange = (next: AuthTab) => {
    setTab(next);
    setError(null);
  };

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

  const handleLogoutClick = async () => {
    setLoggingOut(true);
    try {
      await onLogout();
    } finally {
      setLoggingOut(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/60 p-4 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-label="Đăng nhập hoặc đăng ký BizCare"
    >
      <div className={CARD}>
        <button
          type="button"
          onClick={onClose}
          aria-label={UI_LABELS.CLOSE}
          className="absolute right-4 top-4 cursor-pointer rounded-lg p-1 text-slate-500 motion-safe:transition-colors motion-safe:duration-150 hover:bg-slate-900/5 hover:text-slate-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 dark:text-slate-400 dark:hover:bg-white/10 dark:hover:text-slate-200"
        >
          <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2} className="h-4 w-4">
            <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
          </svg>
        </button>

        <div className="mb-5 pr-6">
          <h2 className="text-base font-bold text-slate-900 dark:text-slate-100">BizCare Portal</h2>
          <p className="mt-0.5 text-xs text-slate-600 dark:text-slate-400">
            Quản lý khối tri thức và cấu hình trợ lý AI của doanh nghiệp.
          </p>
        </div>

        {/* Tab selection */}
        <div className="mb-5 border-b border-slate-900/[0.08] dark:border-white/[0.08]">
          <SlidingTabs<AuthTab>
            tabs={tabs}
            activeId={tab}
            onChange={handleTabChange}
            ariaLabel="Chế độ đăng nhập"
          />
        </div>

        <div aria-live="polite" aria-atomic="true">
          {error && (
            <div className="mb-4 rounded-xl border border-rose-500/25 bg-rose-500/10 p-3 text-xs text-rose-700 dark:text-rose-300">
              {error}
            </div>
          )}
          {successMsg && (
            <div className="mb-4 rounded-xl border border-emerald-500/25 bg-emerald-500/10 p-3 text-xs text-emerald-700 dark:text-emerald-300">
              {successMsg}
            </div>
          )}
        </div>

        {/* Current user badge if logged in */}
        {currentUser && (
          <div className="mb-4 flex items-center justify-between rounded-xl border border-slate-900/[0.06] bg-slate-900/[0.03] p-3 text-xs dark:border-white/[0.06] dark:bg-white/[0.04]">
            <div className="flex min-w-0 items-center gap-2">
              <Avatar name={currentUser.full_name || currentUser.username} className="h-7 w-7 text-[10px]" />
              <div className="min-w-0">
                <p className="truncate font-semibold">
                  {currentUser.full_name || currentUser.username}
                </p>
                <span className="text-[10px] font-bold uppercase text-indigo-700 dark:text-indigo-300">
                  {currentUser.role}
                </span>
              </div>
            </div>
            <button
              type="button"
              onClick={() => void handleLogoutClick()}
              disabled={loggingOut}
              className="cursor-pointer rounded-lg px-2 py-1 font-semibold text-rose-600 motion-safe:transition-colors motion-safe:duration-150 hover:bg-rose-500/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 disabled:cursor-not-allowed disabled:opacity-50 dark:text-rose-400"
            >
              {loggingOut ? "Đang đăng xuất..." : "Đăng xuất"}
            </button>
          </div>
        )}

        {/* Tab 1: Login */}
        {tab === "login" && (
          <form onSubmit={handleLogin} className="space-y-4 text-sm">
            <div>
              <label htmlFor="portal-login-username" className="mb-1 block text-xs font-semibold text-slate-600 dark:text-slate-400">
                Tên đăng nhập hoặc Email
              </label>
              <input
                id="portal-login-username"
                type="text"
                value={loginUsername}
                onChange={(e) => setLoginUsername(e.target.value)}
                placeholder="VD: owner_mocmien hoặc owner_ironviet"
                className={FIELD}
                required
              />
            </div>
            <div>
              <label htmlFor="portal-login-password" className="mb-1 block text-xs font-semibold text-slate-600 dark:text-slate-400">
                Mật khẩu
              </label>
              <input
                id="portal-login-password"
                type="password"
                value={loginPassword}
                onChange={(e) => setLoginPassword(e.target.value)}
                placeholder="••••••••"
                className={FIELD}
                required
              />
            </div>
            <div className="pt-2">
              <Button type="submit" className="w-full" disabled={loading}>
                {loading ? (
                  <span className="inline-flex items-center gap-2">
                    <Spinner size="sm" />
                    Đang xử lý...
                  </span>
                ) : (
                  "Đăng nhập Portal"
                )}
              </Button>
            </div>
            <div className="space-y-1 pt-2 text-center text-[11px] text-slate-600 dark:text-slate-400">
              <div>
                Owner mẫu:{" "}
                <code className="rounded bg-slate-900/5 px-1 py-0.5 font-mono dark:bg-white/10">
                  owner_mocmien
                </code>{" "}
                /{" "}
                <code className="rounded bg-slate-900/5 px-1 py-0.5 font-mono dark:bg-white/10">
                  password123
                </code>
              </div>
              <div>
                Thử RBAC Staff:{" "}
                <code className="rounded bg-slate-900/5 px-1 py-0.5 font-mono dark:bg-white/10">
                  staff_mocmien
                </code>{" "}
                /{" "}
                <code className="rounded bg-slate-900/5 px-1 py-0.5 font-mono dark:bg-white/10">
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
                <label htmlFor="portal-reg-username" className="mb-1 block text-[11px] font-semibold text-slate-600 dark:text-slate-400">
                  Tên đăng nhập
                </label>
                <input
                  id="portal-reg-username"
                  type="text"
                  value={regUsername}
                  onChange={(e) => setRegUsername(e.target.value)}
                  placeholder="new_owner"
                  className={`${FIELD} text-xs`}
                  required
                />
              </div>
              <div>
                <label htmlFor="portal-reg-role" className="mb-1 block text-[11px] font-semibold text-slate-600 dark:text-slate-400">
                  Vai trò (RBAC)
                </label>
                <select
                  id="portal-reg-role"
                  value={regRole}
                  onChange={(e) => setRegRole(e.target.value as UserRole)}
                  className={`${FIELD} cursor-pointer px-2 py-1.5 text-xs`}
                >
                  <option value="owner">Chủ doanh nghiệp (Owner)</option>
                  <option value="staff">Nhân viên CSKH (Staff)</option>
                  <option value="customer">Khách hàng (Customer)</option>
                </select>
              </div>
            </div>

            <div>
              <label htmlFor="portal-reg-fullname" className="mb-1 block text-[11px] font-semibold text-slate-600 dark:text-slate-400">
                Họ và tên
              </label>
              <input
                id="portal-reg-fullname"
                type="text"
                value={regFullName}
                onChange={(e) => setRegFullName(e.target.value)}
                placeholder="Nguyễn Văn A"
                className={`${FIELD} px-3 py-1.5 text-xs`}
              />
            </div>

            <div>
              <label htmlFor="portal-reg-email" className="mb-1 block text-[11px] font-semibold text-slate-600 dark:text-slate-400">
                Email
              </label>
              <input
                id="portal-reg-email"
                type="email"
                value={regEmail}
                onChange={(e) => setRegEmail(e.target.value)}
                placeholder="owner@business.vn"
                className={`${FIELD} px-3 py-1.5 text-xs`}
                required
              />
            </div>

            <div>
              <label htmlFor="portal-reg-password" className="mb-1 block text-[11px] font-semibold text-slate-600 dark:text-slate-400">
                Mật khẩu
              </label>
              <input
                id="portal-reg-password"
                type="password"
                value={regPassword}
                onChange={(e) => setRegPassword(e.target.value)}
                placeholder="Tối thiểu 6 ký tự"
                className={`${FIELD} px-3 py-1.5 text-xs`}
                required
              />
            </div>

            {regRole === "owner" && (
              <div className="space-y-2 border-t border-slate-900/[0.08] pt-1 dark:border-white/[0.08]">
                <div>
                  <label htmlFor="portal-reg-ws-name" className="mb-1 block text-[11px] font-semibold text-slate-600 dark:text-slate-400">
                    Tên Doanh nghiệp / Cửa hàng ban đầu (tùy chọn)
                  </label>
                  <input
                    id="portal-reg-ws-name"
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
                    className={`${FIELD} px-3 py-1.5 text-xs`}
                  />
                </div>
                {regWsName.trim().length > 0 && (
                  <div>
                    <label htmlFor="portal-reg-ws-id" className="mb-1 block text-[11px] font-semibold text-slate-600 dark:text-slate-400">
                      Mã Workspace (Slug)
                    </label>
                    <input
                      id="portal-reg-ws-id"
                      type="text"
                      value={regWsId}
                      onChange={(e) => {
                        setRegWsIdEdited(true);
                        setRegWsId(e.target.value);
                      }}
                      placeholder="tiem-ca-phe-mua-thu"
                      className={`${FIELD} px-3 py-1.5 font-mono text-xs`}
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
              <label htmlFor="portal-new-ws-name" className="mb-1 block text-xs font-semibold text-slate-600 dark:text-slate-400">
                Tên Doanh nghiệp / Cửa hàng *
              </label>
              <input
                id="portal-new-ws-name"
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
                className={FIELD}
                required
              />
            </div>
            <div>
              <label htmlFor="portal-new-ws-id" className="mb-1 block text-xs font-semibold text-slate-600 dark:text-slate-400">
                Mã Workspace (Slug chữ thường &amp; gạch ngang) *
              </label>
              <input
                id="portal-new-ws-id"
                type="text"
                value={newWsId}
                onChange={(e) => {
                  setNewWsIdEdited(true);
                  setNewWsId(e.target.value);
                }}
                placeholder="VD: tiem-hoa-lan"
                className={`${FIELD} font-mono text-xs`}
                required
              />
            </div>
            <div>
              <label htmlFor="portal-new-ws-greeting" className="mb-1 block text-xs font-semibold text-slate-600 dark:text-slate-400">
                Lời chào CSKH mặc định
              </label>
              <input
                id="portal-new-ws-greeting"
                type="text"
                value={newWsGreeting}
                onChange={(e) => setNewWsGreeting(e.target.value)}
                placeholder="Xin chào quý khách, em có thể hỗ trợ gì ạ?"
                className={FIELD}
              />
            </div>
            <div>
              <label htmlFor="portal-new-ws-hotline" className="mb-1 block text-xs font-semibold text-slate-600 dark:text-slate-400">
                Hotline hỗ trợ
              </label>
              <input
                id="portal-new-ws-hotline"
                type="text"
                value={newWsHotline}
                onChange={(e) => setNewWsHotline(e.target.value)}
                placeholder="1900 xxxx"
                className={FIELD}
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
