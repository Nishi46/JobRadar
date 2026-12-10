"use client";

import { RouteError } from "@/components/route-error";

export default function MarketError(props: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return <RouteError title="Could not load market data" {...props} />;
}
