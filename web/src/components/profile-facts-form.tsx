"use client";

import { type FormEvent, type KeyboardEvent, useId, useState } from "react";

import { Seniority, Track, type ProfileFacts } from "@/lib/api/schemas";
import { SENIORITY_LABEL, TRACK_LABEL } from "@/lib/format";
import type { FactsInput } from "@/lib/profile-form";

import { buttonClass, CheckboxGroup, FormStatus, inputClass, parseOptionalInt } from "./form-bits";
import { type FormAction, useFormAction } from "./use-form-action";

export type KnownSkill = { code: string; name: string };

// Review and edit what extraction read from the resume. Saved whole (PATCH facts).
// Skill codes are free to type: the API is the judge of the taxonomy and answers an
// unknown code with a 422, which this form shows next to the button.
export function ProfileFactsForm({
  facts,
  knownSkills,
  action,
}: {
  facts: ProfileFacts;
  knownSkills: KnownSkill[];
  action: FormAction<FactsInput>;
}) {
  const id = useId();
  const [skills, setSkills] = useState(facts.skills);
  const [draft, setDraft] = useState("");
  const [draftError, setDraftError] = useState<string | null>(null);
  const [tracks, setTracks] = useState(facts.tracks);
  const [seniority, setSeniority] = useState(facts.seniority);
  const [years, setYears] = useState(facts.yearsExperience?.toString() ?? "");
  const { state, pending, run } = useFormAction(action);

  const names = new Map(knownSkills.map((s) => [s.code, s.name]));
  const yearsValue = parseOptionalInt(years);

  function addSkill() {
    const code = draft.trim().toUpperCase();
    if (code === "") return;
    if (skills.includes(code)) {
      setDraftError(`${code} is already on your list.`);
      return;
    }
    setSkills([...skills, code]);
    setDraft("");
    setDraftError(null);
  }

  function onDraftKey(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Enter") {
      event.preventDefault(); // add the skill, don't submit the whole form
      addSkill();
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (yearsValue === "invalid") return;
    run({ skills, tracks, seniority, yearsExperience: yearsValue });
  }

  return (
    <form onSubmit={submit} className="space-y-6" aria-busy={pending}>
      <fieldset>
        <legend className="text-sm font-medium">Skills</legend>
        <p className="text-xs text-muted">
          Skills use the radar&apos;s fixed list of codes, so they can be compared with postings.
        </p>
        {skills.length === 0 ? (
          <p className="mt-2 text-sm text-muted">No skills yet.</p>
        ) : (
          <ul className="mt-2 flex flex-wrap gap-2" aria-label="Your skills">
            {skills.map((code) => {
              const name = names.get(code);
              // Not in the market list: either a typo (the API will say so on save) or a
              // real code no open posting asks for right now.
              const unlisted = knownSkills.length > 0 && name === undefined;
              return (
                <li
                  key={code}
                  className={`inline-flex items-center gap-1 rounded-control border py-0.5 pl-2.5 pr-0.5 text-sm ${
                    unlisted
                      ? "border-dashed border-line-strong bg-surface"
                      : "border-line bg-surface"
                  }`}
                >
                  <span>
                    {name ?? <code className="font-mono text-xs">{code}</code>}
                    {name ? (
                      <code className="ml-1 font-mono text-xs text-muted">{code}</code>
                    ) : null}
                    {unlisted ? (
                      <span className="ml-1 text-xs text-muted">(not seen in postings)</span>
                    ) : null}
                  </span>
                  <button
                    type="button"
                    onClick={() => setSkills(skills.filter((s) => s !== code))}
                    aria-label={`Remove ${name ?? code}`}
                    className="inline-flex size-8 items-center justify-center rounded-control text-muted hover:bg-line hover:text-ink"
                  >
                    <span aria-hidden="true">×</span>
                  </button>
                </li>
              );
            })}
          </ul>
        )}
        <div className="mt-3 flex max-w-md gap-2">
          <label htmlFor={`${id}-skill`} className="sr-only">
            Add a skill code
          </label>
          <input
            id={`${id}-skill`}
            value={draft}
            onChange={(event) => {
              setDraft(event.target.value);
              setDraftError(null);
            }}
            onKeyDown={onDraftKey}
            list={`${id}-skill-options`}
            placeholder="Add a skill, e.g. EVALS"
            autoComplete="off"
            aria-describedby={draftError ? `${id}-skill-error` : undefined}
            className={inputClass}
          />
          <datalist id={`${id}-skill-options`}>
            {knownSkills
              .filter((s) => !skills.includes(s.code))
              .map((s) => (
                <option key={s.code} value={s.code}>
                  {s.name}
                </option>
              ))}
          </datalist>
          <button
            type="button"
            onClick={addSkill}
            className="min-h-11 rounded-control border border-line-strong px-3 text-sm"
          >
            Add
          </button>
        </div>
        {draftError ? (
          <p id={`${id}-skill-error`} className="mt-1 text-xs text-danger-ink">
            {draftError}
          </p>
        ) : null}
      </fieldset>

      <CheckboxGroup
        legend="Tracks"
        options={Track.options}
        labels={TRACK_LABEL}
        selected={tracks}
        onChange={setTracks}
      />

      <div className="grid gap-4 sm:grid-cols-2">
        <div>
          <label htmlFor={`${id}-seniority`} className="block text-sm font-medium">
            Seniority
          </label>
          <select
            id={`${id}-seniority`}
            value={seniority}
            onChange={(event) => setSeniority(Seniority.parse(event.target.value))}
            className={`${inputClass} mt-1 min-h-11`}
          >
            {Seniority.options.map((value) => (
              <option key={value} value={value}>
                {SENIORITY_LABEL[value]}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor={`${id}-years`} className="block text-sm font-medium">
            Years of experience
          </label>
          <input
            id={`${id}-years`}
            inputMode="numeric"
            value={years}
            onChange={(event) => setYears(event.target.value)}
            aria-invalid={yearsValue === "invalid"}
            aria-describedby={`${id}-years-help`}
            className={`${inputClass} mt-1 min-h-11`}
          />
          <p
            id={`${id}-years-help`}
            className={`mt-1 text-xs ${yearsValue === "invalid" ? "text-danger-ink" : "text-muted"}`}
          >
            {yearsValue === "invalid"
              ? "Use a whole number, or leave it blank."
              : "Leave blank if unsure."}
          </p>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <button
          type="submit"
          disabled={pending || yearsValue === "invalid"}
          className={buttonClass}
        >
          {pending ? "Saving…" : "Save skills and experience"}
        </button>
      </div>
      <FormStatus state={state} />
    </form>
  );
}
