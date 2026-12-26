import { useEffect, useLayoutEffect, useRef } from "react";
import type { Page } from "./api";

type Controls = {
  page?: Page;
  immersive: boolean;
  blocked: boolean;
  drawer: boolean;
  sidebarHidden: boolean;
  turn: (direction: number) => void;
  contents: () => void;
  assistant: () => void;
  closeAssistant: () => void;
  toggle: () => void;
};

export function useReadingControls(controls: Controls) {
  const { page, immersive, blocked, sidebarHidden } = controls;
  const latest = useRef(controls);
  latest.current = controls;
  useEffect(() => {
    if (!page || blocked) return;
    function onKey(event: KeyboardEvent) {
      if (
        event.defaultPrevented ||
        event.isComposing ||
        event.repeat ||
        event.ctrlKey ||
        event.altKey ||
        event.metaKey ||
        event.shiftKey
      )
        return;
      const actions = latest.current;
      const key = event.key.toLowerCase();
      if (key === "escape" && actions.drawer) {
        actions.closeAssistant();
      } else if (
        key === "escape" &&
        (event.target as Element)?.closest?.(".asideWrap")
      ) {
        (event.target as HTMLElement).blur();
      } else {
        if (
          actions.drawer ||
          (event.target as Element)?.closest?.(
            "input,textarea,select,[contenteditable=true]",
          )
        )
          return;
        switch (key) {
          case "arrowleft":
          case "arrowright":
            if (window.getSelection()?.toString()) return;
            actions.turn(key === "arrowleft" ? -1 : 1);
            break;
          case "c":
            actions.contents();
            break;
          case "a":
            actions.assistant();
            break;
          case "escape":
          case "i":
            if (key === "escape" && !actions.immersive) return;
            actions.toggle();
            break;
          default:
            return;
        }
      }
      event.preventDefault();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [!!page, blocked]);

  // Start measuring scroll after the text has reflowed and its position is
  // restored. Opening the sidebar must not hide its own toolbar button.
  useLayoutEffect(() => {
    if (!page || !immersive) return;
    const root = document.documentElement;
    let previous = window.scrollY;
    function scroll() {
      const y = window.scrollY;
      if (latest.current.blocked || latest.current.drawer) {
        previous = y;
        return;
      }
      if (Math.abs(y - previous) < 18 && y > 20) return;
      root.classList.toggle("quiet", y > 64 && y > previous);
      previous = y;
    }
    function tap(e: MouseEvent) {
      if (
        latest.current.blocked ||
        latest.current.drawer ||
        e.detail > 1 ||
        window.getSelection()?.toString()
      )
        return;
      const el = e.target as Element;
      if (
        !el.closest("main,.quiet .top") ||
        el.closest("button,input,.asideWrap,.veil,dialog")
      )
        return;
      root.classList.toggle("quiet");
    }
    function reveal(event: KeyboardEvent) {
      if (
        event.key === "Tab" &&
        !latest.current.blocked &&
        !latest.current.drawer
      )
        root.classList.remove("quiet");
    }
    window.addEventListener("keydown", reveal, true);
    window.addEventListener("scroll", scroll);
    document.addEventListener("click", tap);
    return () => {
      window.removeEventListener("keydown", reveal, true);
      window.removeEventListener("scroll", scroll);
      document.removeEventListener("click", tap);
      root.classList.remove("quiet");
    };
  }, [page?.book.id, page?.chapter, immersive, sidebarHidden]);
}
