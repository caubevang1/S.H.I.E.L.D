"use client";

import { useSyncExternalStore } from "react";

type Preference = "largeText" | "autoRead";
const key = (preference: Preference) => `trustpay.preferences.v1.${preference}`;
const changeEvent = "trustpay-preferences";
const temporaryValues: Partial<Record<Preference, boolean>> = {};

function subscribe(update: () => void) {
  window.addEventListener("storage", update);
  window.addEventListener(changeEvent, update);
  return () => {
    window.removeEventListener("storage", update);
    window.removeEventListener(changeEvent, update);
  };
}

export function setPreference(preference: Preference, enabled: boolean) {
  try {
    window.localStorage.setItem(key(preference), String(enabled));
    delete temporaryValues[preference];
  } catch {
    temporaryValues[preference] = enabled;
  }
  window.dispatchEvent(new Event(changeEvent));
}

export function usePreference(preference: Preference) {
  return useSyncExternalStore(
    subscribe,
    () => {
      try {
        return window.localStorage.getItem(key(preference)) === "true";
      } catch {
        return temporaryValues[preference] ?? false;
      }
    },
    () => false,
  );
}
