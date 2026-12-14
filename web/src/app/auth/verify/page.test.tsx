import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { VerifyState } from "@/lib/auth-form";

const verifyAction = vi.hoisted(() =>
  vi.fn<(previous: VerifyState, input: { token: string }) => Promise<VerifyState>>(),
);

vi.mock("../actions", () => ({ verifyAction }));

const { default: VerifyPage } = await import("./page");

const fetchSpy = vi.fn();

beforeEach(() => {
  vi.stubGlobal("fetch", fetchSpy);
  window.history.replaceState(null, "", "/auth/verify?token=secret-token");
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

async function renderPage(token: string | undefined) {
  const params = token === undefined ? {} : { token };
  render(await VerifyPage({ searchParams: Promise.resolve(params) }));
}

describe("/auth/verify", () => {
  it("renders a button and uses neither the API nor the action on render", async () => {
    await renderPage("secret-token");
    expect(screen.getByRole("button", { name: "Sign in" })).toBeInTheDocument();
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(verifyAction).not.toHaveBeenCalled();
  });

  it("strips the token from the address bar once mounted", async () => {
    await renderPage("secret-token");
    await waitFor(() => expect(window.location.search).toBe(""));
    expect(window.location.pathname).toBe("/auth/verify");
  });

  it("sends the token only when the button is pressed", async () => {
    verifyAction.mockResolvedValue({ status: "error", message: "Try again." });
    await renderPage("secret-token");
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Try again."));
    expect(verifyAction).toHaveBeenCalledWith({ status: "idle" }, { token: "secret-token" });
  });

  it("offers a new link when this one expired or was used", async () => {
    verifyAction.mockResolvedValue({ status: "expired", message: "This link expired." });
    await renderPage("secret-token");
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("This link expired."));
    expect(screen.getByRole("link", { name: "Get a new sign-in link" })).toHaveAttribute(
      "href",
      "/sign-in",
    );
    expect(screen.queryByRole("button", { name: "Sign in" })).not.toBeInTheDocument();
  });

  it("explains a link without a token", async () => {
    await renderPage(undefined);
    expect(screen.getByRole("heading", { name: /incomplete/ })).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
});
