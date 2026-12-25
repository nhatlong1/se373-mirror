import React from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import StaffInboxPage from "./page";
import { StaffTicketDetailResponse, StaffTicketSummary } from "@/types/staffTicket";

const mockReplace = vi.fn();

vi.mock("next/navigation", () => ({
    useRouter: () => ({
        replace: mockReplace,
        push: vi.fn(),
    }),
}));

const mockGetCurrentUser = vi.fn();
const mockGetToken = vi.fn();
const mockGetMe = vi.fn();
const mockGetWorkspaces = vi.fn();
const mockGetActiveWorkspaceId = vi.fn();
const mockSetActiveWorkspaceId = vi.fn();
const mockLogin = vi.fn();
const mockLogout = vi.fn();
const mockClearSession = vi.fn();

vi.mock("@/services/authService", () => ({
    authService: {
        getCurrentUser: () => mockGetCurrentUser(),
        getToken: () => mockGetToken(),
        getMe: () => mockGetMe(),
        getWorkspaces: () => mockGetWorkspaces(),
        getActiveWorkspaceId: () => mockGetActiveWorkspaceId(),
        setActiveWorkspaceId: (...args: unknown[]) => mockSetActiveWorkspaceId(...args),
        login: (...args: unknown[]) => mockLogin(...args),
        logout: () => mockLogout(),
        clearSession: () => mockClearSession(),
    },
}));

const mockListTickets = vi.fn();
const mockGetTicketDetail = vi.fn();
const mockTransitionTicket = vi.fn();
const mockReplyToTicket = vi.fn();

vi.mock("@/services/staffTicketService", () => ({
    staffTicketService: {
        listTickets: (...args: unknown[]) => mockListTickets(...args),
        getTicketDetail: (...args: unknown[]) => mockGetTicketDetail(...args),
        transitionTicket: (...args: unknown[]) => mockTransitionTicket(...args),
        replyToTicket: (...args: unknown[]) => mockReplyToTicket(...args),
    },
}));

const mockListReviews = vi.fn();
const mockCountReviews = vi.fn();
const mockSubscribeReviewEvents = vi.fn();

vi.mock("@/services/staffReviewService", () => ({
    staffReviewService: {
        list: (...args: unknown[]) => mockListReviews(...args),
        count: (...args: unknown[]) => mockCountReviews(...args),
        subscribeEvents: (...args: unknown[]) => mockSubscribeReviewEvents(...args),
    },
}));

const SAMPLE_TICKETS: StaffTicketSummary[] = [
    {
        ticket_id: "TK-101",
        workspace_id: "moc-mien-florist",
        category: "order_problem",
        priority: "urgent",
        priority_reason: "urgent",
        summary: "Hoa giao bị héo",
        status: "open",
        status_label: "Mới tiếp nhận",
        channel: "widget",
        customer_ref: "0912345678",
        customer_phone: "0912345678",
        created_at: "2026-01-02T09:00:00+07:00",
        updated_at: "2026-01-02T09:00:00+07:00",
    },
    {
        ticket_id: "TK-102",
        workspace_id: "moc-mien-florist",
        category: "booking_change",
        priority: "normal",
        priority_reason: "normal",
        summary: "Đổi giờ giao hoa",
        status: "in_progress",
        status_label: "Đang xử lý",
        channel: "messenger",
        customer_ref: "0987654321",
        customer_phone: "0987654321",
        created_at: "2026-01-01T08:00:00+07:00",
        updated_at: "2026-01-01T08:00:00+07:00",
    },
];

function makeDetail(ticket: StaffTicketSummary): StaffTicketDetailResponse {
    return {
        ticket: {
            ...ticket,
            details: `Chi tiết cho ${ticket.ticket_id}`,
            verified_customer_info: {
                customer_name: "Nguyễn Văn A",
                customer_phone: ticket.customer_phone,
            },
            history: [],
        },
    };
}

interface MatchMediaController {
    setDesktop: (matches: boolean) => void;
}

function setupMatchMedia(initialDesktop: boolean): MatchMediaController {
    let desktopMatches = initialDesktop;
    const listeners = new Set<(event: MediaQueryListEvent) => void>();

    Object.defineProperty(window, "matchMedia", {
        writable: true,
        configurable: true,
        value: vi.fn().mockImplementation((query: string) => {
            const isDesktopQuery = query === "(min-width: 768px)";
            const isReducedMotion = query === "(prefers-reduced-motion: reduce)";
            return {
                get matches() {
                    if (isDesktopQuery) return desktopMatches;
                    if (isReducedMotion) return true;
                    return false;
                },
                media: query,
                onchange: null,
                addEventListener: (_type: string, listener: (event: MediaQueryListEvent) => void) => {
                    if (isDesktopQuery) listeners.add(listener);
                },
                removeEventListener: (_type: string, listener: (event: MediaQueryListEvent) => void) => {
                    if (isDesktopQuery) listeners.delete(listener);
                },
                addListener: (listener: (event: MediaQueryListEvent) => void) => {
                    if (isDesktopQuery) listeners.add(listener);
                },
                removeListener: (listener: (event: MediaQueryListEvent) => void) => {
                    if (isDesktopQuery) listeners.delete(listener);
                },
                dispatchEvent: vi.fn(),
            };
        }),
    });

    return {
        setDesktop(matches: boolean) {
            desktopMatches = matches;
            const event = { matches, media: "(min-width: 768px)" } as MediaQueryListEvent;
            listeners.forEach((listener) => listener(event));
        },
    };
}

