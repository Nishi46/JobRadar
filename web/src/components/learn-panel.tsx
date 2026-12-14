"use client";

import { useCompletion } from "@ai-sdk/react";
import Link from "next/link";
import { type ReactNode, useCallback, useState } from "react";

import { buttonClass } from "./form-bits";
import { paragraphAnchor } from "./posting-evidence";

// "What would I need to learn for this role?" on the posting page (PLAN M4).
//
// Streaming uses the Vercel AI SDK's useCompletion with the plain-text protocol: the
// route handler (app/api/learn/[postingId]) passes the API's text stream through, and the
// hook appends each chunk to `completion` as it arrives. A custom `fetch` reads what the
// hook doesn't expose: the HTTP status (for a specific error message) and the
// x-learn-cache header (to say whether this answer was saved earlier or written now).
//
// The note is model output, so it is rendered by a tiny markdown subset renderer that
// only ever creates React elements: no HTML string is ever parsed or injected, links in
// the text are not followed, and the only anchors made are [¶N] citations pointing at
// this page's own evidence paragraphs.

type Origin = "hit" | "miss" | null;

const ERROR_MESSAGES: Record<number, string> = {
  401: "Sign in to see what you would need to learn.",
  404: "We can't answer for this posting: its fields haven't been read yet.",
  409: "Add your skills to your profile first, so there is something to compare.",
  503: "Answers aren't available on this server right now.",
};
const GENERIC_ERROR = "Something went wrong while writing the answer.";
// No retry for these: trying again gives the same answer until something else changes.
const FINAL_STATUSES = new Set([401, 404, 409]);

