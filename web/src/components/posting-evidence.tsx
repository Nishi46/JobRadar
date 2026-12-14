import type { ReactNode } from "react";

import type { PostingDetail, PostingFacts, SalaryRange } from "@/lib/api/schemas";
import {
  formatSalary,
  PAY_SOURCE_LABEL,
  REMOTE_LABEL,
  SENIORITY_LABEL,
  TRACK_LABEL,
  VISA_LABEL,
} from "@/lib/format";

import { SkillName } from "./skill-name";
import { EmptyState, Notice } from "./states";

// The posting page body: each extracted field next to the paragraphs it cites. Only the
// cited paragraphs exist here (the API sends nothing else, D-038); the rest of the
// description stays with the employer, behind the "original posting" link.
//
// Highlighting uses the URL fragment: a citation links to #para-N and the paragraph styles
// itself with :target. No client JavaScript, works with the keyboard, and the highlighted
// paragraph is also where focus and scroll land.

// `citedInValue`: the value renders its own per-item citations (skills), so the row doesn't.
type Field = { label: string; value: ReactNode; evidence: number[]; citedInValue?: boolean };

export function paragraphAnchor(id: number): string {
  return `para-${id}`;
}

function Citations({ ids, available }: { ids: number[]; available: ReadonlySet<number> }) {
  const shown = ids.filter((id) => available.has(id));
  if (shown.length === 0) return null;
  return (
    <span className="ml-2 inline-flex flex-wrap gap-1 align-baseline">
      {shown.map((id) => (
        <a
          key={id}
          href={`#${paragraphAnchor(id)}`}
          aria-label={`Evidence: ${id === 0 ? "job board header" : `paragraph ${id}`}`}
          className="rounded-control bg-mark px-1.5 font-mono text-xs text-ink hover:bg-mark-strong"
        >
          ¶{id}
        </a>
      ))}
    </span>
  );
}

function list(values: string[], empty = "None stated"): string {
  return values.length === 0 ? empty : values.join(" · ");
}

function salaryValue(ranges: SalaryRange[], source: PostingDetail["paySource"]): ReactNode {
  if (ranges.length === 0) return "Not published";
  return (
    <>
      <ul>
        {ranges.map((range, index) => (
          <li key={index}>{formatSalary(range)}</li>
        ))}
      </ul>
      {source ? <span className="text-xs text-muted">{PAY_SOURCE_LABEL[source]}</span> : null}
    </>
  );
}

function skillValue(
  skills: PostingFacts["requiredSkills"],
  names: ReadonlyMap<string, string>,
  available: ReadonlySet<number>,
): ReactNode {
  if (skills.length === 0) return "None";
  return (
    <ul className="space-y-1">
      {skills.map((skill) => (
        <li key={skill.code}>
          <SkillName code={skill.code} names={names} />
          <Citations ids={[skill.evidence]} available={available} />
        </li>
      ))}
    </ul>
  );
}

// Which fields cite each paragraph, for the "cited for" line above it.
function citedFor(fields: Field[], extra: Field[]): Map<number, string[]> {
  const byParagraph = new Map<number, string[]>();
  for (const field of [...fields, ...extra]) {
    for (const id of field.evidence) {
      const labels = byParagraph.get(id) ?? [];
      if (!labels.includes(field.label)) labels.push(field.label);
      byParagraph.set(id, labels);
    }
  }
  return byParagraph;
}

