import { useEffect, useRef } from "react";

/**
 * Hook to automatically scroll a container to bottom on dependency change
 */
export function useAutoScroll<T extends HTMLElement = HTMLDivElement>(deps: any[] = []) {
  const ref = useRef<T>(null);

  useEffect(() => {
    ref.current?.scrollIntoView({ behavior: "smooth" });
  }, deps);

  return ref;
}
