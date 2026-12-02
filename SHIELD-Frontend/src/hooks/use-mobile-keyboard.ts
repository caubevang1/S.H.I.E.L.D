"use client";

import { useEffect } from "react";

export function useMobileKeyboard() {
  useEffect(() => {
    const visualViewport = window.visualViewport;
    if (!visualViewport) return;
    const viewport = visualViewport;

    const mobile = window.matchMedia("(max-width: 767px)");
    const root = document.documentElement;
    let restingHeight = window.innerHeight;
    let frame = 0;

    function update() {
      const focused = document.activeElement;
      const editing = focused instanceof HTMLElement &&
        focused.matches("textarea, [contenteditable=true], input:not([type=checkbox],[type=radio],[type=range],[type=button])");
      if (!editing || !mobile.matches) restingHeight = window.innerHeight;
      const visualLoss = window.innerHeight - viewport.height;
      const inset = Math.max(0, visualLoss - viewport.offsetTop);
      const keyboardOpen = editing && mobile.matches && viewport.scale === 1 &&
        Math.max(visualLoss, restingHeight - window.innerHeight) > 100;
      root.toggleAttribute("data-keyboard-open", keyboardOpen);
      root.style.setProperty("--keyboard-inset", keyboardOpen ? `${Math.round(inset)}px` : "0px");
    }

    function schedule() {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(update);
    }

    viewport.addEventListener("resize", schedule);
    viewport.addEventListener("scroll", schedule);
    window.addEventListener("resize", schedule);
    document.addEventListener("focusin", schedule);
    document.addEventListener("focusout", schedule);

    return () => {
      cancelAnimationFrame(frame);
      viewport.removeEventListener("resize", schedule);
      viewport.removeEventListener("scroll", schedule);
      window.removeEventListener("resize", schedule);
      document.removeEventListener("focusin", schedule);
      document.removeEventListener("focusout", schedule);
      root.removeAttribute("data-keyboard-open");
      root.style.removeProperty("--keyboard-inset");
    };
  }, []);
}