describe("StaffInboxPage narrow-viewport ticket detail drawer", () => {
    beforeEach(() => {
        vi.resetAllMocks();
        window.history.replaceState(null, "", "/staff/inbox");
        mockGetCurrentUser.mockReturnValue({
            id: "staff-1",
            username: "staff_hoa",
            full_name: "Nhân viên CSKH",
            email: "staff@example.com",
            role: "staff",
        });
        mockGetToken.mockImplementation(() => (mockGetCurrentUser() ? "staff-token" : null));
        mockGetMe.mockImplementation(async () => mockGetCurrentUser());
        mockGetWorkspaces.mockResolvedValue([
            { workspace_id: "moc-mien-florist", name: "Mộc Miên Florist" },
            { workspace_id: "iron-viet-fitness", name: "Iron Việt Fitness" },
        ]);
        mockGetActiveWorkspaceId.mockReturnValue("moc-mien-florist");
        mockListReviews.mockResolvedValue({
            notModified: false,
            items: [],
            total: 0,
            pendingCount: 0,
            etag: null,
        });
        mockCountReviews.mockResolvedValue({ pending: 0, total: 0 });
        mockListTickets.mockResolvedValue({
            tickets: SAMPLE_TICKETS,
            counts: { open: 1, in_progress: 1 },
        });
        mockGetTicketDetail.mockImplementation((_ws: string, ticketId: string) => {
            const found = SAMPLE_TICKETS.find((t) => t.ticket_id === ticketId) ?? SAMPLE_TICKETS[0];
            return Promise.resolve(makeDetail(found));
        });
    });

    afterEach(() => {
        vi.restoreAllMocks();
    });

    it("opens SlideDrawer on explicit ticket selection below 768px, traps focus, and returns focus on Escape", async () => {
        setupMatchMedia(false);

        render(<StaffInboxPage />);

        // Queue loads and auto-selects first ticket without auto-opening the drawer
        const firstTicketButton = await screen.findByRole("button", { name: /Hoa giao bị héo/ });
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

        // Explicit selection opens SlideDrawer with TicketDetailView, StateActionControls, and StaffReplyComposer
        firstTicketButton.focus();
        fireEvent.click(firstTicketButton);

        const dialog = await screen.findByRole("dialog", { name: "Chi tiết ticket TK-101" });
        expect(dialog).toHaveAttribute("aria-modal", "true");
        expect(within(dialog).getByText("Chi tiết cho TK-101")).toBeInTheDocument();
        expect(within(dialog).getByRole("heading", { name: "Hoa giao bị héo" })).toBeInTheDocument();
        expect(within(dialog).getByPlaceholderText("Nhập nội dung phản hồi gửi khách...")).toBeInTheDocument();
        // Mounted only once (no duplicate desktop pane)
        expect(screen.getAllByText("Chi tiết cho TK-101")).toHaveLength(1);

        // Focus moved inside the open dialog
        expect(dialog.contains(document.activeElement)).toBe(true);

        // Shift+Tab from first focusable wraps to the last focusable inside the dialog
        const closeButton = within(dialog).getByRole("button", { name: "Đóng" });
        expect(document.activeElement).toBe(closeButton);
        fireEvent.keyDown(window, { key: "Tab", shiftKey: true });
        expect(dialog.contains(document.activeElement)).toBe(true);
        expect(document.activeElement).not.toBe(closeButton);

        // Escape closes the drawer and returns focus to the trigger button in TicketQueue
        fireEvent.keyDown(window, { key: "Escape" });

        await waitFor(() => {
            expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
            expect(document.body.style.overflow).toBe("");
            expect(firstTicketButton.closest("[inert]")).toBeNull();
            expect(document.activeElement).toBe(firstTicketButton);
        });
    });

    it("closes SlideDrawer and renders the desktop split pane when resizing across 768px", async () => {
        const media = setupMatchMedia(false);

        render(<StaffInboxPage />);

        const ticketButton = await screen.findByRole("button", { name: /Đổi giờ giao hoa/ });
        fireEvent.click(ticketButton);

        const dialog = await screen.findByRole("dialog", { name: "Chi tiết ticket TK-102" });
        expect(within(dialog).getByText("Chi tiết cho TK-102")).toBeInTheDocument();

        // Resize to desktop (>= 768px)
        act(() => {
            media.setDesktop(true);
        });

        await waitFor(() => {
            expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
        });
        // Same ticket detail is now shown once in the desktop split pane
        expect(screen.getAllByText("Chi tiết cho TK-102")).toHaveLength(1);
    });

    it("renders TicketDetailView in the desktop split pane without SlideDrawer at 768px and above", async () => {
        setupMatchMedia(true);

        render(<StaffInboxPage />);

        expect(await screen.findByText("Chi tiết cho TK-101")).toBeInTheDocument();
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });

    it("resets mobileDetailOpen when filtering removes the selected ticket", async () => {
        setupMatchMedia(false);

        render(<StaffInboxPage />);

        const firstTicketButton = await screen.findByRole("button", { name: /Hoa giao bị héo/ });
        fireEvent.click(firstTicketButton);

        await screen.findByRole("dialog", { name: "Chi tiết ticket TK-101" });

        // Next listTickets call returns only TK-102 (removing selected TK-101)
        mockListTickets.mockResolvedValueOnce({
            tickets: [SAMPLE_TICKETS[1]],
            counts: { open: 0, in_progress: 1 },
        });

        const inProgressTab = screen.getByRole("button", { name: /^Đang xử lý/ });
        fireEvent.click(inProgressTab);

        await waitFor(() => {
            expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
        });
    });

    it("links the Staff Console brand logo to /staff/inbox and hides console switcher for staff users", async () => {
        setupMatchMedia(true);

        render(<StaffInboxPage />);

        const brandLink = await screen.findByRole("link", { name: "BizCare" });
        expect(brandLink).toHaveAttribute("href", "/staff/inbox");
        expect(
            screen.queryByRole("navigation", { name: "Chuyển đổi không gian làm việc" })
        ).not.toBeInTheDocument();
    });

    it("keeps owners on /staff/inbox after signing in via StaffAuthGate and displays the console switcher", async () => {
        setupMatchMedia(true);
        mockGetCurrentUser.mockReturnValue(null);
        mockLogin.mockResolvedValue({
            token: "owner-token",
            user: {
                user_id: "owner-1",
                username: "owner_mocmien",
                full_name: "Chủ tiệm Mộc Miên",
                email: "owner@example.com",
                role: "owner",
                created_at: "2026-01-01T00:00:00Z",
            },
            workspaces: [
                { workspace_id: "moc-mien-florist", name: "Mộc Miên Florist", owner_id: "owner-1", created_at: "2026-01-01T00:00:00Z" },
            ],
        });

        render(<StaffInboxPage />);

        fireEvent.change(await screen.findByLabelText("Tên đăng nhập"), {
            target: { value: "owner_mocmien" },
        });
        fireEvent.change(screen.getByLabelText("Mật khẩu"), {
            target: { value: "secret123" },
        });
        fireEvent.click(screen.getByRole("button", { name: "Đăng nhập" }));

        expect(await screen.findByText("Hoa giao bị héo")).toBeInTheDocument();
        expect(mockReplace).not.toHaveBeenCalled();

        const switcher = screen.getByRole("navigation", { name: "Chuyển đổi không gian làm việc" });
        expect(switcher.querySelector('a[href="/portal"]')).not.toBeNull();
        expect(switcher.querySelector('a[href="/staff/inbox"]')).toHaveAttribute("aria-current", "page");
    });

    it("keeps staff on /staff/inbox with StaffAuthGate visible after signing out", async () => {
        setupMatchMedia(true);
        mockLogout.mockResolvedValue(undefined);

        render(<StaffInboxPage />);

        await screen.findByText("Hoa giao bị héo");

        fireEvent.click(screen.getByRole("button", { name: /Nhân viên CSKH/i }));
        fireEvent.click(screen.getByRole("button", { name: "Đăng xuất" }));

        expect(await screen.findByRole("heading", { name: "Đăng nhập Staff Inbox" })).toBeInTheDocument();
        expect(mockLogout).toHaveBeenCalledTimes(1);
        expect(mockReplace).not.toHaveBeenCalled();
    });
    it("focuses the active tab search input on Cmd+K / Ctrl+K for both Ticket and Reviews tabs", async () => {
        setupMatchMedia(true);

        render(<StaffInboxPage />);

        await screen.findByText("Hoa giao bị héo");
        const ticketSearch = screen.getByLabelText("Tìm kiếm ticket");
        await waitFor(() => {
            fireEvent.keyDown(window, { key: "k", metaKey: true });
            expect(document.activeElement).toBe(ticketSearch);
        });

        // Switch to Duyệt phản hồi tab
        const reviewsTab = screen.getByRole("tab", { name: /Duyệt phản hồi/ });
        fireEvent.click(reviewsTab);

        const reviewSearch = await screen.findByLabelText("Tìm kiếm phản hồi chờ duyệt");
        await waitFor(() => {
            fireEvent.keyDown(window, { key: "k", ctrlKey: true });
            expect(document.activeElement).toBe(reviewSearch);
        });
    });

    it("polls tickets silently every 15s without flashing skeletons or resetting selection, and pauses when hidden", async () => {
        setupMatchMedia(true);
        vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });

        try {
            render(<StaffInboxPage />);

            await screen.findByText("Chi tiết cho TK-101");
            // Select TK-102 so we verify polling keeps selection
            const secondTicketBtn = screen.getByRole("button", { name: /Đổi giờ giao hoa/ });
            fireEvent.click(secondTicketBtn);
            await screen.findByText("Chi tiết cho TK-102");

            const callsBefore = mockListTickets.mock.calls.length;

            // Advance 15 seconds while visible -> triggers silent poll
            await act(async () => {
                await vi.advanceTimersByTimeAsync(15000);
            });

            expect(mockListTickets.mock.calls.length).toBe(callsBefore + 1);
            // Selection is preserved and no loading skeleton replaces the list
            expect(screen.getByText("Chi tiết cho TK-102")).toBeInTheDocument();
            expect(screen.queryByLabelText("Đang tải danh sách ticket...")).not.toBeInTheDocument();

            // Hide tab -> polling pauses
            const visibilitySpy = vi
                .spyOn(document, "visibilityState", "get")
                .mockReturnValue("hidden");
            const callsWhileHidden = mockListTickets.mock.calls.length;

            await act(async () => {
                await vi.advanceTimersByTimeAsync(15000);
            });

            expect(mockListTickets.mock.calls.length).toBe(callsWhileHidden);
            visibilitySpy.mockRestore();
        } finally {
            vi.useRealTimers();
        }
    });

    it("polls staffReviewService.count instead of list on the tickets tab and updates the pending badge", async () => {
        setupMatchMedia(true);
        mockCountReviews.mockResolvedValue({ pending: 7, total: 12 });

        render(<StaffInboxPage />);

        expect(await screen.findByLabelText("7 phản hồi chờ duyệt")).toBeInTheDocument();
        expect(mockCountReviews).toHaveBeenCalledWith("moc-mien-florist");
        expect(mockListReviews).not.toHaveBeenCalled();
    });
});

