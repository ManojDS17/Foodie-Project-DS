interface CacheEntry<T> {
  data: T;
  updatedAt: number;
}

const memoryCache = new Map<string, CacheEntry<unknown>>();
const DEFAULT_MAX_AGE_MS = 60_000;

export function getCachedValue<T>(key: string, maxAgeMs: number = DEFAULT_MAX_AGE_MS): T | undefined {
  const entry = memoryCache.get(key);
  if (!entry) return undefined;
  if (Date.now() - entry.updatedAt > maxAgeMs) {
    memoryCache.delete(key);
    return undefined;
  }
  return entry.data as T;
}

export function setCachedValue<T>(key: string, data: T): void {
  memoryCache.delete(key);
  if (memoryCache.size >= 100) {
    const oldestKey = memoryCache.keys().next().value;
    if (oldestKey !== undefined) memoryCache.delete(oldestKey);
  }
  memoryCache.set(key, { data, updatedAt: Date.now() });
}

export function invalidateCachedValue(key: string): void {
  memoryCache.delete(key);
}

export function clearClientCache(): void {
  memoryCache.clear();
}

