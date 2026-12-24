"use client";

import { RefObject, useEffect, useRef } from "react";

const TABBABLE_SELECTOR = [
  "a[href]",
  "area[href]",
  "button:not([disabled])",
  'input:not([disabled]):not([type="hidden"])',
  "select:not([disabled])",
  "textarea:not([disabled])",
  "iframe",
  "object",
  "embed",
  '[contenteditable]:not([contenteditable="false"])',
  '[tabindex]:not([tabindex="-1"])',
  "audio[controls]",
  "video[controls]",
  "details > summary:first-of-type",
].join(", ");

const SKIP_INERT_TAGS = new Set(["SCRIPT", "STYLE", "LINK", "META", "TEMPLATE", "NOSCRIPT"]);

const RESPONSIVE_DISPLAY_RE = /^(?:sm|md|lg|xl|2xl|min-\[[^\]]+\]):(?:block|inline|inline-block|flex|inline-flex|grid|inline-grid|table)$/;

interface InertRecord {
  count: number;
  wasInert: boolean;
}

/** Module-level stack of active focus traps so nested overlays only handle keys on the topmost trap. */
const activeTrapStack: symbol[] = [];

/** Reference-counted inert state per sibling element so nested overlays cleanly restore pre-existing inertness. */
const inertCounts = new WeakMap<HTMLElement, InertRecord>();

function hasUnconditionalHiddenClass(el: HTMLElement): boolean {
  if (el.classList.contains("invisible")) return true;
  if (!el.classList.contains("hidden")) return false;
  // Allow responsive Tailwind patterns like `hidden sm:inline` or `hidden min-[420px]:flex`.
  for (let i = 0; i < el.classList.length; i++) {
    if (RESPONSIVE_DISPLAY_RE.test(el.classList[i])) {
      return false;
    }
  }
  return true;
}

function isElementVisible(el: HTMLElement): boolean {
  if (el.hasAttribute("hidden")) return false;
  if (el.closest('[hidden], [inert], [aria-hidden="true"]')) return false;
  if (hasUnconditionalHiddenClass(el)) return false;

  if (typeof window !== "undefined" && typeof window.getComputedStyle === "function") {
    const style = window.getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden") {
      return false;
    }
  }
  return true;
}

/**
 * Returns all currently keyboard-tabbable descendants within `container`,
 * excluding disabled, hidden, inert, and `tabindex="-1"` elements.
 */
export function getTabbableElements(container: HTMLElement): HTMLElement[] {
  const candidates = Array.from(container.querySelectorAll<HTMLElement>(TABBABLE_SELECTOR));
  return candidates.filter((el) => {
    if ((el as HTMLButtonElement).disabled) return false;
    if (el.getAttribute("tabindex") === "-1") return false;
    return isElementVisible(el);
  });
}

function applyInertToBackground(container: HTMLElement): HTMLElement[] {
  const marked: HTMLElement[] = [];
  let current: HTMLElement | null = container;

  while (current && current !== document.body && current.parentElement) {
    const parent: HTMLElement = current.parentElement;
    for (const child of Array.from(parent.children)) {
      if (child === current) continue;
      if (!(child instanceof HTMLElement)) continue;
      if (SKIP_INERT_TAGS.has(child.tagName)) continue;

      const existing = inertCounts.get(child);
      if (existing) {
        existing.count += 1;
      } else {
        const wasInert = Boolean(child.inert) || child.hasAttribute("inert");
        inertCounts.set(child, { count: 1, wasInert });
        child.inert = true;
        child.setAttribute("inert", "");
      }
      marked.push(child);
    }
    current = parent;
  }

  return marked;
}

function releaseInertFromBackground(marked: HTMLElement[]): void {
  for (const el of marked) {
    const record = inertCounts.get(el);
    if (!record) continue;
    record.count -= 1;
    if (record.count <= 0) {
      inertCounts.delete(el);
      if (!record.wasInert) {
        el.inert = false;
        el.removeAttribute("inert");
      }
    }
  }
}

function restoreFocusSafely(previousFocus: HTMLElement | null): void {
  if (
    previousFocus &&
    previousFocus.isConnected &&
    previousFocus !== document.body &&
    isElementVisible(previousFocus) &&
    !(previousFocus as HTMLButtonElement).disabled
  ) {
    previousFocus.focus({ preventScroll: true });
    return;
  }

  // Fallback to a safe landmark container when the original trigger unmounted.
  const landmark = document.querySelector<HTMLElement>(
    'main, [role="main"], [role="region"], nav, header'
  );
  if (landmark && isElementVisible(landmark)) {
    if (!landmark.hasAttribute("tabindex")) {
      landmark.setAttribute("tabindex", "-1");
      landmark.addEventListener(
        "blur",
        () => {
          landmark.removeAttribute("tabindex");
        },
        { once: true }
      );
    }
    landmark.focus({ preventScroll: true });
  }
}