describe("StaffInboxPage mutation outcomes and queue recovery", () => {
    beforeEach(() => {
        vi.resetAllMocks();
        setupMatchMedia(true);
        mockGetCurrentUser.mockReturnValue({
            id: "staff-1",
            username: "staff_hoa",
            full_name: "Nhân viên CSKH",
            email: "staff@example.com",
            role: "staff",
        });
        mockGetToken.mockImplementation(() => (mockGetCurrentUser() ? "staff-token" : null));
        mockGetMe.mockImplementation(async () => mockGetCurrentUser());
        mockGetWorkspaces.mockResolvedValue([
            { workspace_id: "moc-mien-florist", name: "Mộc Miên Florist" },
            { workspace_id: "iron-viet-fitness", name: "Iron Việt Fitness" },
        ]);
        mockGetActiveWorkspaceId.mockReturnValue("moc-mien-florist");
        mockListReviews.mockResolvedValue({
            notModified: false,
            items: [],
            total: 0,
            pendingCount: 0,
            etag: null,
        });
        mockCountReviews.mockResolvedValue({ pending: 0, total: 0 });
        mockListTickets.mockResolvedValue({
            tickets: SAMPLE_TICKETS,
            counts: { open: 1, in_progress: 1 },
        });
        mockGetTicketDetail.mockImplementation((_ws: string, ticketId: string) => {
            const found = SAMPLE_TICKETS.find((t) => t.ticket_id === ticketId) ?? SAMPLE_TICKETS[0];
            return Promise.resolve(makeDetail(found));
        });
    });

    afterEach(() => {
        vi.useRealTimers();
        vi.restoreAllMocks();
    });

    it("keeps reply message and notifyCustomer on API failure, then clears message and shows success toast on retry", async () => {
        mockReplyToTicket
            .mockRejectedValueOnce(new Error("Mất kết nối mạng"))
            .mockResolvedValueOnce(undefined);

        render(<StaffInboxPage />);
        await screen.findByText("Chi tiết cho TK-101");

        const replyBox = screen.getByPlaceholderText(
            "Nhập nội dung phản hồi gửi khách..."
        ) as HTMLTextAreaElement;
        const notifyCheckbox = screen.getByLabelText(
            "Gửi ngay cho khách (widget/Messenger trong 24h)"
        ) as HTMLInputElement;

        fireEvent.change(replyBox, { target: { value: "Shop sẽ đổi bó hoa mới ngay chiều nay ạ." } });
        fireEvent.click(notifyCheckbox);
        expect(notifyCheckbox.checked).toBe(false);

        fireEvent.click(screen.getByRole("button", { name: "Gửi phản hồi" }));

        expect(await screen.findByText("Mất kết nối mạng")).toBeInTheDocument();
        expect(replyBox.value).toBe("Shop sẽ đổi bó hoa mới ngay chiều nay ạ.");
        expect(notifyCheckbox.checked).toBe(false);

        // Retry succeeds -> clears message and shows success toast
        fireEvent.click(screen.getByRole("button", { name: "Gửi phản hồi" }));

        await waitFor(() => {
            expect(replyBox.value).toBe("");
        });
        expect(await screen.findByText("Đã gửi phản hồi cho khách.")).toBeInTheDocument();
    });

    it("keeps transition note, selectedTarget, and notifyCustomer on failure, then resets note and target on success", async () => {
        mockTransitionTicket
            .mockRejectedValueOnce(new Error("Lỗi máy chủ khi cập nhật"))
            .mockResolvedValueOnce({ ...SAMPLE_TICKETS[0], status: "in_progress" });

        render(<StaffInboxPage />);
        await screen.findByText("Chi tiết cho TK-101");

        const targetButton = screen.getByRole("button", { name: /Tiếp nhận \/ Xử lý/ });
        const noteBox = screen.getByPlaceholderText(
            "Ghi chú chuyển trạng thái (tuỳ chọn)…"
        ) as HTMLTextAreaElement;
        const notifyCheckbox = screen.getByLabelText(
            "Báo cho khách biết về thay đổi này"
        ) as HTMLInputElement;

        fireEvent.click(targetButton);
        fireEvent.change(noteBox, { target: { value: "Đã liên hệ shipper xác nhận" } });
        fireEvent.click(notifyCheckbox);
        expect(notifyCheckbox.checked).toBe(false);

        fireEvent.click(screen.getByRole("button", { name: "Cập nhật tiến độ ticket" }));

        expect(await screen.findByText("Lỗi máy chủ khi cập nhật")).toBeInTheDocument();
        expect(noteBox.value).toBe("Đã liên hệ shipper xác nhận");
        expect(targetButton).toHaveAttribute("aria-pressed", "true");
        expect(notifyCheckbox.checked).toBe(false);

        // Retry succeeds -> resets note and selectedTarget
        fireEvent.click(screen.getByRole("button", { name: "Cập nhật tiến độ ticket" }));

        await waitFor(() => {
            expect(noteBox.value).toBe("");
            expect(targetButton).toHaveAttribute("aria-pressed", "false");
        });
    });

    it("reloads ticket list from header Refresh button even when selectedTicketId is null", async () => {
        mockListTickets
            .mockResolvedValueOnce({ tickets: [], counts: {} })
            .mockResolvedValueOnce({
                tickets: SAMPLE_TICKETS,
                counts: { open: 1, in_progress: 1 },
            });

        render(<StaffInboxPage />);

        await waitFor(() => {
            expect(mockListTickets).toHaveBeenCalledTimes(1);
            expect(
                screen.getByText("Không tìm thấy ticket nào phù hợp với bộ lọc.")
            ).toBeInTheDocument();
        });

        fireEvent.click(screen.getByRole("button", { name: "Làm mới danh sách ticket" }));

        expect(await screen.findByText("Hoa giao bị héo")).toBeInTheDocument();
        expect(mockListTickets).toHaveBeenCalledTimes(2);
    });

    it("keeps inline queue error and Retry visible after 7s error toast auto-dismisses, and recovers on Retry", async () => {
        vi.useFakeTimers({ shouldAdvanceTime: true });
        mockListTickets
            .mockRejectedValueOnce(new Error("Máy chủ tạm thời gián đoạn"))
            .mockResolvedValueOnce({
                tickets: SAMPLE_TICKETS,
                counts: { open: 1, in_progress: 1 },
            });

        render(<StaffInboxPage />);

        // Both the toast and the inline queue alert appear initially
        await waitFor(() => {
            const queue = screen.getByRole("region", { name: "Hàng đợi ticket" });
            expect(within(queue).getByRole("alert")).toHaveTextContent("Máy chủ tạm thời gián đoạn");
        });
        expect(
            screen.queryByText("Không tìm thấy ticket nào phù hợp với bộ lọc.")
        ).not.toBeInTheDocument();

        // Advance past the 7000ms error toast auto-dismiss timeout
        act(() => {
            vi.advanceTimersByTime(7500);
        });

        // Inline error panel and Retry button remain visible inside TicketQueue
        const queue = screen.getByRole("region", { name: "Hàng đợi ticket" });
        const inlineAlert = within(queue).getByRole("alert");
        expect(inlineAlert).toHaveTextContent("Máy chủ tạm thời gián đoạn");
        const retryButton = within(inlineAlert).getByRole("button", { name: "Thử lại" });

        fireEvent.click(retryButton);

        expect(await screen.findByText("Hoa giao bị héo")).toBeInTheDocument();
        expect(within(queue).queryByRole("alert")).not.toBeInTheDocument();
        expect(mockListTickets).toHaveBeenCalledTimes(2);
    });
});

