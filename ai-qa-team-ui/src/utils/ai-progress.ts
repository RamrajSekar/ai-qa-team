const pending = new Map<symbol, string>();
const listeners = new Set<() => void>();

export function subscribeToAIProgress(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export function currentAIProgress(): string | null {
  return pending.values().next().value ?? null;
}

export async function withAIProgress<T>(message: string, work: () => Promise<T>): Promise<T> {
  if (typeof window === "undefined") return work();
  const request = Symbol();
  pending.set(request, message);
  listeners.forEach(listener => listener());
  try {
    return await work();
  } finally {
    pending.delete(request);
    listeners.forEach(listener => listener());
  }
}
