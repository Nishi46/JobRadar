import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LearnPanel, NoteMarkdown, parseBlocks } from "./learn-panel";

const encoder = new TextEncoder();

// A text/plain stream like the route handler's; `fail` errors it after the chunks.
function streamResponse(chunks: string[], init: { cache?: string; fail?: boolean } = {}) {
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      if (init.fail) controller.error(new TypeError("network error"));
      else controller.close();
    },
  });
  return new Response(body, {
    status: 200,
    headers: { "content-type": "text/plain; charset=utf-8", "x-learn-cache": init.cache ?? "miss" },
  });
}

function errorResponse(status: number) {
  return Response.json({ detail: "nope" }, { status });
}

function stubFetch(...responses: Response[]) {
  const fetchMock = vi.fn(async () => {
    const next = responses.shift();
    if (next === undefined) throw new Error("unexpected fetch");
    return next;
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

async function ask() {
  fireEvent.click(screen.getByRole("button", { name: "What would I need to learn?" }));
}

describe("LearnPanel", () => {
  it("streams the answer from the route handler and marks it fresh", async () => {
    const fetchMock = stubFetch(
      streamResponse(["You have **Python** [¶2].\n\n", "- Learn evals first [¶6]"]),
    );
    render(<LearnPanel postingId={7} />);
    await ask();

    expect(await screen.findByText("Written just now", { exact: false })).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/learn/7");
    expect(init.method).toBe("POST");

    expect(screen.getByText("Python").tagName).toBe("STRONG");
    expect(screen.getByRole("link", { name: "Evidence: paragraph 2" })).toHaveAttribute(
      "href",
      "#para-2",
    );
    expect(screen.getByRole("listitem")).toHaveTextContent("Learn evals first ¶6");
    expect(screen.getByRole("status")).toHaveTextContent("Answer ready.");
    expect(screen.queryByRole("button", { name: "What would I need to learn?" })).toBeNull();
  });

  it("says when the answer was saved earlier", async () => {
    stubFetch(streamResponse(["Saved note [¶2]."], { cache: "hit" }));
    render(<LearnPanel postingId={7} />);
    await ask();
    expect(await screen.findByText("Saved answer from earlier", { exact: false })).toBeVisible();
  });

  it("explains a profile without skills and offers no retry", async () => {
    stubFetch(errorResponse(409));
    render(<LearnPanel postingId={7} />);
    await ask();
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Add your skills to your profile first");
    expect(within(alert).getByRole("link", { name: "Edit your profile" })).toHaveAttribute(
      "href",
      "/profile",
    );
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("retries after an upstream failure", async () => {
    const fetchMock = stubFetch(errorResponse(502), streamResponse(["Second try [¶3]."]));
    render(<LearnPanel postingId={7} />);
    await ask();
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Second try", { exact: false })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("treats a stream cut off mid-way as an error and hides the partial text", async () => {
    stubFetch(streamResponse(["You have Pyth"], { fail: true }));
    render(<LearnPanel postingId={7} />);
    await ask();
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong");
    await waitFor(() => expect(screen.queryByText("You have Pyth", { exact: false })).toBeNull());
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });
});

describe("NoteMarkdown", () => {
  it("never renders HTML or follows links from the model", () => {
    const { container } = render(
      <NoteMarkdown text={'<img src=x onerror="alert(1)"> and [site](javascript:alert(1))'} />,
    );
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("a")).toBeNull();
    expect(container).toHaveTextContent(
      '<img src=x onerror="alert(1)"> and [site](javascript:alert(1))',
    );
  });

  it("links grouped citations and the header", () => {
    render(<NoteMarkdown text="Both [¶0, ¶5]." />);
    expect(screen.getByRole("link", { name: "Evidence: job board header" })).toHaveAttribute(
      "href",
      "#para-0",
    );
    expect(screen.getByRole("link", { name: "Evidence: paragraph 5" })).toBeInTheDocument();
  });

  it("leaves an unclosed marker as text while the stream is mid-way", () => {
    render(<NoteMarkdown text="Learn **evals" />);
    expect(screen.getByText("Learn **evals")).toBeInTheDocument();
  });
});

describe("parseBlocks", () => {
  it("groups paragraphs and lists, and flattens headings", () => {
    expect(parseBlocks("Intro line\ncontinued.\n\n- a\n- b\n1. one\n2) two\n## Next")).toEqual([
      { kind: "p", text: "Intro line continued." },
      { kind: "ul", items: ["a", "b"] },
      { kind: "ol", items: ["one", "two"] },
      { kind: "p", text: "**Next**" },
    ]);
  });
});