describe("StaffInboxPage shared workspace review SSE and fallback polling", () => {
    beforeEach(() => {
        vi.resetAllMocks();
        window.history.replaceState(null, "", "/staff/inbox");
        Object.defineProperty(document, "visibilityState", {
            configurable: true,
            value: "visible",
        });
        setupMatchMedia(true);
        mockGetCurrentUser.mockReturnValue({
            id: "staff-1",
            username: "staff_hoa",
            full_name: "Nhân viên CSKH",
            email: "staff@example.com",
            role: "staff",
        });
        mockGetToken.mockImplementation(() => (mockGetCurrentUser() ? "staff-token" : null));
        mockGetMe.mockImplementation(async () => mockGetCurrentUser());
        mockGetWorkspaces.mockResolvedValue([
            { workspace_id: "moc-mien-florist", name: "Mộc Miên Florist" },
        ]);
        mockGetActiveWorkspaceId.mockReturnValue("moc-mien-florist");
        mockListTickets.mockResolvedValue({
            tickets: SAMPLE_TICKETS,
            counts: { open: 1, in_progress: 1 },
        });
        mockGetTicketDetail.mockResolvedValue(makeDetail(SAMPLE_TICKETS[0]));
        mockCountReviews.mockResolvedValue({ pending: 0, total: 0 });
        mockListReviews.mockResolvedValue({
            notModified: false,
            items: [],
            total: 0,
            pendingCount: 0,
            etag: 'W/"initial"',
        });
    });

    afterEach(() => {
        vi.useRealTimers();
        vi.restoreAllMocks();
        Object.defineProperty(document, "visibilityState", {
            configurable: true,
            value: "visible",
        });
    });

    it("shares one workspace SSE stream across tickets and reviews tabs with zero periodic polling while connected", async () => {
        let capturedOnEvent: ((ev: import("@/types/staffReview").StaffReviewEvent) => void) | undefined;
        let capturedOnOpen: (() => void) | undefined;
        let capturedOnError: ((err: unknown) => void) | undefined;

        mockSubscribeReviewEvents.mockImplementation((_ws, onEvent, options) => {
            capturedOnEvent = onEvent;
            capturedOnOpen = options?.onOpen;
            capturedOnError = options?.onError;
            return new Promise<void>(() => {});
        });

        render(<StaffInboxPage />);

        await waitFor(() => {
            expect(mockSubscribeReviewEvents).toHaveBeenCalledTimes(1);
        });

        // Mark SSE connected and push initial snapshot
        act(() => {
            capturedOnOpen?.();
            capturedOnEvent?.({
                type: "snapshot",
                workspace_id: "moc-mien-florist",
                pending: 2,
                total: 5,
            });
        });

        expect(await screen.findByLabelText("2 phản hồi chờ duyệt")).toBeInTheDocument();

        vi.useFakeTimers();
        mockCountReviews.mockClear();

        // Advance 45s on tickets tab while SSE is connected -> ZERO count polling
        await act(async () => {
            await vi.advanceTimersByTimeAsync(45000);
        });
        expect(mockCountReviews).not.toHaveBeenCalled();

        // New review event updates badge immediately without HTTP poll
        act(() => {
            capturedOnEvent?.({
                type: "review_created",
                workspace_id: "moc-mien-florist",
                review_id: "rv-new-1",
                status: "pending",
                pending: 3,
                total: 6,
            });
        });
        expect(screen.getByLabelText("3 phản hồi chờ duyệt")).toBeInTheDocument();

        // Switch to reviews tab -> still uses the SAME single workspace SSE stream
        fireEvent.click(screen.getByRole("tab", { name: /Duyệt phản hồi/ }));
        await act(async () => {
            await Promise.resolve();
            await Promise.resolve();
        });
        expect(mockSubscribeReviewEvents).toHaveBeenCalledTimes(1);
        const listCallsAfterMount = mockListReviews.mock.calls.length;

        // Advance 20s on reviews tab while SSE is connected -> ZERO 5s polling
        await act(async () => {
            await vi.advanceTimersByTimeAsync(20000);
        });
        expect(mockListReviews).toHaveBeenCalledTimes(listCallsAfterMount);

        // SSE review_created pushes immediate panel refresh
        act(() => {
            capturedOnEvent?.({
                type: "review_created",
                workspace_id: "moc-mien-florist",
                review_id: "rv-new-2",
                status: "pending",
                pending: 4,
                total: 7,
            });
        });
        await act(async () => {
            await Promise.resolve();
        });
        expect(mockListReviews).toHaveBeenCalledTimes(listCallsAfterMount + 1);

        // SSE disconnect triggers visibility-guarded 5s fallback polling; hidden tab pauses it
        Object.defineProperty(document, "visibilityState", {
            configurable: true,
            value: "hidden",
        });
        act(() => {
            capturedOnError?.(new Error("dropped"));
        });
        await act(async () => {
            await vi.advanceTimersByTimeAsync(10000);
        });
        expect(mockListReviews).toHaveBeenCalledTimes(listCallsAfterMount + 1);

        // Visible tab resumes fallback polling
        Object.defineProperty(document, "visibilityState", {
            configurable: true,
            value: "visible",
        });
        await act(async () => {
            document.dispatchEvent(new Event("visibilitychange"));
            await Promise.resolve();
        });
        expect(mockListReviews).toHaveBeenCalledTimes(listCallsAfterMount + 2);

        // Reconnecting SSE stops fallback polling
        act(() => {
            capturedOnOpen?.();
        });
        await act(async () => {
            await vi.advanceTimersByTimeAsync(15000);
        });
        expect(mockListReviews).toHaveBeenCalledTimes(listCallsAfterMount + 2);
    });

    it("pauses review SSE when hidden, resumes immediately on visible, and stops reconnecting on HTTP 401/403", async () => {
        vi.useFakeTimers();
        const { SseHttpError } = await import("@/utils/managedSse");
        const signals: AbortSignal[] = [];

        mockSubscribeReviewEvents.mockImplementation((_ws, _onEvent, options) => {
            if (options?.signal) signals.push(options.signal);
            if (signals.length === 1) {
                options?.onOpen?.();
                return new Promise<void>(() => {});
            }
            options?.onError?.(new SseHttpError("Unauthorized", 401));
            return Promise.resolve();
        });

        render(<StaffInboxPage />);
        await act(async () => {
            await Promise.resolve();
            await Promise.resolve();
        });
        expect(mockSubscribeReviewEvents).toHaveBeenCalledTimes(1);

        // Hide tab -> aborts active stream, 0 reconnects while hidden
        Object.defineProperty(document, "visibilityState", {
            configurable: true,
            value: "hidden",
        });
        act(() => {
            document.dispatchEvent(new Event("visibilitychange"));
        });
        expect(signals[0]?.aborted).toBe(true);

        await act(async () => {
            await vi.advanceTimersByTimeAsync(30000);
        });
        expect(mockSubscribeReviewEvents).toHaveBeenCalledTimes(1);

        // Show tab -> reconnects immediately, receives terminal 401 -> stops reconnecting
        Object.defineProperty(document, "visibilityState", {
            configurable: true,
            value: "visible",
        });
        await act(async () => {
            document.dispatchEvent(new Event("visibilitychange"));
            await Promise.resolve();
            await Promise.resolve();
        });
        expect(mockSubscribeReviewEvents).toHaveBeenCalledTimes(2);

        await act(async () => {
            await vi.advanceTimersByTimeAsync(120000);
        });
        expect(mockSubscribeReviewEvents).toHaveBeenCalledTimes(2);
    });
});

