import { afterEach, describe, expect, it, vi } from "vitest";
import { startVisibilityGuardedPoll } from "./visibilityPoll";

function setVisibilityState(state: "visible" | "hidden") {
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    value: state,
  });
  document.dispatchEvent(new Event("visibilitychange"));
}

describe("startVisibilityGuardedPoll", () => {
  afterEach(() => {
    vi.useRealTimers();
    setVisibilityState("visible");
  });

  it("pauses ticks while tab is hidden and runs immediately when visible again", async () => {
    vi.useFakeTimers();
    const task = vi.fn().mockResolvedValue(undefined);

    setVisibilityState("hidden");
    const stop = startVisibilityGuardedPoll(task, 1000, { immediate: true });

    await vi.advanceTimersByTimeAsync(3500);
    expect(task).not.toHaveBeenCalled();

    setVisibilityState("visible");
    await Promise.resolve();
    expect(task).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(1000);
    expect(task).toHaveBeenCalledTimes(2);

    stop();
  });

  it("prevents overlapping calls when a previous async poll is still in flight", async () => {
    vi.useFakeTimers();
    const resolvers: Array<() => void> = [];
    const task = vi.fn().mockImplementation(
      () =>
        new Promise<void>((resolve) => {
          resolvers.push(resolve);
        })
    );

    const stop = startVisibilityGuardedPoll(task, 1000);

    await vi.advanceTimersByTimeAsync(1000);
    expect(task).toHaveBeenCalledTimes(1);

    // Next two ticks fire while first promise is still pending -> skipped
    await vi.advanceTimersByTimeAsync(2500);
    expect(task).toHaveBeenCalledTimes(1);

    // Resolve first call -> next tick runs
    resolvers.shift()?.();
    await Promise.resolve();
    await Promise.resolve();

    await vi.advanceTimersByTimeAsync(1000);
    expect(task).toHaveBeenCalledTimes(2);

    stop();
  });
});
