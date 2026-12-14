import { FeedView } from "@/components/feed-list";
import { SignedOutState } from "@/components/states";
import { getFeed, getSkillNames, SIGNED_OUT, unlessSignedOut } from "@/lib/api/client";

export default async function FeedPage() {
  const [feed, skillNames] = await Promise.all([unlessSignedOut(getFeed()), getSkillNames()]);
  if (feed === SIGNED_OUT) return <SignedOutState />;
  return <FeedView feed={feed} skillNames={skillNames} />;
}