describe("StaffInboxPage startup profile hydration via authService.getMe()", () => {
    beforeEach(() => {
        vi.resetAllMocks();
        setupMatchMedia(true);
        mockGetToken.mockReturnValue("staff-token");
        mockGetCurrentUser.mockReturnValue({
            user_id: "staff-1",
            username: "staff_hoa",
            full_name: "Tên Cũ Đã Lưu",
            email: "staff@example.com",
            role: "staff",
            created_at: "2026-01-01T00:00:00Z",
        });
        mockGetWorkspaces.mockResolvedValue([
            { workspace_id: "moc-mien-florist", name: "Mộc Miên Florist" },
        ]);
        mockGetActiveWorkspaceId.mockReturnValue("moc-mien-florist");
        mockListTickets.mockResolvedValue({
            tickets: SAMPLE_TICKETS,
            counts: { open: 1, in_progress: 1 },
        });
        mockGetTicketDetail.mockResolvedValue(makeDetail(SAMPLE_TICKETS[0]));
        mockCountReviews.mockResolvedValue({ pending: 0, total: 0 });
        mockListReviews.mockResolvedValue({
            notModified: false,
            items: [],
            total: 0,
            pendingCount: 0,
            etag: null,
        });
    });

    it("hydrates refreshed staff full_name from authService.getMe() on mount", async () => {
        mockGetMe.mockResolvedValueOnce({
            user_id: "staff-1",
            username: "staff_hoa",
            full_name: "Nguyễn Thị Hoa Mới",
            email: "staff@example.com",
            role: "staff",
            created_at: "2026-01-01T00:00:00Z",
        });

        render(<StaffInboxPage />);

        expect(
            await screen.findByRole("button", { name: /Nguyễn Thị Hoa Mới/i })
        ).toBeInTheDocument();
        expect(mockGetMe).toHaveBeenCalledTimes(1);
    });

    it("clears stale cached session and renders StaffAuthGate when getMe() rejects", async () => {
        mockGetMe.mockRejectedValueOnce(new Error("Session expired"));

        render(<StaffInboxPage />);

        await waitFor(() => {
            expect(mockClearSession).toHaveBeenCalledTimes(1);
        });
        expect(
            await screen.findByRole("heading", { name: "Đăng nhập Staff Inbox" })
        ).toBeInTheDocument();
    });
});

