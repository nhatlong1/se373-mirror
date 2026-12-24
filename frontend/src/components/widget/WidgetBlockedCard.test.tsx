import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { HOST_EVENTS, UI_LABELS, UI_TEXT } from "@/config/constants";
import { WidgetBlockedCard } from "./WidgetBlockedCard";

function mockEmbeddedParent() {
  const postMessage = vi.fn();
  const fakeParent = { postMessage } as unknown as Window;
  Object.defineProperty(window, "parent", {
    value: fakeParent,
    configurable: true,
    writable: true,
  });
  return { fakeParent, postMessage };
}

describe("WidgetBlockedCard", () => {
  const originalParent = window.parent;

  afterEach(() => {
    Object.defineProperty(window, "parent", {
      value: originalParent,
      configurable: true,
      writable: true,
    });
    vi.restoreAllMocks();
  });

  it("starts minimized as WidgetLauncher without posting HOST_EVENTS.EXPAND on mount", () => {
    const { postMessage } = mockEmbeddedParent();
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});

    render(
      <WidgetBlockedCard debugMessage="[BizCare Widget] Blocked (status=401, host_domain=evil.example): invalid key" />
    );

    expect(postMessage).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: UI_TEXT.OPEN_CHAT })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByText(/401/)).toBeNull();
    expect(screen.queryByText(/evil\.example/)).toBeNull();
    expect(warnSpy).toHaveBeenCalledTimes(1);
    expect(warnSpy).toHaveBeenCalledWith(
      "[BizCare Widget] Blocked (status=401, host_domain=evil.example): invalid key"
    );
  });

  it("expands on launcher click, shows plain Vietnamese copy, and minimizes on close", () => {
    const { postMessage } = mockEmbeddedParent();

    render(<WidgetBlockedCard />);

    const launcher = screen.getByRole("button", { name: UI_TEXT.OPEN_CHAT });
    fireEvent.click(launcher);

    expect(postMessage).toHaveBeenCalledTimes(1);
    expect(postMessage).toHaveBeenCalledWith({ type: HOST_EVENTS.EXPAND }, "*");

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent(UI_TEXT.BLOCKED_TITLE);
    expect(alert).toHaveTextContent(UI_TEXT.BLOCKED_DETAIL);
    expect(screen.getByRole("button", { name: UI_TEXT.BLOCKED_RETRY })).toBeInTheDocument();

    const headerClose = screen.getByRole("button", { name: UI_TEXT.MINIMIZE });
    expect(document.activeElement).toBe(headerClose);
    fireEvent.click(headerClose);

    expect(postMessage).toHaveBeenCalledTimes(2);
    expect(postMessage).toHaveBeenLastCalledWith({ type: HOST_EVENTS.MINIMIZE }, "*");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(document.activeElement).toBe(launcher);
  });

  it("closes via the footer dismiss button and Escape key", () => {
    const { postMessage } = mockEmbeddedParent();

    render(<WidgetBlockedCard />);

    const launcher = screen.getByRole("button", { name: UI_TEXT.OPEN_CHAT });
    fireEvent.click(launcher);
    expect(screen.getByRole("alert")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: UI_LABELS.CLOSE }));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(postMessage).toHaveBeenLastCalledWith({ type: HOST_EVENTS.MINIMIZE }, "*");

    fireEvent.click(launcher);
    expect(screen.getByRole("alert")).toBeInTheDocument();

    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("alert")).toBeNull();
    expect(postMessage).toHaveBeenLastCalledWith({ type: HOST_EVENTS.MINIMIZE }, "*");
  });

  it("invokes retry callback when clicking the retry button", () => {
    const onRetry = vi.fn();
    render(<WidgetBlockedCard onRetry={onRetry} />);

    fireEvent.click(screen.getByRole("button", { name: UI_TEXT.OPEN_CHAT }));
    fireEvent.click(screen.getByRole("button", { name: UI_TEXT.BLOCKED_RETRY }));

    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("adapts container styling when receiving HOST_EVENTS.LAYOUT fullscreen updates", () => {
    const { fakeParent } = mockEmbeddedParent();

    render(<WidgetBlockedCard />);
    fireEvent.click(screen.getByRole("button", { name: UI_TEXT.OPEN_CHAT }));

    const card = screen.getByRole("complementary", { name: UI_TEXT.GENERIC_TITLE });
    expect(card.className).toContain("rounded-2xl");
    expect(card.className).toContain("max-w-[360px]");

    fireEvent(
      window,
      new MessageEvent("message", {
        data: { type: HOST_EVENTS.LAYOUT, fullscreen: true },
        source: fakeParent,
      })
    );

    expect(card.className).toContain("rounded-none");
    expect(card.className).toContain("h-full");

    fireEvent(
      window,
      new MessageEvent("message", {
        data: { type: HOST_EVENTS.LAYOUT, fullscreen: false },
        source: fakeParent,
      })
    );

    expect(card.className).toContain("rounded-2xl");
  });
});
