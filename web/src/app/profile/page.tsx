import { EmptyState } from "@/components/states";
import { getProfile } from "@/lib/api/client";

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

// Read-only placeholder. Resume paste, skill review and filter editing arrive in M4.
export default async function ProfilePage({ searchParams }: { searchParams: SearchParams }) {
  const { profile: name } = await searchParams;
  if (typeof name !== "string" || name === "") {
    return (
      <EmptyState title="No profile selected">
        Open <code>/profile?profile=&lt;name&gt;</code>. Sign-in replaces this in M4.
      </EmptyState>
    );
  }
  const profile = await getProfile(name);
  if (profile === null) {
    return (
      <EmptyState title={`No profile named "${name}"`}>Create one with make profile.</EmptyState>
    );
  }
  return (
    <>
      <h1 className="mb-4 text-xl font-semibold">Profile: {profile.name}</h1>
      <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-sm">
        <dt className="text-gray-500">Tracks</dt>
        <dd>{profile.tracks.join(", ") || "any"}</dd>
        <dt className="text-gray-500">Locations</dt>
        <dd>{profile.locations.join(", ") || "any"}</dd>
        <dt className="text-gray-500">Minimum pay</dt>
        <dd>{profile.minPay === null ? "none" : profile.minPay.toLocaleString("en-US")}</dd>
        <dt className="text-gray-500">Skills</dt>
        <dd>{profile.skills.join(", ") || "none yet"}</dd>
      </dl>
    </>
  );
}
