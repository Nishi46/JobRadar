import { describe, expect, it } from "vitest";

import { ApiError, parseErrorDetail } from "./api/errors";
import { characterCount, describeActionError, RESUME_MAX_CHARS, ResumeInput } from "./profile-form";

describe("parseErrorDetail", () => {
  it("keeps a plain detail string", () => {
    expect(parseErrorDetail({ detail: "not in the skill taxonomy: FOO" })).toBe(
      "not in the skill taxonomy: FOO",
    );
  });

  it("keeps field and message from validation errors, never the echoed input", () => {
    const body = {
      detail: [
        {
          loc: ["body", "resume_text"],
          msg: "String should have at most 50000 characters",
          type: "string_too_long",
          input: "SYNTHETIC RESUME TEXT",
        },
      ],
    };
    const detail = parseErrorDetail(body);
    expect(detail).toEqual([
      { field: "resume_text", message: "String should have at most 50000 characters" },
    ]);
    expect(JSON.stringify(detail)).not.toContain("SYNTHETIC RESUME TEXT");
  });

  it("returns null for bodies that aren't FastAPI errors", () => {
    expect(parseErrorDetail(null)).toBeNull();
    expect(parseErrorDetail({ message: "x" })).toBeNull();
  });
});

describe("describeActionError", () => {
  it("shows the API's reason for a rejected skill code", () => {
    const error = new ApiError(
      "API returned 422",
      "/me/profile",
      422,
      "not in the skill taxonomy: FOO",
    );
    expect(describeActionError(error, "profile")).toMatchObject({
      status: "error",
      details: ["not in the skill taxonomy: FOO"],
    });
  });

  it("words a failed extraction kindly and says nothing changed", () => {
    const error = new ApiError(
      "API returned 502",
      "/me/profile/resume",
      502,
      "resume extraction failed, try again",
    );
    const state = describeActionError(error, "resume");
    expect(state.status).toBe("error");
    if (state.status === "error") {
      expect(state.message).toMatch(/Nothing was changed/);
      expect(state.message).toMatch(/try again/);
    }
  });

  it("distinguishes unreachable, signed out and unexpected errors", () => {
    const message = (error: unknown) => {
      const state = describeActionError(error, "profile");
      return state.status === "error" ? state.message : "";
    };
    expect(message(new ApiError("down", "/me/profile", null))).toMatch(/couldn't reach/);
    expect(message(new ApiError("401", "/me/profile", 401))).toMatch(/signed out/);
    expect(message(new ApiError("500", "/me/profile", 500))).toMatch(/our side/);
    expect(message(new ApiError("503", "/me/profile", 503))).toMatch(/unavailable/);
    expect(message(new Error("boom"))).toMatch(/Something went wrong/);
  });
});

describe("ResumeInput", () => {
  it("rejects blank text", () => {
    expect(ResumeInput.safeParse({ resumeText: "  \n " }).success).toBe(false);
  });

  it("counts code points like Python, so an emoji counts once", () => {
    expect(characterCount("ab😀")).toBe(3);
    const atLimit = "😀".repeat(RESUME_MAX_CHARS);
    expect(ResumeInput.safeParse({ resumeText: atLimit }).success).toBe(true);
    expect(ResumeInput.safeParse({ resumeText: `${atLimit}x` }).success).toBe(false);
  });
});
