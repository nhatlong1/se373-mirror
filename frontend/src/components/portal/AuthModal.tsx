"use client";
import { X } from "lucide-react";

import React, { useEffect, useId, useState } from "react";
import { User, WorkspaceInfo, UserRole } from "@/types/auth";
import { authService } from "@/services/authService";
import { BizCareIcon } from "@/components/ui/BizCareIcon";
import { Button } from "@/components/ui/Button";
import { Avatar } from "@/components/ui/Avatar";
import { Spinner } from "@/components/ui/Spinner";
import {
  SlidingTabs,
  SlidingTabItem,
  getSlidingTabId,
  getSlidingTabPanelId,
} from "@/components/ui/SlidingTabs";
import { UI_LABELS } from "@/config/constants";
import {
  DEMO_ACCOUNTS,
  getDemoAccountPassword,
  isDemoAccountsEnabled,
} from "@/config/demoAccounts";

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
  "w-full rounded-lg border border-edgeHair bg-surface px-3 py-2 text-sm text-ink placeholder:text-ink-mute " +
  "motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 hover:border-edgeStrong focus-visible:outline-none focus-visible:border-accent focus-visible:ring-2 focus-visible:ring-accent/30";

const CARD =
  "bizcare-scroll relative max-h-[calc(100vh-2rem)] w-full max-w-md overflow-y-auto rounded-xl border border-edgeStrong/80 bg-surface p-6 text-ink shadow-popover motion-safe:animate-popover";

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
  const tabsIdPrefix = useId();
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
      setSuccessMsg(`Tạo không gian làm việc '${newWs.name}' thành công!`);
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
      className="fixed inset-0 z-50 flex items-center justify-center bg-canvas/75 p-4 backdrop-blur-md"
      style={{
        backgroundImage:
          "radial-gradient(ellipse 65% 55% at 50% 32%, rgba(59, 130, 246, 0.14), transparent 70%)",
      }}
      role="dialog"
      aria-modal="true"
      aria-label="Đăng nhập hoặc đăng ký BizCare"
    >
      <div className={CARD}>
        <button
          type="button"
          onClick={onClose}
          aria-label={UI_LABELS.CLOSE}
          className="absolute right-4 top-4 cursor-pointer rounded-lg p-1 text-ink-mute motion-safe:transition-colors motion-safe:duration-150 hover:bg-surface-subtle hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/40"
        >
          <X className="h-4 w-4" strokeWidth={2} aria-hidden="true" />
        </button>

        <div className="mb-5 pr-6">
          <div className="flex items-center gap-2.5">
            <BizCareIcon className="h-6 w-6 shrink-0" />
            <h2 className="text-base font-semibold text-ink">BizCare Portal</h2>
          </div>
          <p className="mt-1 text-xs text-ink-soft">
            Quản lý khối tri thức và cấu hình trợ lý AI của doanh nghiệp.
          </p>
        </div>

        {/* Tab selection */}
        <div className="mb-5 border-b border-edgeHair">
          <SlidingTabs<AuthTab>
            tabs={tabs}
            activeId={tab}
            onChange={handleTabChange}
            ariaLabel="Chế độ đăng nhập"
            idPrefix={tabsIdPrefix}
          />
        </div>

        <div aria-live="polite" aria-atomic="true">
          {error && (
            <div className="mb-4 rounded-lg border border-status-urgent/25 bg-status-urgent/[0.06] p-3 text-xs text-status-urgent">
              {error}
            </div>
          )}
          {successMsg && (
            <div className="mb-4 rounded-lg border border-status-success/30 bg-status-success/10 p-3 text-xs text-status-success">
              {successMsg}
            </div>
          )}
        </div>

        {/* Current user badge if logged in */}
        {currentUser && (
          <div className="mb-4 flex items-center justify-between rounded-lg border border-edgeHair bg-surface-subtle p-3 text-xs">
            <div className="flex min-w-0 items-center gap-2">
              <Avatar name={currentUser.full_name || currentUser.username} size="sm" />
              <div className="min-w-0">
                <p className="truncate font-semibold text-ink">
                  {currentUser.full_name || currentUser.username}
                </p>
                <span className="text-[10px] font-semibold uppercase tracking-wide text-accent-ink">
                  {currentUser.role}
                </span>
              </div>
            </div>
            <button
              type="button"
              onClick={() => void handleLogoutClick()}
              disabled={loggingOut}
              className="cursor-pointer rounded-lg px-2 py-1 font-semibold text-status-urgent motion-safe:transition-colors motion-safe:duration-150 hover:bg-status-urgent/[0.08] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/40 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {loggingOut ? "Đang đăng xuất..." : "Đăng xuất"}
            </button>
          </div>
        )}

        {/* Active tab panel */}
        <div
          role="tabpanel"
          id={getSlidingTabPanelId(tabsIdPrefix, tab)}
          aria-labelledby={getSlidingTabId(tabsIdPrefix, tab)}
          tabIndex={0}
          className="focus-visible:outline-none"
        >
        {/* Tab 1: Login */}
        {tab === "login" && (
          <form onSubmit={handleLogin} className="space-y-4 text-sm">
            <div>
              <label htmlFor="portal-login-username" className="mb-1 block text-xs font-semibold text-ink-soft">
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
              <label htmlFor="portal-login-password" className="mb-1 block text-xs font-semibold text-ink-soft">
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
            {isDemoAccountsEnabled() && (
              <div className="space-y-2 border-t border-edgeHair pt-3">
                <div className="text-[11px] font-semibold text-ink-soft">
                  Chọn nhanh tài khoản mẫu (Demo)
                </div>
                <div className="grid grid-cols-1 gap-1.5">
                  {DEMO_ACCOUNTS.map((acc) => (
                    <button
                      key={acc.username}
                      type="button"
                      disabled={loading}
                      onClick={() => {
                        setLoginUsername(acc.username);
                        setLoginPassword(getDemoAccountPassword());
                        setError(null);
                      }}
                      className="flex w-full cursor-pointer items-center justify-between gap-2 rounded-lg border border-edgeHair bg-surface-subtle px-2.5 py-2 text-left text-xs motion-safe:transition-colors hover:border-accent/50 hover:bg-surface focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/30 disabled:cursor-not-allowed disabled:opacity-60"
                    >
                      <div className="min-w-0">
                        <div className="truncate font-semibold text-ink">{acc.label}</div>
                        <div className="truncate text-[10.5px] text-ink-mute">
                          <code className="font-mono text-ink-soft">{acc.username}</code> · {acc.workspaceLabel}
                        </div>
                      </div>
                      <span className="shrink-0 rounded-full border border-edgeHair bg-surface px-2 py-0.5 text-[10px] font-semibold text-ink-soft">
                        {acc.role === "owner" ? "Owner" : "Staff"}
                      </span>
                    </button>
                  ))}
                </div>
              </div>
            )}
          </form>
        )}

        {/* Tab 2: Register */}
        {tab === "register" && (
          <form onSubmit={handleRegister} className="space-y-3 text-sm">
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label htmlFor="portal-reg-username" className="mb-1 block text-[11px] font-semibold text-ink-soft">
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
                <label htmlFor="portal-reg-role" className="mb-1 block text-[11px] font-semibold text-ink-soft">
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
              <label htmlFor="portal-reg-fullname" className="mb-1 block text-[11px] font-semibold text-ink-soft">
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
              <label htmlFor="portal-reg-email" className="mb-1 block text-[11px] font-semibold text-ink-soft">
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
              <label htmlFor="portal-reg-password" className="mb-1 block text-[11px] font-semibold text-ink-soft">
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
              <div className="space-y-2 border-t border-edgeHair pt-1">
                <div>
                  <label htmlFor="portal-reg-ws-name" className="mb-1 block text-[11px] font-semibold text-ink-soft">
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
                    <label htmlFor="portal-reg-ws-id" className="mb-1 block text-[11px] font-semibold text-ink-soft">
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
              <label htmlFor="portal-new-ws-name" className="mb-1 block text-xs font-semibold text-ink-soft">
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
              <label htmlFor="portal-new-ws-id" className="mb-1 block text-xs font-semibold text-ink-soft">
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
              <label htmlFor="portal-new-ws-greeting" className="mb-1 block text-xs font-semibold text-ink-soft">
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
              <label htmlFor="portal-new-ws-hotline" className="mb-1 block text-xs font-semibold text-ink-soft">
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
    </div>
  );
}
