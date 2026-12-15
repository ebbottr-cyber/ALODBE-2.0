import { act, renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { useApi } from "../api/useApi";

describe("useApi polling", () => {
  it("does not overlap slow requests and coalesces manual refreshes", async () => {
    vi.useFakeTimers();
    const pending: ((value: string) => void)[] = [];
    const request = vi.fn(() => new Promise<string>((resolve) => pending.push(resolve)));
    const hook = renderHook(() => useApi(request, 1000));
    try {
      expect(request).toHaveBeenCalledTimes(1);
      await act(async () => { vi.advanceTimersByTime(5000); });
      expect(request).toHaveBeenCalledTimes(1);
      act(() => {
        hook.result.current.reload();
        hook.result.current.reload();
      });
      expect(request).toHaveBeenCalledTimes(1);
      await act(async () => { pending[0]("first"); });
      expect(request).toHaveBeenCalledTimes(2);
      await act(async () => { pending[1]("second"); });
      expect(hook.result.current.data).toBe("second");
      expect(hook.result.current.loading).toBe(false);
      const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
      try {
        await act(async () => { vi.advanceTimersByTime(3000); });
        expect(request).toHaveBeenCalledTimes(2);
        visibility.mockReturnValue("visible");
        act(() => { document.dispatchEvent(new Event("visibilitychange")); });
        expect(request).toHaveBeenCalledTimes(3);
        await act(async () => { pending[2]("visible"); });
        expect(hook.result.current.data).toBe("visible");
      } finally {
        visibility.mockRestore();
      }
    } finally {
      hook.unmount();
      vi.useRealTimers();
    }
  });
});
