import { FeedList } from "@/components/feed-list";
import { EmptyState } from "@/components/states";
import { getFeed } from "@/lib/api/client";

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

// Until magic-link sign-in lands, the profile comes from the URL: /?profile=me
export default async function FeedPage({ searchParams }: { searchParams: SearchParams }) {
  const { profile } = await searchParams;
  if (typeof profile !== "string" || profile === "") {
    return (
      <EmptyState title="No profile selected">
        Open <code>/?profile=&lt;name&gt;</code> with a profile created by <code>make profile</code>
        .
      </EmptyState>
    );
  }
  const feed = await getFeed(profile);
  return (
    <>
      <h1 className="mb-4 text-xl font-semibold">Matches for {feed.profile}</h1>
      <FeedList items={feed.items} />
    </>
  );
}
