"use client";

import { useSyncExternalStore } from "react";
import { currentAIProgress, subscribeToAIProgress } from "@/utils/ai-progress";

export default function AIRequestProgress() {
  const message = useSyncExternalStore(subscribeToAIProgress, currentAIProgress, () => null);
  return <div role={message ? "status" : undefined} aria-live="polite" className="pointer-events-none fixed inset-0 z-[60] grid place-items-center">
    {message && <div className="workspace-card w-64 max-w-[90vw] space-y-3 p-4 text-center shadow-lg">
      <p className="font-semibold">{message}</p>
      <progress className="block h-2 w-full accent-[var(--ws-accent)]" aria-label="AI request progress" />
    </div>}
  </div>;
}
