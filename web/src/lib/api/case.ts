// The one place JSON keys change case (D-042): the API speaks snake_case (Python), the
// TypeScript side is camelCase. client.ts calls these on every request body and response;
// nothing else in web/ should convert keys.
//
// Only *keys* are converted, never values, so enum values like "forward_deployed" and
// skill codes like "llm_apis" pass through untouched. The flip side: an object whose keys
// are data (e.g. {"llm_apis": 12}) would get its keys mangled, so the API returns lists of
// {code, count} instead of maps keyed by data.

export function snakeToCamel(key: string): string {
  return key.replace(/_([a-z0-9])/g, (_match, char: string) => char.toUpperCase());
}

export function camelToSnake(key: string): string {
  return key.replace(/[A-Z]/g, (char) => `_${char.toLowerCase()}`);
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  if (value === null || typeof value !== "object") return false;
  const proto: unknown = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

function mapKeysDeep(value: unknown, convert: (key: string) => string): unknown {
  if (Array.isArray(value)) return value.map((item) => mapKeysDeep(item, convert));
  if (!isPlainObject(value)) return value;
  return Object.fromEntries(
    Object.entries(value).map(([key, inner]) => [convert(key), mapKeysDeep(inner, convert)]),
  );
}

export function camelizeKeys(value: unknown): unknown {
  return mapKeysDeep(value, snakeToCamel);
}

export function snakeizeKeys(value: unknown): unknown {
  return mapKeysDeep(value, camelToSnake);
}
