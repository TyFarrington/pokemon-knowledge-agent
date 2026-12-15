"use client";

import { useEffect } from "react";

/** macOS puts its window buttons (traffic lights) at the left of the title bar, not the right. */
function isMac(): boolean {
  const uaPlatform = (navigator as Navigator & { userAgentData?: { platform: string } }).userAgentData?.platform;
  return uaPlatform ? uaPlatform === "macOS" : /^Mac/.test(navigator.platform);
}

/**
 * Desktop app only (layout.tsx): tells the CSS which OS draws the window buttons, and whether the
 * window is full screen, so the bento tiles can open out edge to edge. No Electron API is
 * involved: Windows hides its title-bar buttons (the Window Controls Overlay) in full screen and
 * the overlay reports that; macOS full screen fills the whole screen, menu bar included.
 */
export function WindowState() {
  useEffect(() => {
    const mac = isMac();
    document.documentElement.dataset.platform = mac ? "mac" : "windows";
    // macOS has no overlay (main.js sets one only on Windows), yet Chromium still exposes the API
    // with visible false, which would read as full screen in every window.
    const overlay = mac
      ? undefined
      : (navigator as Navigator & { windowControlsOverlay?: EventTarget & { visible: boolean } }).windowControlsOverlay;
    const update = () => {
      const full =
        (overlay ? !overlay.visible : false) ||
        (window.innerWidth >= screen.width && window.innerHeight >= screen.height);
      document.documentElement.dataset.window = full ? "full" : "framed";
    };
    update();
    window.addEventListener("resize", update);
    overlay?.addEventListener("geometrychange", update);
    return () => {
      window.removeEventListener("resize", update);
      overlay?.removeEventListener("geometrychange", update);
    };
  }, []);
  return null;
}
