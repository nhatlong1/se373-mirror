"use client";

import { useEffect } from "react";

/**
 * Next.js 16 still renders its issues/insights toast pill when `devIndicators`
 * is false. The pill floats over the widget and staff screens in development,
 * so hide that one element inside the DevTools shadow root. The error overlay
 * itself is left alone.
 */
export function HideNextDevBadge() {
  useEffect(() => {
    if (process.env.NODE_ENV !== "development") return;

    let shadowObserver: MutationObserver | null = null;
    let currentRoot: ShadowRoot | null = null;

    const hidePill = () => {
      currentRoot
        ?.querySelectorAll<HTMLElement>("[data-issues], #devtools-indicator")
        .forEach((node) => {
          node.style.setProperty("display", "none", "important");
        });
      // The same toast can also be mounted in the light DOM during HMR.
      document.querySelectorAll<HTMLElement>("#devtools-indicator").forEach((node) => {
        node.style.setProperty("display", "none", "important");
      });
    };

    const bind = () => {
      const root = document.querySelector("nextjs-portal")?.shadowRoot ?? null;
      if (root !== currentRoot) {
        shadowObserver?.disconnect();
        currentRoot = root;
        if (root) {
          shadowObserver = new MutationObserver(hidePill);
          shadowObserver.observe(root, { childList: true, subtree: true });
        }
      }
      hidePill();
    };

    bind();
    const pageObserver = new MutationObserver(bind);
    pageObserver.observe(document.body, { childList: true, subtree: true });

    return () => {
      pageObserver.disconnect();
      shadowObserver?.disconnect();
    };
  }, []);

  return null;
}