export function LearnPanel({ postingId }: { postingId: number }) {
  const [origin, setOrigin] = useState<Origin>(null);
  // null until a response arrives, and when the API was unreachable.
  const [httpStatus, setHttpStatus] = useState<number | null>(null);

  const trackingFetch = useCallback(
    async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      setHttpStatus(null);
      setOrigin(null);
      const response = await fetch(input, init);
      setHttpStatus(response.status);
      if (response.ok) setOrigin(response.headers.get("x-learn-cache") === "hit" ? "hit" : "miss");
      return response;
    },
    [],
  );

  const { completion, complete, error, isLoading } = useCompletion({
    api: `/api/learn/${postingId}`,
    streamProtocol: "text",
    fetch: trackingFetch,
  });

  const ask = () => {
    void complete("");
  };
  const started = isLoading || completion !== "" || error !== undefined;
  const failedStatus = httpStatus;

  return (
    <section
      aria-labelledby="learn-heading"
      className="rounded-card border border-line bg-surface px-5 py-4"
    >
      <h2 id="learn-heading" className="font-display text-lg">
        What would I need to learn?
      </h2>

      {!started ? (
        <div className="mt-2 space-y-3">
          <p className="max-w-prose text-sm text-muted">
            Compares the skills on your profile with what this posting asks for, and suggests what
            to learn first. The first answer takes a few seconds; after that it&apos;s saved.
          </p>
          <button type="button" onClick={ask} className={buttonClass}>
            What would I need to learn?
          </button>
        </div>
      ) : null}

      {/* Announces state changes; the answer itself is read once it's complete. */}
      <p role="status" aria-live="polite" className="sr-only">
        {isLoading ? "Writing your answer…" : completion !== "" && !error ? "Answer ready." : ""}
      </p>

      {isLoading && completion === "" ? (
        <p aria-hidden="true" className="mt-3 text-sm text-muted motion-safe:animate-pulse">
          Reading the posting…
        </p>
      ) : null}

      {completion !== "" && !error ? (
        <div className="mt-3 space-y-2">
          <div aria-busy={isLoading} className="max-w-prose space-y-2 text-sm leading-6">
            <NoteMarkdown text={completion} />
          </div>
          {!isLoading ? (
            <p className="text-xs text-muted">
              {origin === "hit" ? "Saved answer from earlier" : "Written just now"} · AI-generated
              from this posting&apos;s extracted fields; check the cited paragraphs.
            </p>
          ) : null}
        </div>
      ) : null}

      {error ? (
        <div role="alert" className="mt-3 space-y-2 text-sm">
          <p className="rounded-control border border-danger-ink/30 bg-danger-soft px-3 py-2 text-danger-ink">
            {(failedStatus !== null && ERROR_MESSAGES[failedStatus]) || GENERIC_ERROR}
            {failedStatus === 409 ? (
              <>
                {" "}
                <Link href="/profile" className="underline">
                  Edit your profile
                </Link>
              </>
            ) : null}
          </p>
          {failedStatus === null || !FINAL_STATUSES.has(failedStatus) ? (
            <button
              type="button"
              onClick={ask}
              className="inline-flex min-h-11 items-center rounded-control border border-line-strong px-4 text-sm hover:bg-accent-soft"
            >
              Try again
            </button>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}

// --- markdown subset -----------------------------------------------------------------
//
// Enough for what the prompt asks for (paragraphs, bullet and numbered lists, **bold**,
// *italic*, `code`, [¶N] citations), and forgiving of a half-written stream: an unclosed
// marker just shows as its literal characters until the closing one arrives.

type Block = { kind: "p"; text: string } | { kind: "ul" | "ol"; items: string[] };

const BULLET = /^\s*[-*+]\s+(.*)$/;
const NUMBERED = /^\s*\d+[.)]\s+(.*)$/;
const HEADING = /^\s*#{1,6}\s+(.*)$/;

export function parseBlocks(text: string): Block[] {
  const blocks: Block[] = [];
  let paragraph: string[] = [];
  const flush = () => {
    if (paragraph.length > 0) blocks.push({ kind: "p", text: paragraph.join(" ") });
    paragraph = [];
  };
  for (const line of text.split(/\r?\n/)) {
    const bullet = BULLET.exec(line);
    const numbered = bullet ? null : NUMBERED.exec(line);
    if (bullet || numbered) {
      flush();
      const kind = bullet ? "ul" : "ol";
      const item = (bullet ?? numbered)?.[1] ?? "";
      const last = blocks.at(-1);
      if (last && last.kind === kind) last.items.push(item);
      else blocks.push({ kind, items: [item] });
    } else if (line.trim() === "") {
      flush();
    } else {
      const heading = HEADING.exec(line);
      // Headings aren't asked for; shown as a bold line rather than a page-level heading.
      paragraph.push(heading ? `**${heading[1]}**` : line.trim());
    }
  }
  flush();
  return blocks;
}

const INLINE = /(\*\*[^*\n]+\*\*|`[^`\n]+`|\[¶[^\]\n]*\]|\*[^*\s][^*\n]*\*|_[^_\s][^_\n]*_)/g;

function Citation({ id }: { id: number }) {
  return (
    <a
      href={`#${paragraphAnchor(id)}`}
      aria-label={id === 0 ? "Evidence: job board header" : `Evidence: paragraph ${id}`}
      className="rounded-control bg-mark px-1 font-mono text-xs text-ink hover:bg-mark-strong"
    >
      ¶{id}
    </a>
  );
}

export function renderInline(text: string): ReactNode[] {
  return text.split(INLINE).map((part, index) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return <strong key={index}>{renderInline(part.slice(2, -2))}</strong>;
    }
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return (
        <code key={index} className="font-mono text-xs">
          {part.slice(1, -1)}
        </code>
      );
    }
    if (part.startsWith("[¶") && part.endsWith("]")) {
      const ids = [...part.matchAll(/¶\s*(\d+)/g)].map((m) => Number(m[1]));
      if (ids.length === 0) return part;
      return (
        <span key={index} className="inline-flex gap-1 align-baseline">
          {ids.map((id, i) => (
            <Citation key={`${id}-${i}`} id={id} />
          ))}
        </span>
      );
    }
    if (
      ((part.startsWith("*") && part.endsWith("*")) ||
        (part.startsWith("_") && part.endsWith("_"))) &&
      part.length > 2
    ) {
      return <em key={index}>{renderInline(part.slice(1, -1))}</em>;
    }
    return part;
  });
}

export function NoteMarkdown({ text }: { text: string }) {
  return (
    <>
      {parseBlocks(text).map((block, index) => {
        if (block.kind === "p") return <p key={index}>{renderInline(block.text)}</p>;
        const List = block.kind;
        return (
          <List
            key={index}
            className={`space-y-1 pl-5 ${block.kind === "ul" ? "list-disc" : "list-decimal"}`}
          >
            {block.items.map((item, i) => (
              <li key={i}>{renderInline(item)}</li>
            ))}
          </List>
        );
      })}
    </>
  );
}
