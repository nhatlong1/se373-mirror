import { describe, expect, it } from "vitest";
import { buildEscalationMessage, buildWelcomeMessage } from "./constants";
import { getWorkspaceProfile, withPublicProfile } from "./workspaces";

const MM = getWorkspaceProfile("moc-mien-florist");

describe("withPublicProfile — contacts from the portal (#94)", () => {
  it("keeps the built-in profile while the portal has not answered", () => {
    expect(withPublicProfile(MM)).toBe(MM);
    expect(withPublicProfile(MM, undefined).hotline).toBe("0292 3 868 186");
  });

  it("uses the hotline and Zalo the owner saved, and drops the built-in hours for a new hotline", () => {
    const ws = withPublicProfile(MM, { hotline: "0292 3 999 999", zalo: "0911 222 333" });

    expect(ws.hotline).toBe("0292 3 999 999");
    expect(ws.hotlineHours).toBeUndefined();
    expect(ws.zalo).toBe("0911 222 333");
  });

  it("keeps a contact the owner cleared cleared instead of falling back to the built-in number", () => {
    const ws = withPublicProfile(MM, { brand_name: "Mộc Miên Florist", hotline: "0292 3 868 186" });

    expect(ws.hotline).toBe("0292 3 868 186");
    expect(ws.hotlineHours).toBe(MM.hotlineHours);
    expect(ws.zalo).toBeUndefined();
  });
});

describe("buildWelcomeMessage", () => {
  it("names both the hotline and the Zalo", () => {
    const text = buildWelcomeMessage(withPublicProfile(MM, { hotline: "0292 3 999 999", zalo: "0911 222 333" }));

    expect(text).toContain("gọi hotline 0292 3 999 999 / nhắn Zalo 0911 222 333");
    expect(text).toContain('"Gặp nhân viên"');
  });

  it("only offers the button when no contact is published", () => {
    const ws = withPublicProfile(MM, { brand_name: "Mộc Miên Florist" });

    expect(buildWelcomeMessage(ws)).not.toContain("hotline");
    expect(buildEscalationMessage(ws)).toContain("chưa có thông tin liên hệ");
  });
});
