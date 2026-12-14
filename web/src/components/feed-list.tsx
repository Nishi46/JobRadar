import Link from "next/link";

import { submitFeedbackAction } from "@/app/feedback/actions";

import type { Feed, FeedItem } from "@/lib/api/schemas";
import {
  formatCount,
  formatDate,
  formatSalary,
  PAY_SOURCE_LABEL,
  REMOTE_LABEL,
  SENIORITY_LABEL,
  TRACK_LABEL,
} from "@/lib/format";

import { ExternalLink } from "./external-link";
import { FeedbackButtons } from "./feedback-buttons";
import { SkillName } from "./skill-name";
import { EmptyState, Notice } from "./states";

export function FeedView({
  feed,
  skillNames = new Map(),
}: {
  feed: Feed;
  skillNames?: ReadonlyMap<string, string>;
}) {
  const run = feed.matchRun;
  if (run === null) {
    return (
      <EmptyState title="No matches yet" headingLevel={1}>
        <p>
          Matching hasn&apos;t run for your profile yet. Add your resume and filters on your{" "}
          <Link href="/profile" className="text-accent underline">
            profile
          </Link>
          ; your ranked roles show up here after the next match run.
        </p>
      </EmptyState>
    );
  }
  return (
    <>
      <header className="mb-6">
        <h1 className="font-display text-2xl sm:text-3xl">Your matches</h1>
        <p className="mt-1 text-sm text-muted">
          Ranked {formatDate(run.createdAt)} · {formatCount(run.passedFilters)} of{" "}
          {formatCount(run.candidates)} postings passed your filters
        </p>
      </header>
      {run.status === "rerank_failed" ? (
        <div className="mb-4">
          <Notice>
            The ranking model failed on this run, so these are in a simpler skill-overlap order and
            have no &ldquo;why it matches&rdquo; notes.
          </Notice>
        </div>
      ) : null}
      {feed.items.length === 0 ? (
        <EmptyState title="Nothing passed your filters">
          <p>
            Try loosening a filter on your{" "}
            <Link href="/profile" className="text-accent underline">
              profile
            </Link>{" "}
            (tracks, seniority, locations or minimum pay).
          </p>
        </EmptyState>
      ) : (
        <ol className="space-y-4" aria-label="Matched postings, best first">
          {feed.items.map((item) => (
            <FeedCard
              key={item.postingId}
              item={item}
              matchRunId={run.id}
              skillNames={skillNames}
            />
          ))}
        </ol>
      )}
    </>
  );
}

// Extraction failed for the posting: no fields to show, or to report as wrong.
function hasFields(item: FeedItem): boolean {
  return !(item.track === null && item.seniority === null && item.remotePolicy === null);
}

function Fields({ item }: { item: FeedItem }) {
  if (!hasFields(item)) {
    return <p className="text-sm text-muted">We couldn&apos;t extract fields for this posting.</p>;
  }
  const chips = [
    ...(item.track ?? []).map((track) => TRACK_LABEL[track]),
    item.seniority ? SENIORITY_LABEL[item.seniority] : null,
    item.remotePolicy ? REMOTE_LABEL[item.remotePolicy] : null,
  ].filter((chip): chip is string => chip !== null);
  return (
    <dl className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-[max-content_1fr]">
      <dt className="sr-only">Role</dt>
      <dd className="flex flex-wrap gap-1.5 sm:col-span-2">
        {chips.map((chip) => (
          <span key={chip} className="rounded-control border border-line px-2 py-0.5">
            {chip}
          </span>
        ))}
      </dd>
      {item.locations && item.locations.length > 0 ? (
        <>
          <dt className="text-muted">Locations</dt>
          <dd>{item.locations.join(" · ")}</dd>
        </>
      ) : null}
      <dt className="text-muted">Pay</dt>
      <dd>
        {item.displaySalary.length === 0 ? (
          <span className="text-muted">Not published</span>
        ) : (
          <>
            <ul>
              {item.displaySalary.map((range, index) => (
                <li key={index}>{formatSalary(range)}</li>
              ))}
            </ul>
            {item.paySource ? (
              <span className="text-xs text-muted">{PAY_SOURCE_LABEL[item.paySource]}</span>
            ) : null}
          </>
        )}
      </dd>
    </dl>
  );
}

export function FeedCard({
  item,
  matchRunId,
  skillNames,
}: {
  item: FeedItem;
  matchRunId: number;
  skillNames: ReadonlyMap<string, string>;
}) {
  const closed = item.postingStatus === "closed";
  const detailHref = `/postings/${item.postingId}?${new URLSearchParams({
    match_run_id: String(matchRunId),
  })}`;
  return (
    <li
      className={`rounded-card border border-line bg-surface p-4 sm:p-5 ${closed ? "opacity-75" : ""}`}
    >
      <article aria-labelledby={`posting-${item.postingId}`}>
        <div className="flex gap-3 sm:gap-4">
          <p
            className="font-display text-2xl leading-none text-accent tabular-nums sm:text-3xl"
            aria-label={`Rank ${item.rank}`}
          >
            {item.rank}
          </p>
          <div className="min-w-0 flex-1 space-y-3">
            <header>
              <h2 id={`posting-${item.postingId}`} className="text-base font-semibold sm:text-lg">
                <Link href={detailHref} className="hover:underline">
                  {item.title}
                </Link>
              </h2>
              <p className="text-sm text-muted">
                {item.company}
                {closed ? (
                  <span className="ml-2 rounded-control bg-line px-1.5 py-0.5 text-xs text-ink">
                    Closed
                  </span>
                ) : null}
              </p>
            </header>
            <Fields item={item} />
            {!item.factsFresh ? (
              <Notice>
                The posting changed after we read it; these fields may be out of date.
              </Notice>
            ) : null}
            {item.why ? (
              <blockquote className="border-l-2 border-accent pl-3 text-sm">
                <span className="sr-only">Why it matches: </span>
                {item.why}
              </blockquote>
            ) : null}
            {item.skillsToLearn.length > 0 ? (
              <p className="text-sm">
                <span className="text-muted">Skills to learn: </span>
                {item.skillsToLearn.map((code, index) => (
                  <span key={code}>
                    {index > 0 ? ", " : null}
                    <SkillName code={code} names={skillNames} />
                  </span>
                ))}
              </p>
            ) : null}
            <p className="flex flex-wrap gap-x-5 gap-y-1 text-sm">
              <Link
                href={detailHref}
                className="font-medium text-accent underline underline-offset-2"
              >
                See the evidence<span className="sr-only"> for {item.title}</span>
              </Link>
              <ExternalLink href={item.url}>
                Original posting<span className="sr-only"> at {item.company}</span>
              </ExternalLink>
            </p>
            <FeedbackButtons
              postingId={item.postingId}
              matchRunId={matchRunId}
              title={item.title}
              initial={item.myFeedback}
              hasFields={hasFields(item)}
              action={submitFeedbackAction}
            />
          </div>
        </div>
      </article>
    </li>
  );
}