describe("StaffInboxPage offset pagination", () => {
    const PAGE_2_TICKET: StaffTicketSummary = {
        ticket_id: "TK-201",
        workspace_id: "moc-mien-florist",
        category: "order_problem",
        priority: "high",
        priority_reason: "high",
        summary: "Đơn hàng trang 2 bị thiếu thiệp",
        status: "open",
        status_label: "Mới tiếp nhận",
        channel: "widget",
        customer_ref: "0909111222",
        customer_phone: "0909111222",
        created_at: "2026-01-01T07:00:00+07:00",
        updated_at: "2026-01-01T07:00:00+07:00",
    };

    beforeEach(() => {
        vi.resetAllMocks();
        window.history.replaceState(null, "", "/staff/inbox");
        setupMatchMedia(true);
        mockGetCurrentUser.mockReturnValue({
            id: "staff-1",
            username: "staff_hoa",
            full_name: "Nhân viên CSKH",
            email: "staff@example.com",
            role: "staff",
        });
        mockGetToken.mockImplementation(() => (mockGetCurrentUser() ? "staff-token" : null));
        mockGetMe.mockImplementation(async () => mockGetCurrentUser());
        mockGetWorkspaces.mockResolvedValue([
            { workspace_id: "moc-mien-florist", name: "Mộc Miên Florist" },
            { workspace_id: "iron-viet-fitness", name: "Iron Việt Fitness" },
        ]);
        mockGetActiveWorkspaceId.mockReturnValue("moc-mien-florist");
        mockListReviews.mockResolvedValue({
            notModified: false,
            items: [],
            total: 0,
            pendingCount: 0,
            etag: null,
        });
        mockCountReviews.mockResolvedValue({ pending: 0, total: 0 });
        mockGetTicketDetail.mockImplementation((_ws: string, ticketId: string) => {
            const all = [...SAMPLE_TICKETS, PAGE_2_TICKET];
            const found = all.find((t) => t.ticket_id === ticketId) ?? SAMPLE_TICKETS[0];
            return Promise.resolve(makeDetail(found));
        });
    });

    afterEach(() => {
        vi.restoreAllMocks();
    });

    it("loads with limit=50 and offset=0, navigates to page 2 selecting its first ticket, and resets offset on filter changes", async () => {
        mockListTickets.mockImplementation((_ws: string, params: { offset?: number }) => {
            if (params.offset === 50) {
                return Promise.resolve({
                    tickets: [PAGE_2_TICKET],
                    total: 51,
                    counts: { open: 51 },
                });
            }
            return Promise.resolve({
                tickets: SAMPLE_TICKETS,
                total: 51,
                counts: { open: 51 },
            });
        });

        render(<StaffInboxPage />);

        expect(await screen.findByText("Hàng đợi Ticket (51)")).toBeInTheDocument();
        expect(mockListTickets).toHaveBeenCalledWith(
            "moc-mien-florist",
            {
                status: null,
                priority: null,
                search: "",
                limit: 50,
                offset: 0,
            },
            { signal: expect.any(AbortSignal) }
        );

        const nav = screen.getByRole("navigation", { name: "Phân trang hàng đợi ticket" });
        expect(within(nav).getByText("1–50 / 51")).toBeInTheDocument();

        const callsBeforeNext = mockListTickets.mock.calls.length;
        fireEvent.click(within(nav).getByRole("button", { name: "Trang sau" }));

        expect(await screen.findByText("Chi tiết cho TK-201")).toBeInTheDocument();
        expect(mockListTickets).toHaveBeenCalledTimes(callsBeforeNext + 1);
        expect(mockListTickets).toHaveBeenLastCalledWith(
            "moc-mien-florist",
            {
                status: null,
                priority: null,
                search: "",
                limit: 50,
                offset: 50,
            },
            { signal: expect.any(AbortSignal) }
        );
        expect(within(nav).getByText("51–51 / 51")).toBeInTheDocument();

        // Changing status filter resets offset to 0
        const statusGroup = screen.getByRole("group", { name: "Lọc theo trạng thái" });
        fireEvent.click(within(statusGroup).getByRole("button", { name: /^Mới/ }));

        await waitFor(() => {
            expect(mockListTickets).toHaveBeenLastCalledWith(
                "moc-mien-florist",
                {
                    status: "open",
                    priority: null,
                    search: "",
                    limit: 50,
                    offset: 0,
                },
                { signal: expect.any(AbortSignal) }
            );
        });
    });

    it("clamps offset back to the previous page when a status transition removes the final item on page 2", async () => {
        let transitioned = false;
        mockListTickets.mockImplementation((_ws: string, params: { offset?: number }) => {
            if (!transitioned) {
                if (params.offset === 50) {
                    return Promise.resolve({
                        tickets: [PAGE_2_TICKET],
                        total: 51,
                        counts: { open: 51 },
                    });
                }
                return Promise.resolve({
                    tickets: SAMPLE_TICKETS,
                    total: 51,
                    counts: { open: 51 },
                });
            }
            // After transitioning the 51st item, only 50 open items remain
            if (params.offset === 50) {
                return Promise.resolve({
                    tickets: [],
                    total: 50,
                    counts: { open: 50 },
                });
            }
            return Promise.resolve({
                tickets: SAMPLE_TICKETS,
                total: 50,
                counts: { open: 50 },
            });
        });
        mockTransitionTicket.mockImplementation(async () => {
            transitioned = true;
            return { ...PAGE_2_TICKET, status: "in_progress" };
        });

        render(<StaffInboxPage />);
        await screen.findByText("Hàng đợi Ticket (51)");

        // Go to page 2
        const nav = screen.getByRole("navigation", { name: "Phân trang hàng đợi ticket" });
        fireEvent.click(within(nav).getByRole("button", { name: "Trang sau" }));
        await screen.findByText("Chi tiết cho TK-201");

        // Transition the sole ticket on page 2
        fireEvent.click(screen.getByRole("button", { name: /Tiếp nhận \/ Xử lý/ }));
        fireEvent.click(screen.getByRole("button", { name: "Cập nhật tiến độ ticket" }));

        // Offset clamps back to 0 and loads page 1
        await waitFor(() => {
            expect(mockListTickets).toHaveBeenLastCalledWith(
                "moc-mien-florist",
                {
                    status: null,
                    priority: null,
                    search: "",
                    limit: 50,
                    offset: 0,
                },
                { signal: expect.any(AbortSignal) }
            );
            expect(screen.getByText("Hàng đợi Ticket (50)")).toBeInTheDocument();
        });
        expect(await screen.findByText("Chi tiết cho TK-101")).toBeInTheDocument();
        expect(
            screen.queryByRole("navigation", { name: "Phân trang hàng đợi ticket" })
        ).not.toBeInTheDocument();
    });
});

