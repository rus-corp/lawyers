declare global {
  interface Window {
    ym?: (...args: unknown[]) => void;
    // Set by the counter's snippet, so goals reach the counter chosen in the admin panel.
    ymCounterId?: number;
  }
}

// Does nothing when the counter is switched off or blocked by the browser.
export function reachGoal(goal: string) {
  if (typeof window === 'undefined') return;
  const id = window.ymCounterId;
  if (id && typeof window.ym === 'function') window.ym(id, 'reachGoal', goal);
}