export interface UseFocusTrapOptions {
  /** Whether the focus trap is currently active. */
  isActive: boolean;
  /** Optional Escape key callback; invoked only when this trap is the topmost active overlay. */
  onEscape?: () => void;
  /** Optional preferred element to receive initial focus on activation. */
  initialFocusRef?: RefObject<HTMLElement | null>;
  /** Whether to apply `inert` to background siblings while active (default: true). */
  inertBackground?: boolean;
  /** Whether to restore focus to the previously focused element on deactivation (default: true). */
  restoreFocus?: boolean;
}

/**
 * Traps keyboard focus inside `containerRef` while `isActive` is true:
 * - Captures `document.activeElement` on open and restores it on close
 *   (falling back to a safe landmark if the trigger unmounted).
 * - Moves focus to `initialFocusRef`, the first tabbable descendant, or the container itself.
 * - Wraps `Tab` and `Shift+Tab` within the container.
 * - Tracks nested overlays on a shared stack so only the topmost overlay handles keys.
 * - Applies reference-counted `inert` to background siblings for screen reader isolation.
 */
export function useFocusTrap(
  containerRef: RefObject<HTMLElement | null>,
  {
    isActive,
    onEscape,
    initialFocusRef,
    inertBackground = true,
    restoreFocus = true,
  }: UseFocusTrapOptions
): void {
  const onEscapeRef = useRef(onEscape);
  const initialFocusRefRef = useRef(initialFocusRef);
  const restoreFocusRef = useRef(restoreFocus);

  useEffect(() => {
    onEscapeRef.current = onEscape;
    initialFocusRefRef.current = initialFocusRef;
    restoreFocusRef.current = restoreFocus;
  }, [onEscape, initialFocusRef, restoreFocus]);

  useEffect(() => {
    if (!isActive) return;
    const container = containerRef.current;
    if (!container) return;

    const trapId = Symbol("focus-trap");
    activeTrapStack.push(trapId);

    const previousFocus =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;

    // Ensure container can accept programmatic focus as a fallback.
    const addedTabIndex = !container.hasAttribute("tabindex");
    if (addedTabIndex) {
      container.setAttribute("tabindex", "-1");
    }

    const markedInert = inertBackground ? applyInertToBackground(container) : [];

    // Move focus into the container if it isn't already inside.
    if (!container.contains(document.activeElement)) {
      const preferred = initialFocusRefRef.current?.current;
      if (preferred && container.contains(preferred) && isElementVisible(preferred)) {
        preferred.focus({ preventScroll: true });
      } else {
        const tabbables = getTabbableElements(container);
        if (tabbables.length > 0) {
          tabbables[0].focus({ preventScroll: true });
        } else {
          container.focus({ preventScroll: true });
        }
      }
    }

    const isTopmost = () => activeTrapStack[activeTrapStack.length - 1] === trapId;

    const handleKeyDown = (event: KeyboardEvent) => {
      if (!isTopmost()) return;

      if (event.key === "Escape") {
        if (onEscapeRef.current) {
          event.preventDefault();
          event.stopPropagation();
          onEscapeRef.current();
        }
        return;
      }

      if (event.key !== "Tab") return;

      const tabbables = getTabbableElements(container);
      if (tabbables.length === 0) {
        event.preventDefault();
        container.focus({ preventScroll: true });
        return;
      }

      const first = tabbables[0];
      const last = tabbables[tabbables.length - 1];
      const active = document.activeElement;

      if (event.shiftKey) {
        if (active === first || active === container || !container.contains(active)) {
          event.preventDefault();
          last.focus();
        }
      } else {
        if (active === last || !container.contains(active)) {
          event.preventDefault();
          first.focus();
        }
      }
    };

    window.addEventListener("keydown", handleKeyDown);

    return () => {
      window.removeEventListener("keydown", handleKeyDown);

      const idx = activeTrapStack.lastIndexOf(trapId);
      if (idx !== -1) {
        activeTrapStack.splice(idx, 1);
      }

      // Release inert BEFORE restoring focus so the trigger is focusable again.
      releaseInertFromBackground(markedInert);

      if (addedTabIndex) {
        container.removeAttribute("tabindex");
      }

      if (restoreFocusRef.current) {
        restoreFocusSafely(previousFocus);
      }
    };
  }, [isActive, containerRef, inertBackground]);
}
