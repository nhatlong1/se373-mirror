import { useEffect, useRef } from "react";

/**
 * Hook to automatically scroll a container to bottom on dependency change.
 * Gắn ref vào CHÍNH vùng có overflow-y-auto. Chỉ đổi scrollTop của vùng đó, không dùng
 * scrollIntoView vì nó có thể kéo cả trang web đang chứa iframe cuộn theo.
 */
export function useAutoScroll<T extends HTMLElement = HTMLDivElement>(deps: unknown[] = []) {
  const ref = useRef<T>(null);

  useEffect(() => {
    const el = ref.current;
    el?.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, deps);

  return ref;
}
