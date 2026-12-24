/**
 * Visibility- and overlap-guarded polling utility for SSE fallback loops.
 *
 * - Skips ticks while `document.visibilityState === "hidden"`.
 * - Skips ticks while a previous async poll is still in flight.
 * - Immediately runs one guarded poll when the tab becomes visible again.
 */

export interface VisibilityGuardedPollOptions {
  /** Whether to invoke `task` once immediately on start when the tab is visible. Defaults to `false`. */
  immediate?: boolean;
}

export function isDocumentVisible(): boolean {
  if (typeof document === "undefined") {
    return true;
  }
  return document.visibilityState !== "hidden";
}

export function startVisibilityGuardedPoll(
  task: () => void | Promise<unknown>,
  intervalMs: number,
  options: VisibilityGuardedPollOptions = {}
): () => void {
  let stopped = false;
  let inFlight = false;

  const run = () => {
    if (stopped || inFlight || !isDocumentVisible()) {
      return;
    }
    inFlight = true;
    Promise.resolve()
      .then(() => task())
      .catch(() => {
        // Callers handle their own errors; never leave unhandled rejections
      })
      .finally(() => {
        inFlight = false;
      });
  };

  if (options.immediate) {
    run();
  }

  const timer = setInterval(run, intervalMs);

  const handleVisibilityChange = () => {
    if (!stopped && isDocumentVisible()) {
      run();
    }
  };

  if (typeof document !== "undefined" && typeof document.addEventListener === "function") {
    document.addEventListener("visibilitychange", handleVisibilityChange);
  }

  return () => {
    stopped = true;
    clearInterval(timer);
    if (typeof document !== "undefined" && typeof document.removeEventListener === "function") {
      document.removeEventListener("visibilitychange", handleVisibilityChange);
    }
  };
}