export function PostingEvidence({
  posting,
  skillNames,
}: {
  posting: PostingDetail;
  skillNames: ReadonlyMap<string, string>;
}) {
  const facts = posting.facts;
  if (facts === null) {
    return (
      <EmptyState title="No extracted fields yet">
        <p>
          We haven&apos;t read this posting yet, or reading it failed. The original posting has
          everything in the meantime.
        </p>
      </EmptyState>
    );
  }
  const available = new Set(posting.evidenceParagraphs.map((p) => p.id));
  const fields: Field[] = [
    {
      label: "Track",
      value: list(facts.track.value.map((t) => TRACK_LABEL[t])),
      evidence: facts.track.evidence,
    },
    {
      label: "Seniority",
      value: SENIORITY_LABEL[facts.seniority.value],
      evidence: facts.seniority.evidence,
    },
    {
      label: "Years of experience",
      value: facts.yearsMin.value === null ? "Not stated" : `${facts.yearsMin.value}+`,
      evidence: facts.yearsMin.evidence,
    },
    {
      label: "Pay",
      value: salaryValue(posting.displaySalary, posting.paySource),
      evidence: facts.salary.evidence === null ? [] : [facts.salary.evidence],
    },
    { label: "Locations", value: list(facts.locations.value), evidence: facts.locations.evidence },
    {
      label: "Remote",
      value: REMOTE_LABEL[facts.remotePolicy.value],
      evidence: facts.remotePolicy.evidence,
    },
    {
      label: "Visa",
      value: VISA_LABEL[facts.visaSponsorship.value],
      evidence: facts.visaSponsorship.evidence,
    },
  ];
  const skillFields: Field[] = [
    {
      label: "Required skills",
      value: skillValue(facts.requiredSkills, skillNames, available),
      evidence: facts.requiredSkills.map((s) => s.evidence),
      citedInValue: true,
    },
    {
      label: "Preferred skills",
      value: skillValue(facts.preferredSkills, skillNames, available),
      evidence: facts.preferredSkills.map((s) => s.evidence),
      citedInValue: true,
    },
  ];
  const whyField: Field[] =
    posting.match?.why != null
      ? [{ label: "Why it matches", value: posting.match.why, evidence: posting.match.whyEvidence }]
      : [];
  const citations = citedFor([...fields, ...skillFields], whyField);

  return (
    <div className="grid gap-8 lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
      <section aria-labelledby="fields-heading">
        <h2 id="fields-heading" className="mb-3 font-display text-lg">
          What we extracted
        </h2>
        {!posting.factsFresh ? (
          <div className="mb-3">
            <Notice>
              The posting was edited after we read it. These fields describe the older text, so we
              don&apos;t show the cited paragraphs: they may no longer say this.
            </Notice>
          </div>
        ) : null}
        <dl className="divide-y divide-line rounded-card border border-line bg-surface text-sm">
          {[...fields, ...skillFields].map((field) => (
            <div key={field.label} className="grid gap-1 px-4 py-3 sm:grid-cols-[10rem_1fr]">
              <dt className="text-muted">{field.label}</dt>
              <dd>
                {field.value}
                {field.citedInValue ? null : (
                  <Citations ids={field.evidence} available={available} />
                )}
              </dd>
            </div>
          ))}
        </dl>
      </section>

      <section aria-labelledby="evidence-heading">
        <h2 id="evidence-heading" className="mb-1 font-display text-lg">
          Evidence from the posting
        </h2>
        <p className="mb-3 text-sm text-muted">
          Only the paragraphs our fields cite. Select a ¶ marker to highlight its paragraph.
        </p>
        {posting.evidenceParagraphs.length === 0 ? (
          <p className="rounded-card border border-dashed border-line-strong px-4 py-6 text-sm text-muted">
            No cited paragraphs to show.
          </p>
        ) : (
          <ol className="space-y-3">
            {posting.evidenceParagraphs.map((paragraph) => (
              <li
                key={paragraph.id}
                id={paragraphAnchor(paragraph.id)}
                tabIndex={-1}
                className="scroll-mt-6 rounded-card border border-line border-l-4 border-l-line-strong bg-surface px-4 py-3 target:border-l-mark-strong target:bg-mark"
              >
                <p className="mb-1 text-xs text-muted">
                  <span className="font-mono">¶{paragraph.id}</span>
                  {paragraph.id === 0 ? " · job board header" : null}
                  {citations.has(paragraph.id) ? (
                    <> · cited for {citations.get(paragraph.id)?.join(", ")}</>
                  ) : null}
                </p>
                <p className="whitespace-pre-line text-sm leading-relaxed">{paragraph.text}</p>
              </li>
            ))}
          </ol>
        )}
      </section>
    </div>
  );
}

export function MatchSummary({
  posting,
  skillNames,
}: {
  posting: PostingDetail;
  skillNames: ReadonlyMap<string, string>;
}) {
  const match = posting.match;
  if (match === null) return null;
  const available = new Set(posting.evidenceParagraphs.map((p) => p.id));
  return (
    <section
      aria-labelledby="match-heading"
      className="rounded-card border border-accent/30 bg-accent-soft px-4 py-3 text-sm"
    >
      <h2 id="match-heading" className="font-medium text-accent-strong">
        Rank {match.rank} in your feed
      </h2>
      {match.why ? (
        <p className="mt-1">
          {match.why}
          <Citations ids={match.whyEvidence} available={available} />
        </p>
      ) : null}
      {match.skillsToLearn.length > 0 ? (
        <p className="mt-2">
          <span className="text-muted">Skills to learn: </span>
          {match.skillsToLearn.map((code, index) => (
            <span key={code}>
              {index > 0 ? ", " : null}
              <SkillName code={code} names={skillNames} />
            </span>
          ))}
        </p>
      ) : null}
    </section>
  );
}
