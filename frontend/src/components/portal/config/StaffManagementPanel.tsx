"use client";

import React, { useCallback, useEffect, useState } from "react";
import { KeyRound, Lock, Pencil, Trash2, Unlock, UserPlus, Users } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { portalConfigService } from "@/services/portalConfigService";
import { StaffMember } from "@/types/portalConfig";
import {
  Field,
  LoadingRow,
  Notice,
  Panel,
  StatusPill,
  formatDateTime,
  inputClass,
} from "./shared";

interface StaffManagementPanelProps {
  workspaceId: string;
}

/**
 * Owner-only Staff Management panel (Issue #92):
 * list, create, lock/unlock, reset temporary password, and remove staff within the selected workspace.
 */
export function StaffManagementPanel({ workspaceId }: StaffManagementPanelProps) {
  const [staff, setStaff] = useState<StaffMember[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ kind: "success" | "error" | "info"; text: string } | null>(null);

  // Create form state
  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [creating, setCreating] = useState(false);

  // Row action state
  const [busyUserId, setBusyUserId] = useState<string | null>(null);
  const [renameTargetId, setRenameTargetId] = useState<string | null>(null);
  const [renameFullName, setRenameFullName] = useState("");
  const [resetTargetId, setResetTargetId] = useState<string | null>(null);
  const [tempPassword, setTempPassword] = useState("");
  const [confirmAction, setConfirmAction] = useState<
    { type: "lock" | "remove"; member: StaffMember } | null
  >(null);

  const [prevWorkspaceId, setPrevWorkspaceId] = useState(workspaceId);
  if (prevWorkspaceId !== workspaceId) {
    setPrevWorkspaceId(workspaceId);
    setStaff([]);
    setError(null);
    setLoading(true);
    setRenameTargetId(null);
    setRenameFullName("");
    setResetTargetId(null);
    setTempPassword("");
    setConfirmAction(null);
  }

  const loadStaff = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await portalConfigService.listStaff(workspaceId);
      setStaff(res.staff || []);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Không tải được danh sách nhân viên.");
    } finally {
      setLoading(false);
    }
  }, [workspaceId]);

  useEffect(() => {
    let cancelled = false;
    portalConfigService
      .listStaff(workspaceId)
      .then((res) => {
        if (!cancelled) {
          setStaff(res.staff || []);
          setError(null);
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Không tải được danh sách nhân viên.");
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [workspaceId]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setNotice(null);
    if (password.length < 6) {
      setNotice({ kind: "error", text: "Mật khẩu khởi tạo phải có ít nhất 6 ký tự." });
      return;
    }
    setCreating(true);
    try {
      const created = await portalConfigService.createStaff(workspaceId, {
        username: username.trim(),
        email: email.trim(),
        password,
        full_name: fullName.trim(),
      });
      setStaff((prev) => [created, ...prev]);
      setUsername("");
      setEmail("");
      setFullName("");
      setPassword("");
      setNotice({
        kind: "success",
        text: `Đã tạo tài khoản nhân viên "${created.username}" và gán vào workspace ${workspaceId}.`,
      });
    } catch (err: unknown) {
      setNotice({
        kind: "error",
        text: err instanceof Error ? err.message : "Tạo tài khoản nhân viên thất bại.",
      });
    } finally {
      setCreating(false);
    }
  };

  const handleToggleActive = async (member: StaffMember) => {
    setNotice(null);
    setBusyUserId(member.user_id);
    try {
      const updated = await portalConfigService.updateStaff(workspaceId, member.user_id, {
        is_active: !member.is_active,
      });
      setStaff((prev) => prev.map((item) => (item.user_id === updated.user_id ? updated : item)));
      setNotice({
        kind: "success",
        text: updated.is_active
          ? `Đã mở khóa tài khoản "${updated.username}".`
          : `Đã khóa tài khoản "${updated.username}" và thu hồi các phiên đang hoạt động.`,
      });
    } catch (err: unknown) {
      setNotice({
        kind: "error",
        text: err instanceof Error ? err.message : "Cập nhật trạng thái thất bại.",
      });
    } finally {
      setBusyUserId(null);
    }
  };

  const handleRename = async (member: StaffMember) => {
    setNotice(null);
    const trimmed = renameFullName.trim();
    const currentName = (member.full_name || "").trim();
    if (!trimmed || trimmed === currentName) {
      return;
    }
    setBusyUserId(member.user_id);
    try {
      const updated = await portalConfigService.updateStaff(workspaceId, member.user_id, {
        full_name: trimmed,
      });
      setStaff((prev) => prev.map((item) => (item.user_id === updated.user_id ? updated : item)));
      setRenameTargetId(null);
      setRenameFullName("");
      setNotice({
        kind: "success",
        text: `Đã cập nhật tên hiển thị cho "${updated.username}" thành "${updated.full_name}".`,
      });
    } catch (err: unknown) {
      setNotice({
        kind: "error",
        text: err instanceof Error ? err.message : "Cập nhật họ và tên thất bại.",
      });
    } finally {
      setBusyUserId(null);
    }
  };

  const handleResetPassword = async (member: StaffMember) => {
    setNotice(null);
    if (tempPassword.length < 6) {
      setNotice({ kind: "error", text: "Mật khẩu tạm phải có ít nhất 6 ký tự." });
      return;
    }
    setBusyUserId(member.user_id);
    try {
      await portalConfigService.updateStaff(workspaceId, member.user_id, {
        password: tempPassword,
      });
      setResetTargetId(null);
      setTempPassword("");
      setNotice({
        kind: "success",
        text: `Đã đặt mật khẩu tạm mới cho "${member.username}" và thu hồi phiên đăng nhập cũ.`,
      });
    } catch (err: unknown) {
      setNotice({
        kind: "error",
        text: err instanceof Error ? err.message : "Đổi mật khẩu tạm thất bại.",
      });
    } finally {
      setBusyUserId(null);
    }
  };

  const handleRemove = async (member: StaffMember) => {
    setNotice(null);
    setBusyUserId(member.user_id);
    try {
      await portalConfigService.removeStaff(workspaceId, member.user_id);
      setStaff((prev) => prev.filter((item) => item.user_id !== member.user_id));
      setNotice({
        kind: "success",
        text: `Đã gỡ nhân viên "${member.username}" khỏi workspace ${workspaceId}.`,
      });
    } catch (err: unknown) {
      setNotice({
        kind: "error",
        text: err instanceof Error ? err.message : "Gỡ nhân viên thất bại.",
      });
    } finally {
      setBusyUserId(null);
    }
  };

  const handleConfirmAction = async () => {
    if (!confirmAction) return;
    const { type, member } = confirmAction;
    if (type === "lock") {
      await handleToggleActive(member);
    } else {
      await handleRemove(member);
    }
    setConfirmAction(null);
  };

  return (
    <div className="space-y-4">
      {notice && <Notice kind={notice.kind}>{notice.text}</Notice>}

      <Panel
        title="Tạo tài khoản nhân viên (Staff)"
        description="Tài khoản mới được gán thẳng vào workspace hiện tại với quyền CSKH (chỉ xem Hộp thư Ticket & Duyệt phản hồi, không xem Tiến trình hay cấu hình chủ tiệm)."
      >
        <form onSubmit={handleCreate} className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field id="staff-create-username" label="Tên đăng nhập" hint="3–32 ký tự: chữ, số, - hoặc _">
            {(controlProps) => (
              <input
                {...controlProps}
                type="text"
                required
                minLength={3}
                maxLength={32}
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="VD: staff_lan"
                className={inputClass}
              />
            )}
          </Field>

          <Field id="staff-create-email" label="Email nhân viên">
            {(controlProps) => (
              <input
                {...controlProps}
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="lan@mocmien.vn"
                className={inputClass}
              />
            )}
          </Field>

          <Field id="staff-create-fullname" label="Họ và tên">
            {(controlProps) => (
              <input
                {...controlProps}
                type="text"
                maxLength={100}
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                placeholder="Nguyễn Thị Lan"
                className={inputClass}
              />
            )}
          </Field>

          <Field id="staff-create-password" label="Mật khẩu tạm khởi tạo" hint="Tối thiểu 6 ký tự">
            {(controlProps) => (
              <input
                {...controlProps}
                type="password"
                required
                minLength={6}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="••••••••"
                className={inputClass}
              />
            )}
          </Field>

          <div className="flex items-center justify-end sm:col-span-2">
            <Button type="submit" disabled={creating}>
              <UserPlus className="mr-1.5 h-3.5 w-3.5" strokeWidth={2} aria-hidden="true" />
              {creating ? "Đang tạo..." : "Tạo tài khoản nhân viên"}
            </Button>
          </div>
        </form>
      </Panel>

      <Panel
        title={`Danh sách nhân viên (${staff.length})`}
        description={`Các tài khoản Staff đang thuộc workspace ${workspaceId}.`}
        actions={
          <Button type="button" size="sm" variant="outline" onClick={() => void loadStaff()} disabled={loading}>
            Làm mới
          </Button>
        }
      >
        {loading ? (
          <LoadingRow text="Đang tải danh sách nhân viên..." />
        ) : error ? (
          <Notice kind="error">{error}</Notice>
        ) : staff.length === 0 ? (
          <div className="flex flex-col items-center gap-1.5 py-8 text-center text-xs text-ink-mute">
            <Users className="h-6 w-6 opacity-50" strokeWidth={1.6} aria-hidden="true" />
            <p className="font-medium text-ink-soft">Chưa có tài khoản nhân viên nào trong workspace này.</p>
            <p>Sử dụng biểu mẫu phía trên để tạo tài khoản CSKH đầu tiên.</p>
          </div>
        ) : (
          <div className="divide-y divide-edgeHair rounded-lg border border-edgeHair">
            {staff.map((member) => {
              const isBusy = busyUserId === member.user_id;
              const isRenameOpen = renameTargetId === member.user_id;
              const isResetOpen = resetTargetId === member.user_id;
              const trimmedRename = renameFullName.trim();
              const canSaveRename =
                trimmedRename.length > 0 && trimmedRename !== (member.full_name || "").trim();

              return (
                <div key={member.user_id} className="space-y-2.5 p-3.5">
                  <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                    <div className="min-w-0 space-y-0.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-[13px] font-semibold text-ink">
                          {member.full_name || member.username}
                        </span>
                        <code className="rounded bg-surface-subtle px-1.5 py-0.5 font-mono text-[11px] text-ink-soft">
                          {member.username}
                        </code>
                        <StatusPill
                          state={member.is_active ? "ok" : "fail"}
                          label={member.is_active ? "Hoạt động" : "Đã khóa"}
                        />
                      </div>
                      <div className="text-[11.5px] text-ink-mute">
                        {member.email} · Tạo lúc {formatDateTime(member.created_at)}
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-1.5">
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        disabled={isBusy}
                        onClick={() => {
                          if (member.is_active) {
                            setRenameTargetId(null);
                            setRenameFullName("");
                            setResetTargetId(null);
                            setTempPassword("");
                            setConfirmAction({ type: "lock", member });
                          } else {
                            void handleToggleActive(member);
                          }
                        }}
                      >
                        {member.is_active ? (
                          <>
                            <Lock className="mr-1 h-3 w-3" aria-hidden="true" />
                            Khóa
                          </>
                        ) : (
                          <>
                            <Unlock className="mr-1 h-3 w-3" aria-hidden="true" />
                            Mở khóa
                          </>
                        )}
                      </Button>

                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        aria-expanded={isRenameOpen}
                        disabled={isBusy}
                        onClick={() => {
                          setResetTargetId(null);
                          setTempPassword("");
                          setConfirmAction(null);
                          if (isRenameOpen) {
                            setRenameTargetId(null);
                            setRenameFullName("");
                          } else {
                            setRenameTargetId(member.user_id);
                            setRenameFullName(member.full_name || "");
                          }
                        }}
                      >
                        <Pencil className="mr-1 h-3 w-3" aria-hidden="true" />
                        Đổi tên
                      </Button>

                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        aria-expanded={isResetOpen}
                        disabled={isBusy}
                        onClick={() => {
                          setRenameTargetId(null);
                          setRenameFullName("");
                          setConfirmAction(null);
                          setResetTargetId(isResetOpen ? null : member.user_id);
                          setTempPassword("");
                        }}
                      >
                        <KeyRound className="mr-1 h-3 w-3" aria-hidden="true" />
                        Đổi mật khẩu
                      </Button>

                      <Button
                        type="button"
                        size="sm"
                        variant="danger"
                        disabled={isBusy}
                        onClick={() => {
                          setRenameTargetId(null);
                          setRenameFullName("");
                          setResetTargetId(null);
                          setTempPassword("");
                          setConfirmAction({ type: "remove", member });
                        }}
                      >
                        <Trash2 className="mr-1 h-3 w-3" aria-hidden="true" />
                        Gỡ
                      </Button>
                    </div>
                  </div>

                  {isRenameOpen && (
                    <div className="flex flex-col gap-2 rounded-lg border border-edgeHair bg-surface-subtle p-2.5 sm:flex-row sm:items-center">
                      <input
                        type="text"
                        maxLength={100}
                        value={renameFullName}
                        onChange={(e) => setRenameFullName(e.target.value)}
                        placeholder="Nhập họ và tên mới"
                        className={inputClass}
                        aria-label={`Họ và tên mới cho ${member.username}`}
                      />
                      <div className="flex shrink-0 items-center gap-1.5">
                        <Button
                          type="button"
                          size="sm"
                          disabled={isBusy || !canSaveRename}
                          onClick={() => void handleRename(member)}
                        >
                          Lưu tên
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          onClick={() => {
                            setRenameTargetId(null);
                            setRenameFullName("");
                          }}
                        >
                          Hủy
                        </Button>
                      </div>
                    </div>
                  )}

                  {isResetOpen && (
                    <div className="flex flex-col gap-2 rounded-lg border border-edgeHair bg-surface-subtle p-2.5 sm:flex-row sm:items-center">
                      <input
                        type="password"
                        minLength={6}
                        value={tempPassword}
                        onChange={(e) => setTempPassword(e.target.value)}
                        placeholder="Nhập mật khẩu tạm mới (tối thiểu 6 ký tự)"
                        className={inputClass}
                        aria-label={`Mật khẩu tạm mới cho ${member.username}`}
                      />
                      <div className="flex shrink-0 items-center gap-1.5">
                        <Button
                          type="button"
                          size="sm"
                          disabled={isBusy || tempPassword.length < 6}
                          onClick={() => void handleResetPassword(member)}
                        >
                          Lưu mật khẩu
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          onClick={() => {
                            setResetTargetId(null);
                            setTempPassword("");
                          }}
                        >
                          Hủy
                        </Button>
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </Panel>

      <ConfirmDialog
        isOpen={confirmAction !== null}
        title={
          confirmAction?.type === "lock"
            ? "Khóa tài khoản nhân viên?"
            : "Gỡ nhân viên khỏi doanh nghiệp?"
        }
        description={
          confirmAction?.type === "lock" ? (
            <>
              Khóa tài khoản{" "}
              <strong className="font-mono text-ink">{confirmAction.member.username}</strong>{" "}
              trong doanh nghiệp <strong className="font-mono text-ink">{workspaceId}</strong>.
            </>
          ) : confirmAction?.type === "remove" ? (
            <>
              Gỡ nhân viên{" "}
              <strong className="font-mono text-ink">{confirmAction.member.username}</strong>{" "}
              khỏi doanh nghiệp <strong className="font-mono text-ink">{workspaceId}</strong>.
            </>
          ) : (
            ""
          )
        }
        impact={
          confirmAction?.type === "lock"
            ? "Các phiên đăng nhập đang hoạt động của nhân viên sẽ bị thu hồi ngay và tài khoản không thể đăng nhập cho tới khi bạn mở khóa."
            : "Nhân viên sẽ mất toàn bộ quyền truy cập vào Hộp thư Ticket và Duyệt phản hồi của doanh nghiệp này."
        }
        confirmLabel={confirmAction?.type === "lock" ? "Khóa tài khoản" : "Xác nhận gỡ"}
        busy={Boolean(confirmAction && busyUserId === confirmAction.member.user_id)}
        busyLabel={confirmAction?.type === "lock" ? "Đang khóa..." : "Đang gỡ..."}
        onConfirm={handleConfirmAction}
        onCancel={() => setConfirmAction(null)}
      />
    </div>
  );
}
