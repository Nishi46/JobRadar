import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { ExternalLink } from "@/components/external-link";
import { LearnPanel } from "@/components/learn-panel";
import { MatchSummary, PostingEvidence } from "@/components/posting-evidence";
import { SignedOutState } from "@/components/states";
import { getPosting, getSkillNames, SIGNED_OUT, unlessSignedOut } from "@/lib/api/client";
import { formatDate } from "@/lib/format";

export const metadata: Metadata = { title: "Posting" };

type Params = Promise<{ id: string }>;
type SearchParams = Promise<Record<string, string | string[] | undefined>>;

function positiveInt(value: unknown): number | undefined {
  if (typeof value !== "string" || !/^\d+$/.test(value)) return undefined;
  const n = Number(value);
  return Number.isSafeInteger(n) ? n : undefined;
}

export default async function PostingPage({
  params,
  searchParams,
}: {
  params: Params;
  searchParams: SearchParams;
}) {
  const { id } = await params;
  const { match_run_id: matchRunParam } = await searchParams;
  const postingId = positiveInt(id);
  if (postingId === undefined) notFound();
  const matchRunId = positiveInt(matchRunParam);

  const [posting, skillNames] = await Promise.all([
    unlessSignedOut(getPosting(postingId, matchRunId)),
    getSkillNames(),
  ]);
  if (posting === SIGNED_OUT) return <SignedOutState />;
  if (posting === null) notFound();

  return (
    <article className="space-y-6">
      <header>
        <p className="text-sm text-muted">{posting.company}</p>
        <h1 className="font-display text-2xl sm:text-3xl">{posting.title}</h1>
        <p className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm">
          <span className="text-muted">
            {posting.status === "closed" && posting.closedAt
              ? `Closed ${formatDate(posting.closedAt)}`
              : `First seen ${formatDate(posting.firstSeen)}`}
          </span>
          <ExternalLink href={posting.url}>Read the full posting</ExternalLink>
        </p>
      </header>
      <MatchSummary posting={posting} skillNames={skillNames} />
      {/* Only with current facts: the API answers 404 otherwise, and the note's [¶N]
          citations link to the evidence paragraphs rendered below. */}
      {posting.facts !== null && posting.factsFresh ? <LearnPanel postingId={posting.id} /> : null}
      <PostingEvidence posting={posting} skillNames={skillNames} />
    </article>
  );
}
