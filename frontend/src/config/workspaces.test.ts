import { describe, expect, it } from "vitest";
import type { QuickMenuItem } from "@/types";
import { buildEscalationMessage, buildWelcomeMessage } from "./constants";
import { getWorkspaceProfile, withPublicProfile } from "./workspaces";

const MM = getWorkspaceProfile("moc-mien-florist");
const IV = getWorkspaceProfile("iron-viet-fitness");
const AN = getWorkspaceProfile("an-nhien-clinic");
const GENERIC = getWorkspaceProfile("unknown-tenant");

function flattenQuickMenu(items: QuickMenuItem[] = []): QuickMenuItem[] {
  return items.flatMap((item) => [item, ...flattenQuickMenu(item.children)]);
}

function findMenuItem(items: QuickMenuItem[] | undefined, id: string): QuickMenuItem | undefined {
  return flattenQuickMenu(items).find((item) => item.id === id);
}

describe("withPublicProfile — contacts from the portal (#94)", () => {
  it("keeps the built-in profile while the portal has not answered", () => {
    expect(withPublicProfile(MM)).toBe(MM);
    expect(withPublicProfile(MM, undefined).hotline).toBe("0292 3 868 186");
    expect(findMenuItem(withPublicProfile(MM, undefined).quickMenu, "mm-contact")?.answer).toContain(
      "0292 3 868 186"
    );
  });

  it("uses the hotline and Zalo the owner saved, and drops the built-in hours for a new hotline", () => {
    const ws = withPublicProfile(MM, { hotline: "0292 3 999 999", zalo: "0911 222 333" });

    expect(ws.hotline).toBe("0292 3 999 999");
    expect(ws.hotlineHours).toBeUndefined();
    expect(ws.zalo).toBe("0911 222 333");

    const contactAnswer = findMenuItem(ws.quickMenu, "mm-contact")?.answer ?? "";
    expect(contactAnswer).toContain("0292 3 999 999");
    expect(contactAnswer).toContain("0911 222 333");
    expect(contactAnswer).not.toContain("0292 3 868 186");
    expect(contactAnswer).not.toContain("0939 868 186");
    expect(contactAnswer).not.toContain("07:00–21:00");
  });

  it("keeps a contact the owner cleared cleared instead of falling back to the built-in number", () => {
    const ws = withPublicProfile(MM, { brand_name: "Mộc Miên Florist", hotline: "0292 3 868 186" });

    expect(ws.hotline).toBe("0292 3 868 186");
    expect(ws.hotlineHours).toBe(MM.hotlineHours);
    expect(ws.zalo).toBeUndefined();

    const contactAnswer = findMenuItem(ws.quickMenu, "mm-contact")?.answer ?? "";
    expect(contactAnswer).toContain("0292 3 868 186 (07:00–21:00)");
    expect(contactAnswer).not.toContain("0939 868 186");
    expect(contactAnswer).not.toContain("Zalo");
  });

  it("hydrates iv-contact and an-contact with updated portal contacts and brand names", () => {
    const ivUpdated = withPublicProfile(IV, {
      brand_name: "Iron Việt Pro",
      hotline: "1900 1111 22",
      zalo: "0909 000 111",
    });
    const ivAnswer = findMenuItem(ivUpdated.quickMenu, "iv-contact")?.answer ?? "";
    expect(ivAnswer).toContain("Iron Việt Pro");
    expect(ivAnswer).toContain("1900 1111 22");
    expect(ivAnswer).toContain("0909 000 111");
    expect(ivAnswer).not.toContain("1900 8686 88");

    const anUpdated = withPublicProfile(AN, {
      zalo: "0905 777 888",
    });
    const anAnswer = findMenuItem(anUpdated.quickMenu, "an-contact")?.answer ?? "";
    expect(anAnswer).toContain("An Nhiên Skin Clinic");
    expect(anAnswer).toContain("0905 777 888");
    expect(anAnswer).not.toContain("0236 3 888 999");
    expect(anAnswer).not.toContain("0905 888 999");
  });

  it("omits old contact numbers and directs users to Gặp nhân viên when both hotline and Zalo are cleared", () => {
    const ws = withPublicProfile(MM, { brand_name: "Mộc Miên Florist" });
    const contactAnswer = findMenuItem(ws.quickMenu, "mm-contact")?.answer ?? "";

    expect(contactAnswer).not.toContain("0292 3 868 186");
    expect(contactAnswer).not.toContain("0939 868 186");
    expect(contactAnswer).toContain("Gặp nhân viên");
  });
});

describe("workspace quickMenu copy", () => {
  it("contains no internal codes or staff jargon across built-in and fallback workspaces", () => {
    const forbidden = [/CON-06/i, /Tạo Ticket/i, /gửi ticket/i, /Inbox CSKH/i];

    for (const ws of [MM, IV, AN, GENERIC]) {
      const items = flattenQuickMenu(ws.quickMenu);
      for (const item of items) {
        const text = [item.label, item.description ?? "", item.answer ?? ""].join(" ");
        for (const pattern of forbidden) {
          expect(text).not.toMatch(pattern);
        }
      }
    }

    expect(findMenuItem(MM.quickMenu, "mm-support")?.action).toBe("open_support_ticket");
    expect(findMenuItem(IV.quickMenu, "iv-support")?.action).toBe("open_support_ticket");
    expect(findMenuItem(AN.quickMenu, "an-support")?.action).toBe("open_support_ticket");
    expect(findMenuItem(GENERIC.quickMenu, "gen-support")?.action).toBe("open_support_ticket");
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
