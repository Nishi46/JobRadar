import type { MarketSkills } from "@/lib/api/schemas";
import { formatCount } from "@/lib/format";

import { EmptyState } from "./states";

// Skill demand as a table with inline bars. The numbers are the content; the bars are
// decoration (aria-hidden), so screen readers get a plain, sortable-by-eye table.

function percent(part: number, whole: number): number {
  return whole === 0 ? 0 : (part / whole) * 100;
}

function formatShare(part: number, whole: number): string {
  const p = percent(part, whole);
  return p > 0 && p < 1 ? "<1%" : `${Math.round(p)}%`;
}

export function SkillTable({ market }: { market: MarketSkills }) {
  // Same order as the API (required + preferred, then code); re-sorted so the table
  // doesn't depend on it.
  const skills = market.skills
    .filter((skill) => skill.required + skill.preferred > 0)
    .sort(
      (a, b) =>
        b.required + b.preferred - (a.required + a.preferred) || a.code.localeCompare(b.code),
    );
  if (market.totalPostings === 0 || skills.length === 0) {
    return (
      <EmptyState title="No skill data yet">
        <p>Skill counts appear once open postings have been read by the extractor.</p>
      </EmptyState>
    );
  }
  const total = market.totalPostings;
  return (
    <div>
      <p className="mb-3 flex flex-wrap gap-x-5 gap-y-1 text-xs text-muted" aria-hidden="true">
        <span className="inline-flex items-center gap-1.5">
          <span className="inline-block h-2.5 w-4 rounded-sm bg-accent" /> Required
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="inline-block h-2.5 w-4 rounded-sm bg-accent/40" /> Preferred
        </span>
      </p>
      <div className="overflow-x-auto rounded-card border border-line bg-surface">
        <table className="w-full text-left text-sm">
          <caption className="sr-only">
            Skills by the number of postings that require or prefer them, out of{" "}
            {formatCount(total)} open postings
          </caption>
          <thead className="border-b border-line text-xs text-muted">
            <tr>
              <th scope="col" className="px-4 py-2 font-medium">
                Skill
              </th>
              <th scope="col" className="px-2 py-2 text-right font-medium">
                Required
              </th>
              <th scope="col" className="px-4 py-2 text-right font-medium">
                Preferred
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {skills.map((skill) => (
              <tr key={skill.code}>
                <th scope="row" className="px-4 py-2 font-normal">
                  <span className="block">{skill.name}</span>
                  <code className="font-mono text-xs text-muted">{skill.code}</code>
                  <span aria-hidden="true" className="mt-1.5 block max-w-md space-y-0.5">
                    <Bar width={percent(skill.required, total)} className="bg-accent" />
                    <Bar width={percent(skill.preferred, total)} className="bg-accent/40" />
                  </span>
                </th>
                <CountCell count={skill.required} total={total} />
                <CountCell count={skill.preferred} total={total} last />
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function Bar({ width, className }: { width: number; className: string }) {
  return (
    <span className="block h-1.5 w-full overflow-hidden rounded-sm bg-line/60">
      <span className={`block h-full ${className}`} style={{ width: `${width}%` }} />
    </span>
  );
}

// A posting can list a skill as both required and preferred (it counts in both columns),
// so each column is its own share of postings; they don't add up to a union.
function CountCell({
  count,
  total,
  last = false,
}: {
  count: number;
  total: number;
  last?: boolean;
}) {
  return (
    <td className={`py-2 text-right tabular-nums ${last ? "px-4" : "px-2"}`}>
      <span className="block font-medium">{formatShare(count, total)}</span>
      <span className="block text-xs text-muted">{formatCount(count)}</span>
    </td>
  );
}