describe("StaffInboxPage search debounce, request cancellation, and overlap-guarded polling", () => {
    beforeEach(() => {
        vi.resetAllMocks();
        window.history.replaceState(null, "", "/staff/inbox");
        Object.defineProperty(document, "visibilityState", {
            configurable: true,
            value: "visible",
        });
        setupMatchMedia(true);
        mockGetCurrentUser.mockReturnValue({
            id: "staff-1",
            username: "staff_hoa",
            full_name: "Nhân viên CSKH",
            email: "staff@example.com",
            role: "staff",
        });
        mockGetToken.mockImplementation(() => (mockGetCurrentUser() ? "staff-token" : null));
        mockGetMe.mockImplementation(async () => mockGetCurrentUser());
        mockGetWorkspaces.mockResolvedValue([
            { workspace_id: "moc-mien-florist", name: "Mộc Miên Florist" },
            { workspace_id: "iron-viet-fitness", name: "Iron Việt Fitness" },
        ]);
        mockGetActiveWorkspaceId.mockReturnValue("moc-mien-florist");
        mockListReviews.mockResolvedValue({
            notModified: false,
            items: [],
            total: 0,
            pendingCount: 0,
            etag: null,
        });
        mockCountReviews.mockResolvedValue({ pending: 0, total: 0 });
        mockListTickets.mockResolvedValue({
            tickets: SAMPLE_TICKETS,
            total: SAMPLE_TICKETS.length,
            counts: { open: 1, in_progress: 1 },
        });
        mockGetTicketDetail.mockImplementation((_ws: string, ticketId: string) => {
            const found = SAMPLE_TICKETS.find((t) => t.ticket_id === ticketId) ?? SAMPLE_TICKETS[0];
            return Promise.resolve(makeDetail(found));
        });
    });

    afterEach(() => {
        vi.useRealTimers();
        vi.restoreAllMocks();
        Object.defineProperty(document, "visibilityState", {
            configurable: true,
            value: "visible",
        });
    });

    it("debounces multi-character search typing into a single listTickets request and cancels pending debounce on clear", async () => {
        render(<StaffInboxPage />);
        await screen.findByText("Chi tiết cho TK-101");

        vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval"] });

        const searchInput = screen.getByLabelText("Tìm kiếm ticket") as HTMLInputElement;
        const callsAfterMount = mockListTickets.mock.calls.length;

        // Type an 8-character query one character at a time (50ms apart)
        const query = "hoa hong";
        for (let i = 1; i <= query.length; i++) {
            fireEvent.change(searchInput, { target: { value: query.slice(0, i) } });
            expect(searchInput.value).toBe(query.slice(0, i));
            await act(async () => {
                await vi.advanceTimersByTimeAsync(50);
            });
        }

        // Still within 300ms of last keystroke -> no search request fired yet
        expect(mockListTickets).toHaveBeenCalledTimes(callsAfterMount);

        // Advance past the 300ms debounce window -> exactly 1 request for full query
        await act(async () => {
            await vi.advanceTimersByTimeAsync(250);
        });

        expect(mockListTickets).toHaveBeenCalledTimes(callsAfterMount + 1);
        expect(mockListTickets).toHaveBeenLastCalledWith(
            "moc-mien-florist",
            {
                status: null,
                priority: null,
                search: "hoa hong",
                limit: 50,
                offset: 0,
            },
            { signal: expect.any(AbortSignal) }
        );

        // Clearing immediately refetches search="" without waiting 300ms
        fireEvent.click(screen.getByRole("button", { name: "Xoá từ khoá tìm kiếm" }));
        await act(async () => {
            await Promise.resolve();
        });
        expect(searchInput.value).toBe("");
        expect(mockListTickets).toHaveBeenCalledTimes(callsAfterMount + 2);
        expect(mockListTickets).toHaveBeenLastCalledWith(
            "moc-mien-florist",
            {
                status: null,
                priority: null,
                search: "",
                limit: 50,
                offset: 0,
            },
            { signal: expect.any(AbortSignal) }
        );

        // Typing then clearing before 300ms cancels the pending timer with no stale query
        const callsAfterClear = mockListTickets.mock.calls.length;
        fireEvent.change(searchInput, { target: { value: "stale" } });
        fireEvent.change(searchInput, { target: { value: "" } });
        await act(async () => {
            await vi.advanceTimersByTimeAsync(500);
        });
        expect(mockListTickets).toHaveBeenCalledTimes(callsAfterClear);
    });

    it("cancels pending search debounce and resets search term on workspace switch", async () => {
        render(<StaffInboxPage />);
        await screen.findByText("Chi tiết cho TK-101");

        vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval"] });

        const searchInput = screen.getByLabelText("Tìm kiếm ticket") as HTMLInputElement;
        fireEvent.change(searchInput, { target: { value: "pending-query" } });

        // Switch workspace before the 300ms debounce settles
        const workspaceSelect = screen.getByLabelText("Chọn không gian làm việc");
        fireEvent.change(workspaceSelect, { target: { value: "iron-viet-fitness" } });

        await act(async () => {
            await vi.advanceTimersByTimeAsync(500);
        });

        expect(searchInput.value).toBe("");
        const ironCalls = mockListTickets.mock.calls.filter(
            (call) => call[0] === "iron-viet-fitness"
        );
        expect(ironCalls).toHaveLength(1);
        expect(ironCalls[0][1]).toMatchObject({ search: "", offset: 0 });
    });

    it("aborts superseded in-flight listTickets requests without surfacing AbortError", async () => {
        const signals: AbortSignal[] = [];
        let rejectPendingSearch: ((err: unknown) => void) | undefined;

        mockListTickets
            .mockResolvedValueOnce({
                tickets: SAMPLE_TICKETS,
                total: 2,
                counts: { open: 1, in_progress: 1 },
            })
            .mockImplementationOnce((_ws, _params, options?: { signal?: AbortSignal }) => {
                if (options?.signal) signals.push(options.signal);
                return new Promise((_resolve, reject) => {
                    rejectPendingSearch = reject;
                });
            })
            .mockImplementationOnce((_ws, _params, options?: { signal?: AbortSignal }) => {
                if (options?.signal) signals.push(options.signal);
                return Promise.resolve({
                    tickets: [SAMPLE_TICKETS[1]],
                    total: 1,
                    counts: { in_progress: 1 },
                });
            });

        const { unmount } = render(<StaffInboxPage />);
        await screen.findByText("Chi tiết cho TK-101");

        // Trigger filter 1 (stays in flight)
        const statusGroup = screen.getByRole("group", { name: "Lọc theo trạng thái" });
        fireEvent.click(within(statusGroup).getByRole("button", { name: /^Mới/ }));

        await waitFor(() => {
            expect(signals).toHaveLength(1);
        });
        expect(signals[0].aborted).toBe(false);

        // Supersede with filter 2 -> aborts request 1
        fireEvent.click(within(statusGroup).getByRole("button", { name: /^Đang xử lý/ }));

        await waitFor(() => {
            expect(signals).toHaveLength(2);
        });
        expect(signals[0].aborted).toBe(true);
        expect(signals[1].aborted).toBe(false);

        // Rejecting the aborted request with AbortError must not set listError or error toast
        await act(async () => {
            rejectPendingSearch?.(new DOMException("The operation was aborted.", "AbortError"));
            await Promise.resolve();
        });

        const queue = screen.getByRole("region", { name: "Hàng đợi ticket" });
        expect(within(queue).queryByRole("alert")).not.toBeInTheDocument();
        expect(within(queue).getByText("Đổi giờ giao hoa")).toBeInTheDocument();

        // Unmounting while a request is in flight aborts its signal
        let unmountSignal: AbortSignal | undefined;
        mockListTickets.mockImplementationOnce((_ws, _params, options?: { signal?: AbortSignal }) => {
            unmountSignal = options?.signal;
            return new Promise(() => {});
        });
        fireEvent.click(screen.getByRole("button", { name: "Làm mới danh sách ticket" }));
        await waitFor(() => {
            expect(unmountSignal).toBeDefined();
        });
        expect(unmountSignal?.aborted).toBe(false);
        unmount();
        expect(unmountSignal?.aborted).toBe(true);
    });

    it("guards 15s polling against overlapping polls, active user searches, and filter resets", async () => {
        vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });

        render(<StaffInboxPage />);
        await screen.findByText("Chi tiết cho TK-101");

        // 1. Overlap guard: slow silent poll still pending across the next 15s tick
        let resolveSlowPoll: ((val: unknown) => void) | undefined;
        mockListTickets.mockImplementationOnce(
            () =>
                new Promise((resolve) => {
                    resolveSlowPoll = resolve;
                })
        );

        const callsBeforePoll = mockListTickets.mock.calls.length;
        await act(async () => {
            await vi.advanceTimersByTimeAsync(15000);
        });
        expect(mockListTickets).toHaveBeenCalledTimes(callsBeforePoll + 1);

        // Another 15s passes while first poll is still in flight -> skipped!
        await act(async () => {
            await vi.advanceTimersByTimeAsync(15000);
        });
        expect(mockListTickets).toHaveBeenCalledTimes(callsBeforePoll + 1);

        // Resolve the slow poll -> next 15s tick resumes normally
        await act(async () => {
            resolveSlowPoll?.({
                tickets: SAMPLE_TICKETS,
                total: 2,
                counts: { open: 1, in_progress: 1 },
            });
            await Promise.resolve();
        });

        // 2. Active user fetch is never aborted by a polling tick and isLoadingList is not stranded
        let activeUserSignal: AbortSignal | undefined;
        let resolveUserFetch: ((val: unknown) => void) | undefined;
        mockListTickets.mockImplementationOnce((_ws, _params, options?: { signal?: AbortSignal }) => {
            activeUserSignal = options?.signal;
            return new Promise((resolve) => {
                resolveUserFetch = resolve;
            });
        });

        const statusGroup = screen.getByRole("group", { name: "Lọc theo trạng thái" });
        fireEvent.click(within(statusGroup).getByRole("button", { name: /^Mới/ }));
        const callsAfterFilter = mockListTickets.mock.calls.length;
        expect(activeUserSignal?.aborted).toBe(false);

        // Advance 15s while user filter fetch is still in flight -> poll skips, signal stays intact
        await act(async () => {
            await vi.advanceTimersByTimeAsync(15000);
        });
        expect(mockListTickets).toHaveBeenCalledTimes(callsAfterFilter);
        expect(activeUserSignal?.aborted).toBe(false);

        // Complete user filter fetch -> loading clears cleanly
        await act(async () => {
            resolveUserFetch?.({
                tickets: [SAMPLE_TICKETS[0]],
                total: 1,
                counts: { open: 1 },
            });
            await Promise.resolve();
        });
        expect(screen.queryByLabelText("Đang tải danh sách ticket...")).not.toBeInTheDocument();

        // 3. Stable interval: changing filter at t=10s does NOT reset the 15s poll timer
        const callsBeforeStableCheck = mockListTickets.mock.calls.length;
        await act(async () => {
            await vi.advanceTimersByTimeAsync(10000);
        });
        expect(mockListTickets).toHaveBeenCalledTimes(callsBeforeStableCheck);

        // Change filter at t=10s -> 1 immediate filter fetch
        fireEvent.click(within(statusGroup).getByRole("button", { name: /^Tất cả/ }));
        await act(async () => {
            await Promise.resolve();
        });
        expect(mockListTickets).toHaveBeenCalledTimes(callsBeforeStableCheck + 1);

        // Only 5s more (total 15s since last tick) -> silent poll fires without timer reset
        await act(async () => {
            await vi.advanceTimersByTimeAsync(5000);
        });
        expect(mockListTickets).toHaveBeenCalledTimes(callsBeforeStableCheck + 2);
    });
});
