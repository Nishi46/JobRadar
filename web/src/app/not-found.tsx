import Link from "next/link";

import { EmptyState } from "@/components/states";

export default function NotFound() {
  return (
    <EmptyState title="Not found" headingLevel={1}>
      <p>
        That page or posting doesn&apos;t exist, or isn&apos;t in one of your feeds.{" "}
        <Link href="/" className="text-accent underline">
          Back to your matches
        </Link>
      </p>
    </EmptyState>
  );
}
