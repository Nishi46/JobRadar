// A stand-in for next/headers' cookie store, so server code that reads or writes the
// session cookie can run under Vitest. Tests vi.mock("next/headers") with these.

export type CookieOptions = Record<string, unknown>;

export class FakeCookies {
  readonly jar = new Map<string, { value: string; options: CookieOptions }>();

  get(name: string) {
    const entry = this.jar.get(name);
    return entry === undefined ? undefined : { name, value: entry.value };
  }

  has(name: string) {
    return this.jar.has(name);
  }

  set(name: string, value: string, options: CookieOptions = {}) {
    this.jar.set(name, { value, options });
  }

  delete(name: string) {
    this.jar.delete(name);
  }
}
