import type { Metadata } from "next";

import { SkillTable } from "@/components/skill-table";
import { SignedOutState } from "@/components/states";
import { getMarketSkills, SIGNED_OUT, unlessSignedOut } from "@/lib/api/client";
import { formatCount } from "@/lib/format";

export const metadata: Metadata = { title: "Market" };

export default async function MarketPage() {
  const market = await unlessSignedOut(getMarketSkills());
  if (market === SIGNED_OUT) return <SignedOutState />;
  return (
    <>
      <header className="mb-6">
        <h1 className="font-display text-2xl sm:text-3xl">Skills in demand</h1>
        <p className="mt-1 max-w-prose text-sm text-muted">
          How many of the {formatCount(market.totalPostings)} open postings we&apos;ve read list
          each skill as required or preferred. A posting can do both, so the columns overlap.
        </p>
      </header>
      <SkillTable market={market} />
    </>
  );
}
