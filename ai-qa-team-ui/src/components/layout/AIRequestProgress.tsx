"use client";

import { useSyncExternalStore } from "react";
import { Sparkles } from "lucide-react";
import { currentAIProgress, subscribeToAIProgress } from "@/utils/ai-progress";
import styles from "./AIRequestProgress.module.css";

export default function AIRequestProgress() {
  const message = useSyncExternalStore(subscribeToAIProgress, currentAIProgress, () => null);
  return <div role={message ? "status" : undefined} aria-live="polite" className={styles.overlay}>
    {message && <>
      <div className={styles.backdrop} aria-hidden="true" />
      <div className={styles.panel}>
        <div className={styles.heading}>
          <span className={styles.icon} aria-hidden="true"><Sparkles size={20} /></span>
          <p>{message}</p>
        </div>
        <div className={styles.track} role="progressbar" aria-label="AI request progress" />
      </div>
    </>}
  </div>;
}
