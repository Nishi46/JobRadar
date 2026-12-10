import Link from "next/link";

import type { FeedItem, SalaryRange } from "@/lib/api/schemas";

import { EmptyState } from "./states";

function formatRange(range: SalaryRange): string {
  const money = new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: range.currency,
    maximumFractionDigits: 0,
  });
  const where = range.location ? `, ${range.location}` : "";
  return `${money.format(range.min)}–${money.format(range.max)} (${range.payType}${where})`;
}

export function FeedList({ items }: { items: FeedItem[] }) {
  if (items.length === 0) {
    return (
      <EmptyState title="No matches yet">
        Nothing passed your filters this week. Loosen a filter on your profile, or check back after
        the next ingest.
      </EmptyState>
    );
  }
  return (
    <ol className="space-y-4">
      {items.map((item) => (
        <li key={item.postingId} className="rounded border border-gray-200 p-4">
          <div className="flex items-baseline justify-between gap-4">
            <Link href={`/postings/${item.postingId}`} className="font-medium hover:underline">
              {item.title}
            </Link>
            <span className="text-sm text-gray-500">{item.company}</span>
          </div>
          <p className="mt-1 text-sm text-gray-600">
            {[item.tracks.join(", "), item.seniority, item.remotePolicy, ...item.locations].join(
              " · ",
            )}
          </p>
          {item.salaryRanges.length > 0 ? (
            <ul className="mt-1 text-sm">
              {item.salaryRanges.map((range, index) => (
                <li key={index}>{formatRange(range)}</li>
              ))}
            </ul>
          ) : (
            <p className="mt-1 text-sm text-gray-500">Pay not published</p>
          )}
          {item.whyMatches ? <p className="mt-2 text-sm">{item.whyMatches}</p> : null}
          <a
            href={item.url}
            target="_blank"
            rel="noopener noreferrer"
            className="mt-2 inline-block text-sm text-blue-700 hover:underline"
          >
            View the original posting
          </a>
        </li>
      ))}
    </ol>
  );
}
