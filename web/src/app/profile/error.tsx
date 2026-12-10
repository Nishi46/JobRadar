"use client";

import { RouteError } from "@/components/route-error";

export default function ProfileError(props: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return <RouteError title="Could not load this profile" {...props} />;
}
