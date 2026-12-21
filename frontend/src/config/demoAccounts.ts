import { UserRole } from "@/types/auth";

export interface DemoAccountOption {
  username: string;
  label: string;
  role: UserRole;
  workspaceLabel: string;
}

/**
 * Evaluate at call time so tests and runtime builds can toggle demo account quick-fill
 * cleanly via NEXT_PUBLIC_ENABLE_DEMO_ACCOUNTS (set "false" in production).
 */
export function isDemoAccountsEnabled(): boolean {
  const flag = process.env.NEXT_PUBLIC_ENABLE_DEMO_ACCOUNTS;
  if (flag === "false") return false;
  if (flag === "true") return true;
  return process.env.NODE_ENV !== "production";
}

/**
 * Non-production dev fixture password matching backend/src/services/auth_fixtures.json.
 * Never store real production passwords here; disable via NEXT_PUBLIC_ENABLE_DEMO_ACCOUNTS=false.
 */
export function getDemoAccountPassword(): string {
  return process.env.NEXT_PUBLIC_DEMO_ACCOUNT_PASSWORD || "password123";
}

export const DEMO_ACCOUNTS: ReadonlyArray<DemoAccountOption> = [
  {
    username: "owner_mocmien",
    label: "Chủ tiệm Mộc Miên",
    role: "owner",
    workspaceLabel: "Mộc Miên Florist",
  },
  {
    username: "staff_mocmien",
    label: "Nhân viên Mộc Miên",
    role: "staff",
    workspaceLabel: "Mộc Miên Florist",
  },
  {
    username: "owner_ironviet",
    label: "Chủ phòng tập Iron Việt",
    role: "owner",
    workspaceLabel: "Iron Việt Fitness",
  },
  {
    username: "staff_ironviet",
    label: "Nhân viên Iron Việt",
    role: "staff",
    workspaceLabel: "Iron Việt Fitness",
  },
];
