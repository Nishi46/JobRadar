"use client";

import { RouteError } from "@/components/route-error";

export default function FeedError(props: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return <RouteError title="Could not load your matches" {...props} />;
}
