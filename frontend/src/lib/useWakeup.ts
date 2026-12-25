import { useEffect, useState } from "react";
import { isWakeupError } from "./api";

export function useWakeupNotice(active: boolean, error: unknown, delayMs = 3000): boolean {
  const [slow, setSlow] = useState(false);

  useEffect(() => {
    if (!active) {
      setSlow(false);
      return;
    }
    const timer = window.setTimeout(() => setSlow(true), delayMs);
    return () => window.clearTimeout(timer);
  }, [active, delayMs]);

  return slow || isWakeupError(error);
}
