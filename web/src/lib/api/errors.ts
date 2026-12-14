// ApiError lives apart from client.ts so tests and Server Action helpers can use it
// without importing `server-only`.

// FastAPI's error bodies (docs/API.md "Errors"): a string for our own 4xx/502s, a list of
// {loc, msg, type, input} for request-validation 422s.
export type ApiErrorDetail = string | Array<{ field: string | null; message: string }>;

export class ApiError extends Error {
  constructor(
    message: string,
    readonly path: string,
    // null when the API was unreachable or timed out.
    readonly status: number | null,
    readonly detail: ApiErrorDetail | null = null,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

// Reads `detail` from an error body. For validation errors only `loc` and `msg` are kept:
// FastAPI also echoes the offending `input`, which for POST /me/profile/resume is the
// resume itself, and must never travel further (logs, error pages, the browser).
export function parseErrorDetail(body: unknown): ApiErrorDetail | null {
  if (!isRecord(body)) return null;
  const { detail } = body;
  if (typeof detail === "string") return detail;
  if (!Array.isArray(detail)) return null;
  return detail.filter(isRecord).map((item) => {
    const loc = Array.isArray(item.loc) ? item.loc : [];
    const last = loc.at(-1);
    return {
      field: typeof last === "string" && last !== "body" ? last : null,
      message: typeof item.msg === "string" ? item.msg : "is invalid",
    };
  });
}
