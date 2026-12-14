import type { Metadata } from "next";
import type { ReactNode } from "react";

import { DigestForm } from "@/components/digest-form";
import { FiltersForm } from "@/components/filters-form";
import { ProfileFactsForm } from "@/components/profile-facts-form";
import { ResumeForm } from "@/components/resume-form";
import { SignedOutState } from "@/components/states";
import { getProfile, getSkillNames, SIGNED_OUT, unlessSignedOut } from "@/lib/api/client";
import { formatDate } from "@/lib/format";

import {
  saveDigestAction,
  saveFactsAction,
  saveFiltersAction,
  uploadResumeAction,
} from "./actions";

export const metadata: Metadata = { title: "Profile" };

function Section({
  id,
  step,
  title,
  intro,
  children,
}: {
  id: string;
  step: number;
  title: string;
  intro: ReactNode;
  children: ReactNode;
}) {
  return (
    <section aria-labelledby={id} className="rounded-card border border-line bg-surface p-4 sm:p-6">
      <h2 id={id} className="font-display text-lg">
        <span className="mr-2 text-accent" aria-hidden="true">
          {step}.
        </span>
        {title}
      </h2>
      <p className="mb-4 mt-1 max-w-prose text-sm text-muted">{intro}</p>
      {children}
    </section>
  );
}

export default async function ProfilePage() {
  const [profile, skillNames] = await Promise.all([unlessSignedOut(getProfile()), getSkillNames()]);
  if (profile === SIGNED_OUT) return <SignedOutState />;
  const knownSkills = [...skillNames].map(([code, name]) => ({ code, name }));

  return (
    <div className="space-y-6">
      <header>
        <h1 className="font-display text-2xl sm:text-3xl">Your profile</h1>
        <p className="mt-1 text-sm text-muted">
          {profile.name} · updated {formatDate(profile.updatedAt)} ·{" "}
          {profile.hasResume ? "resume on file" : "no resume yet"}
        </p>
      </header>

      <Section
        id="resume-heading"
        step={1}
        title="Resume"
        intro="We read your resume to fill in the next section. You can correct anything we get wrong."
      >
        <ResumeForm hasResume={profile.hasResume} action={uploadResumeAction} />
      </Section>

      <Section
        id="facts-heading"
        step={2}
        title="Skills and experience"
        intro="What we read from your resume. Postings are ranked by how well they match this."
      >
        {/* Keyed by content: a new resume remounts the form with the fresh values, while a
            save that the server echoes back unchanged keeps the "saved" message. */}
        <ProfileFactsForm
          key={JSON.stringify(profile.facts)}
          facts={profile.facts}
          knownSkills={knownSkills}
          action={saveFactsAction}
        />
      </Section>

      <Section
        id="filters-heading"
        step={3}
        title="Filters"
        intro="Hard limits: a posting that misses one never reaches your feed."
      >
        <FiltersForm
          key={JSON.stringify(profile.filters)}
          filters={profile.filters}
          action={saveFiltersAction}
        />
      </Section>

      <Section
        id="digest-heading"
        step={4}
        title="Email"
        intro="An email with postings that newly match you. Every email has a one-click unsubscribe link too."
      >
        {/* Not keyed by the value: a successful save changes it, and remounting would
            wipe the "saved" message. The form tracks what it last saved itself. */}
        <DigestForm enabled={profile.digestEnabled} action={saveDigestAction} />
      </Section>
    </div>
  );
}
