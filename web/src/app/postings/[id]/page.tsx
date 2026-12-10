import { notFound } from "next/navigation";

import { EmptyState } from "@/components/states";
import { getPosting } from "@/lib/api/client";

type Params = Promise<{ id: string }>;

export default async function PostingPage({ params }: { params: Params }) {
  const { id } = await params;
  const postingId = Number(id);
  if (!Number.isInteger(postingId) || postingId <= 0) notFound();

  const posting = await getPosting(postingId);
  if (posting === null) notFound();

  return (
    <article>
      <h1 className="text-xl font-semibold">{posting.title}</h1>
      <p className="text-sm text-gray-600">
        {posting.company} · {posting.status} ·{" "}
        <a href={posting.url} target="_blank" rel="noopener noreferrer" className="underline">
          original posting
        </a>
      </p>
      {posting.facts === null ? (
        <div className="mt-4">
          <EmptyState title="Not extracted yet">
            This posting has no extracted fields yet. They appear after the next{" "}
            <code>make extract</code>.
          </EmptyState>
        </div>
      ) : (
        // Placeholder: evidence-paragraph highlighting arrives with the posting page in M4.
        <dl className="mt-4 grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-sm">
          <dt className="text-gray-500">Track</dt>
          <dd>{posting.facts.tracks.join(", ")}</dd>
          <dt className="text-gray-500">Seniority</dt>
          <dd>{posting.facts.seniority}</dd>
          <dt className="text-gray-500">Remote</dt>
          <dd>{posting.facts.remotePolicy}</dd>
          <dt className="text-gray-500">Locations</dt>
          <dd>{posting.facts.locations.join(", ") || "—"}</dd>
          <dt className="text-gray-500">Required skills</dt>
          <dd>{posting.facts.requiredSkills.join(", ") || "—"}</dd>
          <dt className="text-gray-500">Preferred skills</dt>
          <dd>{posting.facts.preferredSkills.join(", ") || "—"}</dd>
        </dl>
      )}
    </article>
  );
}
