import React, { useState } from "react";
import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { useWorkspaceResource } from "./useWorkspaceResource";

interface Deferred<T> {
  promise: Promise<T>;
  resolve: (value: T) => void;
  reject: (reason?: unknown) => void;
}

function createDeferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe("useWorkspaceResource", () => {
  it("loads the initial resource and transitions loading from true to false", async () => {
    const deferred = createDeferred<{ name: string }>();
    const fetcher = vi.fn().mockReturnValue(deferred.promise);
    const onSuccess = vi.fn();

    const { result } = renderHook(() =>
      useWorkspaceResource({
        workspaceId: "ws-1",
        fetcher,
        onSuccess,
      })
    );

    expect(result.current.loading).toBe(true);
    expect(result.current.loadError).toBeNull();
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(fetcher).toHaveBeenCalledWith("ws-1");

    await act(async () => {
      deferred.resolve({ name: "Workspace One" });
      await deferred.promise;
    });

    expect(onSuccess).toHaveBeenCalledTimes(1);
    expect(onSuccess).toHaveBeenCalledWith({ name: "Workspace One" });
    expect(result.current.loading).toBe(false);
    expect(result.current.loadError).toBeNull();
  });

  it("captures Error and non-Error failures and recovers on reload with onBeforeReload", async () => {
    const retryDeferred = createDeferred<string>();
    const fetcher = vi
      .fn()
      .mockRejectedValueOnce(new Error("Mất kết nối"))
      .mockRejectedValueOnce("plain-string-error")
      .mockReturnValueOnce(retryDeferred.promise);
    const onSuccess = vi.fn();
    const onError = vi.fn();
    const onBeforeReload = vi.fn();

    const { result } = renderHook(() =>
      useWorkspaceResource({
        workspaceId: "ws-1",
        fetcher,
        onSuccess,
        onError,
        onBeforeReload,
      })
    );

    await waitFor(() => {
      expect(result.current.loading).toBe(false);
      expect(result.current.loadError).toBe("Mất kết nối");
    });
    expect(onError).toHaveBeenCalledWith(expect.any(Error), "Mất kết nối");

    // Second failure with non-Error value
    await act(async () => {
      await result.current.reload();
    });
    expect(onBeforeReload).toHaveBeenCalledTimes(1);
    expect(result.current.loadError).toBe("plain-string-error");
    expect(onError).toHaveBeenLastCalledWith("plain-string-error", "plain-string-error");

    // Third attempt: stays loading until resolved, then clears loadError
    let reloadPromise!: Promise<void>;
    act(() => {
      reloadPromise = result.current.reload();
    });
    expect(result.current.loading).toBe(true);
    expect(onBeforeReload).toHaveBeenCalledTimes(2);

    await act(async () => {
      retryDeferred.resolve("recovered");
      await reloadPromise;
    });

    expect(result.current.loading).toBe(false);
    expect(result.current.loadError).toBeNull();
    expect(onSuccess).toHaveBeenCalledWith("recovered");
  });

  it("drops out-of-order responses and keeps loading true until the latest request settles", async () => {
    const req1 = createDeferred<string>();
    const req2 = createDeferred<string>();
    const fetcher = vi.fn().mockReturnValueOnce(req1.promise).mockReturnValueOnce(req2.promise);
    const onSuccess = vi.fn();
    const onError = vi.fn();

    const { result } = renderHook(() =>
      useWorkspaceResource({
        workspaceId: "ws-1",
        fetcher,
        onSuccess,
        onError,
      })
    );

    // Trigger a newer reload before req1 settles
    let reloadPromise!: Promise<void>;
    act(() => {
      reloadPromise = result.current.reload();
    });

    // req1 settles while req2 is still in flight -> must be ignored and keep loading=true
    await act(async () => {
      req1.resolve("stale-data");
      await req1.promise;
    });

    expect(onSuccess).not.toHaveBeenCalled();
    expect(result.current.loading).toBe(true);

    // req2 settles -> applied and loading becomes false
    await act(async () => {
      req2.resolve("fresh-data");
      await reloadPromise;
    });

    expect(onSuccess).toHaveBeenCalledTimes(1);
    expect(onSuccess).toHaveBeenCalledWith("fresh-data");
    expect(result.current.loading).toBe(false);
    expect(result.current.loadError).toBeNull();

    // Verify a late rejection from a superseded request also does not clobber state
    const req3 = createDeferred<string>();
    const req4 = createDeferred<string>();
    fetcher.mockReturnValueOnce(req3.promise).mockReturnValueOnce(req4.promise);

    act(() => {
      void result.current.reload();
    });
    let req4Promise!: Promise<void>;
    act(() => {
      req4Promise = result.current.reload();
    });

    await act(async () => {
      req4.resolve("newest-data");
      await req4Promise;
    });
    expect(onSuccess).toHaveBeenLastCalledWith("newest-data");

    await act(async () => {
      req3.reject(new Error("late failure"));
      await req3.promise.catch(() => {});
    });

    expect(onError).not.toHaveBeenCalled();
    expect(result.current.loadError).toBeNull();
  });

  it("resets synchronously on workspaceId change, calls onWorkspaceChange, and drops stale responses", async () => {
    const ws1Deferred = createDeferred<string>();
    const ws2Deferred = createDeferred<string>();
    const fetcher = vi.fn((wsId: string) => (wsId === "ws-1" ? ws1Deferred.promise : ws2Deferred.promise));
    const renderSnapshots: Array<{ workspaceId: string; loading: boolean; loadError: string | null; value: string | null }> =
      [];

    function Harness({ workspaceId }: { workspaceId: string }) {
      const [value, setValue] = useState<string | null>(null);
      const { loading, loadError, reload } = useWorkspaceResource({
        workspaceId,
        fetcher,
        onSuccess: setValue,
        onWorkspaceChange: () => {
          setValue(null);
        },
      });
      renderSnapshots.push({ workspaceId, loading, loadError, value });
      return (
        <div>
          <span data-testid="loading">{String(loading)}</span>
          <span data-testid="error">{loadError ?? ""}</span>
          <span data-testid="value">{value ?? ""}</span>
          <button type="button" onClick={() => void reload()}>
            Retry
          </button>
        </div>
      );
    }

    const { rerender } = render(<Harness workspaceId="ws-1" />);
    expect(screen.getByTestId("loading")).toHaveTextContent("true");

    // Fail ws-1 first so we can verify loadError resets synchronously on workspace switch
    const ws1Fail = createDeferred<string>();
    fetcher.mockImplementationOnce(() => ws1Fail.promise);
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await act(async () => {
      ws1Fail.reject(new Error("ws-1 error"));
      await ws1Fail.promise.catch(() => {});
    });
    expect(screen.getByTestId("error")).toHaveTextContent("ws-1 error");
    expect(screen.getByTestId("loading")).toHaveTextContent("false");

    // Switch to ws-2: the committed render for ws-2 must already have loading=true, loadError=null, value=null
    renderSnapshots.length = 0;
    rerender(<Harness workspaceId="ws-2" />);

    expect(screen.getByTestId("loading")).toHaveTextContent("true");
    expect(screen.getByTestId("error")).toHaveTextContent("");
    expect(screen.getByTestId("value")).toHaveTextContent("");
    const lastWs2Snapshot = renderSnapshots[renderSnapshots.length - 1];
    expect(lastWs2Snapshot).toEqual({
      workspaceId: "ws-2",
      loading: true,
      loadError: null,
      value: null,
    });

    // Late resolution from ws-1 must be ignored
    await act(async () => {
      ws1Deferred.resolve("stale-ws-1");
      await ws1Deferred.promise;
    });
    expect(screen.getByTestId("value")).toHaveTextContent("");
    expect(screen.getByTestId("loading")).toHaveTextContent("true");

    // ws-2 resolves and updates state
    await act(async () => {
      ws2Deferred.resolve("fresh-ws-2");
      await ws2Deferred.promise;
    });
    expect(screen.getByTestId("value")).toHaveTextContent("fresh-ws-2");
    expect(screen.getByTestId("loading")).toHaveTextContent("false");
    expect(screen.getByTestId("error")).toHaveTextContent("");
  });

  it("ignores in-flight responses after unmount", async () => {
    const resolveDeferred = createDeferred<string>();
    const onSuccess = vi.fn();
    const onError = vi.fn();

    const first = renderHook(() =>
      useWorkspaceResource({
        workspaceId: "ws-1",
        fetcher: () => resolveDeferred.promise,
        onSuccess,
        onError,
      })
    );

    first.unmount();

    await act(async () => {
      resolveDeferred.resolve("after-unmount");
      await resolveDeferred.promise;
    });
    expect(onSuccess).not.toHaveBeenCalled();

    const rejectDeferred = createDeferred<string>();
    const second = renderHook(() =>
      useWorkspaceResource({
        workspaceId: "ws-1",
        fetcher: () => rejectDeferred.promise,
        onSuccess,
        onError,
      })
    );

    second.unmount();

    await act(async () => {
      rejectDeferred.reject(new Error("error-after-unmount"));
      await rejectDeferred.promise.catch(() => {});
    });
    expect(onError).not.toHaveBeenCalled();
  });

  it("invalidates runGuarded tasks on reload, workspace change, and unmount", async () => {
    const initial = createDeferred<string>();
    const guarded = createDeferred<string>();
    const fetcher = vi.fn().mockReturnValue(initial.promise);
    const onSuccess = vi.fn();

    const { result, rerender, unmount } = renderHook(
      ({ workspaceId }) =>
        useWorkspaceResource({
          workspaceId,
          fetcher,
          onSuccess,
        }),
      { initialProps: { workspaceId: "ws-1" } }
    );

    await act(async () => {
      initial.resolve("init");
      await initial.promise;
    });

    let wasCurrentOnFinish: boolean | null = null;
    let guardedPromise!: Promise<void>;
    act(() => {
      guardedPromise = result.current.runGuarded(async (isCurrent) => {
        await guarded.promise;
        wasCurrentOnFinish = isCurrent();
      });
    });

    // Switch workspace before guarded task resolves
    const ws2 = createDeferred<string>();
    fetcher.mockReturnValueOnce(ws2.promise);
    rerender({ workspaceId: "ws-2" });

    await act(async () => {
      guarded.resolve("stale");
      await guardedPromise;
    });
    expect(wasCurrentOnFinish).toBe(false);

    // Unmount also invalidates an active runGuarded task
    const guarded2 = createDeferred<string>();
    let wasCurrentAfterUnmount: boolean | null = null;
    let guarded2Promise!: Promise<void>;
    act(() => {
      guarded2Promise = result.current.runGuarded(async (isCurrent) => {
        await guarded2.promise;
        wasCurrentAfterUnmount = isCurrent();
      });
    });

    unmount();

    await act(async () => {
      guarded2.resolve("after-unmount");
      await guarded2Promise;
    });
    expect(wasCurrentAfterUnmount).toBe(false);
  });
});
