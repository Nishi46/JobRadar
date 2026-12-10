"use client";

import { RouteError } from "@/components/route-error";

export default function PostingError(props: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return <RouteError title="Could not load this posting" {...props} />;
}
