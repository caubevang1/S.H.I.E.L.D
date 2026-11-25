"use client";

import { createContext, useContext, useRef, type ReactNode } from "react";

interface AssistantEntry {
  id: string;
  text: string;
}

interface AssistantEntryActions {
  prepareEntry: (text: string) => string;
  takeEntry: (id: string) => string | undefined;
}

const AssistantEntryContext = createContext<AssistantEntryActions | null>(null);

export function AssistantEntryProvider({ children }: { children: ReactNode }) {
  const entry = useRef<AssistantEntry | null>(null);

  return (
    <AssistantEntryContext.Provider value={{
      prepareEntry(text) {
        const id = crypto.randomUUID();
        entry.current = { id, text };
        return id;
      },
      takeEntry(id) {
        if (entry.current?.id !== id) return;
        const { text } = entry.current;
        entry.current = null;
        return text;
      },
    }}>
      {children}
    </AssistantEntryContext.Provider>
  );
}

export function useAssistantEntry() {
  const entry = useContext(AssistantEntryContext);
  if (!entry) throw new Error("AssistantEntryProvider is required");
  return entry;
}
