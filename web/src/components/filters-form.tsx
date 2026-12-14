"use client";

import { type FormEvent, useId, useState } from "react";

import { Seniority, Track, type MatchFilters } from "@/lib/api/schemas";
import { SENIORITY_LABEL, TRACK_LABEL } from "@/lib/format";
import type { FiltersInput } from "@/lib/profile-form";

import { buttonClass, CheckboxGroup, FormStatus, inputClass, parseOptionalInt } from "./form-bits";
import { type FormAction, useFormAction } from "./use-form-action";

export function parseLocations(text: string): string[] {
  const seen = new Set<string>();
  for (const line of text.split("\n")) {
    const location = line.trim();
    if (location !== "") seen.add(location);
  }
  return [...seen];
}

// Hard filters: a posting that fails one never reaches the ranking. Saved whole (PATCH filters).
export function FiltersForm({
  filters,
  action,
}: {
  filters: MatchFilters;
  action: FormAction<FiltersInput>;
}) {
  const id = useId();
  const [tracks, setTracks] = useState(filters.tracks);
  const [seniorities, setSeniorities] = useState(filters.seniorities);
  const [locations, setLocations] = useState(filters.locations.join("\n"));
  const [remoteOk, setRemoteOk] = useState(filters.remoteOk);
  const [minPay, setMinPay] = useState(filters.minPayUsd?.toString() ?? "");
  const { state, pending, run } = useFormAction(action);

  const minPayValue = parseOptionalInt(minPay.replace(/[,$\s]/g, ""));

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (minPayValue === "invalid") return;
    run({
      tracks,
      seniorities,
      locations: parseLocations(locations),
      remoteOk,
      minPayUsd: minPayValue,
    });
  }

  return (
    <form onSubmit={submit} className="space-y-6" aria-busy={pending}>
      <CheckboxGroup
        legend="Tracks"
        hint="Leave all unchecked to see every track."
        options={Track.options}
        labels={TRACK_LABEL}
        selected={tracks}
        onChange={setTracks}
      />
      <CheckboxGroup
        legend="Seniority"
        hint="Leave all unchecked to see every level."
        options={Seniority.options}
        labels={SENIORITY_LABEL}
        selected={seniorities}
        onChange={setSeniorities}
      />

      <div className="grid gap-4 sm:grid-cols-2">
        <div>
          <label htmlFor={`${id}-locations`} className="block text-sm font-medium">
            Locations
          </label>
          <textarea
            id={`${id}-locations`}
            value={locations}
            onChange={(event) => setLocations(event.target.value)}
            rows={4}
            aria-describedby={`${id}-locations-help`}
            placeholder={"New York, NY\nSan Francisco, CA"}
            className={`${inputClass} mt-1`}
          />
          <p id={`${id}-locations-help`} className="mt-1 text-xs text-muted">
            One per line, like &ldquo;New York, NY&rdquo; or &ldquo;London, United Kingdom&rdquo;.
            Leave empty for anywhere.
          </p>
        </div>
        <div className="space-y-4">
          <label className="flex min-h-11 items-center gap-2 text-sm font-medium">
            <input
              type="checkbox"
              checked={remoteOk}
              onChange={(event) => setRemoteOk(event.target.checked)}
              className="accent-accent"
            />
            Include remote roles
          </label>
          <div>
            <label htmlFor={`${id}-min-pay`} className="block text-sm font-medium">
              Minimum pay (USD per year)
            </label>
            <input
              id={`${id}-min-pay`}
              inputMode="numeric"
              value={minPay}
              onChange={(event) => setMinPay(event.target.value)}
              aria-invalid={minPayValue === "invalid"}
              aria-describedby={`${id}-min-pay-help`}
              placeholder="150000"
              className={`${inputClass} mt-1 min-h-11`}
            />
            <p
              id={`${id}-min-pay-help`}
              className={`mt-1 text-xs ${minPayValue === "invalid" ? "text-danger-ink" : "text-muted"}`}
            >
              {minPayValue === "invalid"
                ? "Use a whole number of dollars, or leave it blank."
                : "Leave blank for no minimum."}
            </p>
          </div>
        </div>
      </div>

      <button type="submit" disabled={pending || minPayValue === "invalid"} className={buttonClass}>
        {pending ? "Saving…" : "Save filters"}
      </button>
      <FormStatus state={state} />
    </form>
  );
}
