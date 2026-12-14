// Display wording for the API's enum values and numbers. Enum values stay as the API sends
// them everywhere else (D-041); only this file turns them into words.

import type { PaySource, RemotePolicy, SalaryRange, Seniority, Track, Visa } from "./api/schemas";

export const TRACK_LABEL: Record<Track, string> = {
  platform: "Platform",
  product: "Product",
  forward_deployed: "Forward-deployed",
  research: "Research",
  other: "Other",
  unknown: "Unknown track",
};

export const SENIORITY_LABEL: Record<Seniority, string> = {
  junior: "Junior",
  mid: "Mid-level",
  senior: "Senior",
  staff_plus: "Staff+",
  manager: "Manager",
  unknown: "Unknown seniority",
};

export const REMOTE_LABEL: Record<RemotePolicy, string> = {
  onsite: "On-site",
  hybrid: "Hybrid",
  remote: "Remote",
  unknown: "Remote policy unknown",
};

export const VISA_LABEL: Record<Visa, string> = {
  yes: "Sponsors visas",
  no: "No visa sponsorship",
  unstated: "Not stated",
};

export const PAY_SOURCE_LABEL: Record<PaySource, string> = {
  ats: "from the job board",
  text: "from the posting text",
  none: "not published",
};

const PAY_TYPE_SUFFIX: Record<SalaryRange["payType"], string> = {
  annual_base: "base",
  ote: "OTE",
  hourly: "/ hour",
};

function money(amount: number, currency: string, hourly: boolean): string {
  try {
    return new Intl.NumberFormat("en-US", {
      style: "currency",
      currency,
      notation: hourly ? "standard" : "compact",
      minimumFractionDigits: 0,
      maximumFractionDigits: hourly ? 0 : 1,
    }).format(amount);
  } catch {
    // An unrecognised ISO code: Intl throws a RangeError. Show the code instead of failing.
    return `${currency} ${amount.toLocaleString("en-US")}`;
  }
}

export function formatSalary(range: SalaryRange): string {
  const hourly = range.payType === "hourly";
  const low = money(range.min, range.currency, hourly);
  const high = money(range.max, range.currency, hourly);
  const amount = range.min === range.max ? low : `${low}–${high}`;
  const where = range.location ? ` · ${range.location}` : "";
  return `${amount} ${PAY_TYPE_SUFFIX[range.payType]}${where}`;
}

export function formatDate(iso: string): string {
  return new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeZone: "UTC" }).format(
    new Date(iso),
  );
}

export function formatCount(n: number): string {
  return n.toLocaleString("en-US");
}
