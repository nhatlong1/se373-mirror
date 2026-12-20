import { describe, expect, it } from "vitest";
import { getMockTicketDetail, getMockTickets } from "./mockStaffTickets";

describe("Staff Inbox mock: no agent trace for staff", () => {
  it("ticket detail carries the ticket only (traces are owner-only, Portal > Tiến trình)", () => {
    const [first] = getMockTickets("moc-mien-florist");
    const detail = getMockTicketDetail("moc-mien-florist", first.ticket_id);
    expect(Object.keys(detail)).toEqual(["ticket"]);
  });
});
