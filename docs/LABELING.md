# Labeling guide

How to label the golden set (posting labels), match relevance and why-note faithfulness.
The labeling tool is `make label` (http://localhost:8501).

**These rules decide what is correct, not the model.** They start from DESIGN.md §5 and the
current extraction prompt (`prompts/extract_posting.v1.md`). Where the two agree, that is
the rule. The cases that needed a call are settled under [Decisions](#decisions-2026-11-29)
(D-033); each answer is also written into its field's section and into `docs/DECISIONS.md`. If it differs from the prompt, the prompt
changes as well (new version, `make eval`). The label never changes to match the prompt.

## The rules in short

- **Label what the posting says, not what is typical.** "Unknown", "unstated", empty and
  null are real answers. A guess that turns out wrong is worse than "unknown"
  (DESIGN §6).
- **Blind.** The tool shows the posting the way the model sees it: paragraph `[0]` (the
  job-board header: company, title, locations, departments, ATS workplace hints) and then
  the description paragraphs `[1]`, `[2]`, … It never shows the model's extraction, the
  ATS pay or the automatic labels, and it has no link to the live posting (an Ashby page
  shows its pay box). Don't look them up somewhere else while you label.
- **Suggestions, only after 20 blind dev labels.** Once 20 dev postings were labeled
  from a blank form, an unlabeled dev posting may open prefilled with a draft from
  `make prelabel` (a separate prompt and model, never the extractor; D-042). A yellow
  banner names its source. The draft is a starting point, not an answer: **check every
  field against the posting** and fix what's wrong, exactly as if you had filled it in
  yourself. Tick "unsure" yourself (it is never prefilled). A draft that is wrong but
  looks plausible is the main risk, so read the posting first and the draft second. The
  saved label records that it was prefilled, so blind and prefilled labels can be
  compared later.
- **Unsure is allowed.** Tick "unsure" next to a field when you can't decide after reading
  the posting carefully. That field is then left out of every metric for this posting.
  This is better than a coin flip that later counts as truth. A field marked unsure can be
  left blank. Write in Notes why you were unsure: those notes are how open questions get
  found.
- **One pass, no rereading the model.** If you go Back to fix a label, fix it because you
  reread the *posting*, never because you saw a metric.
- **Holdout.** You can label holdout items (pick the split in the sidebar). The holdout
  is always blind: no suggestions, at any count. After labeling, never look at holdout
  results while you change prompts.

## Fields

### Track (one or more)

| Code | Use when the role's main work is… |
|---|---|
| `platform` | building what other engineers or the product run on: agent runtimes and harnesses, LLM and eval infrastructure, durable workflows, developer platforms, APIs, SDKs |
| `product` | building user-facing AI features end to end: full-stack and UI work, tool calling and structured outputs inside the product |
| `forward_deployed` | working directly with customers to deploy, integrate or customize the product (forward-deployed, deployment or solutions engineer) |
| `research` | training models or developing new ML methods |
| `other` | a real role that isn't AI engineering: sales, PM, design, recruiting, or engineering that doesn't build AI/LLM systems |
| `unknown` | the posting doesn't say enough to tell. Never combined with another track |

- Include every track the work **clearly covers**, not tracks that are only mentioned in
  passing. "Full-stack engineer building our agent product and the platform it runs on" →
  `[platform, product]`.
- "Backend engineer, payments", at an AI company, with no AI or LLM work in the
  description → `other`.
- A title alone ("Software Engineer") with a description about the company only →
  `unknown`.

### Seniority (one)

`junior`, `mid`, `senior`, `staff_plus`, `manager`, `unknown`. Decide from the whole
posting, not only the title.

- Staff, Principal, Distinguished or equivalent → `staff_plus`.
- `manager` only if the role manages people (direct reports, hiring and growing a team).
  A "Lead" that doesn't manage people is `staff_plus`. "Tech Lead, 3 reports" → `manager`.
  This holds outside engineering too: "People Operations Lead", "Deployment Lead" with no
  reports → `staff_plus`, even when the years asked for alone would say `senior`.
  *(decision 15)*
- "Member of Technical Staff" and "Founding Engineer" don't state a level by themselves.
- A span of levels ("Senior/Staff") → the lowest one (`senior`). *(decision 1)*
- "All Levels", or a posting that describes several levels without naming the lowest
  (only "at the Senior level…", "at the Staff level…" as growth paths) → the years
  decide; with no years, `unknown`. *(decision 16)*
- New grad, and "early-career" or a fixed-term fellowship for early-career people →
  `junior`. *(decision 17)* Internships and co-ops are not in the golden set at all (the
  sampler excludes them); if one slipped through, Skip it and note it. *(decision 2)*
- No level stated anywhere: the experience asked for decides it. Under 2 years →
  `junior`, 2–4 → `mid`, 5–7 → `senior`, 8+ → `staff_plus`. Neither a level nor years →
  `unknown`. Example: "Founding Engineer, 5+ years" → `senior`.

### Minimum years (`years_min`)

The lowest number of years of experience asked for, as a whole number. Leave it empty
when none is stated.

- "3+ years with an advanced degree, or 7+ years" → 3. "3–10+ years" → 3.
- "Lowest" is about alternatives, not sub-requirements. "5+ years of experience,
  including 2+ in RL" or "8+ years, 2+ managing" → the overall number (5, 8).
  *(decision 13)*
- Ignore years that aren't asked of the candidate (company age, team tenure, "our
  5-year-old platform").
- "Several years" or "significant experience" → empty (not a number).

### Salary ranges

Only **two-sided pay stated with numbers in the description** (paragraphs 1 onward). If
the description states no pay, leave the table empty. Never estimate.

One row per range: `location`, `min`, `max`, `currency`, `pay_type`.

- `min`/`max`: whole numbers in the currency's units. "$180K" → 180000, "$180.5K" →
  180500, "$185,000" → 185000. A single figure ("$200,000") → `min` = `max` = 200000.
- **Skip** one-sided figures ("up to $250K", "starting at $150K"). *(decision 5)*
- Ignore equity, bonuses and benefits.
- `currency`: ISO 4217 code. "£" GBP, "€" EUR, "CA$" or "CAD" → CAD. A bare "$" is the
  dollar of the job's country: USD for a US job, CAD for Canada, AUD for Australia, SGD
  for Singapore, unless the posting names the currency. *(decision 14)*
- No currency at all (no symbol, no code: "172K-220K base") → **skip** the range: any
  currency would be a guess. *(decision 18)*
- `pay_type`: `annual_base` for a yearly salary, `ote` when stated as on-target earnings
  (base plus commission), `hourly` for an hourly rate ("$85/hr" → 85). **Skip** pay stated
  per month or per week.
- `location`: a range stated for one place goes to that place, written exactly as in your
  locations list. "SF: $200–250K; NYC: $190–240K" → two rows, "San Francisco, CA" and
  "New York, NY".
- A range for a group of places, or not tied to any place ("$180–220K", "all US
  locations: …"): **repeat it once per location it covers**, one row each, written
  exactly as in your locations list. Only when the posting has no locations at all, use
  one row with an empty location. This is how the model writes it too, and the salary
  metric scores it the same as the old empty-location form. *(decision 7, changed
  2026-12-10, D-043)*
- Pay in the header line `[0]` or in an ATS pay box doesn't count. The tool doesn't show
  ATS pay; it is scored separately as an automatic label.

The tool warns about an hourly rate over 1,000 or annual pay under 10,000 (usually a
typo: "180" instead of "180000").

### Locations

The places the job can be done from, from the header and the description, one per line:

- US: "City, ST" with the two-letter state code: "San Francisco, CA", "New York, NY".
  Expand short forms: "SF" → "San Francisco, CA", "NYC" → "New York, NY".
- Elsewhere: "City, Country": "London, United Kingdom", "Toronto, Canada".
- Remote: "Remote - <region>" when a region is stated ("Remote - US", "Remote - Europe"),
  otherwise "Remote". "Remote (US only)" → "Remote - US".
- List each place once. An office the posting mentions only as company background
  ("we also have an office in Berlin") isn't a location of this job.
- The San Francisco Bay Area as a region ("SF Bay Area", "Bay Area", "San Francisco Bay
  Area") → `SFO-BA`. A named city stays a city ("San Francisco, CA", "Palo Alto, CA").
  Other regions ("EMEA", "Greater London") are kept as written. *(decision 8)*

### Remote policy

`onsite`, `hybrid`, `remote`, `unknown`.

- `remote`: can be done fully remote. `hybrid`: part of the week in an office. `onsite`:
  in the office full-time.
- If it differs by location ("hybrid in New York, or remote in the US"), use the most
  flexible option offered (`remote`).
- The ATS workplace hint in `[0]` is a strong hint, but if the description clearly says
  otherwise, follow the description. Header says "Remote", description says "3 days a
  week in our SF office" → `hybrid`.
- Neither the header nor the description says → `unknown`. Don't infer onsite from a city
  name.

### Visa sponsorship

`yes`, `no`, `unstated`.

- `yes`: the posting says it sponsors visas or supports immigration.
- `no`: it says it doesn't sponsor, or requires work authorization without sponsorship
  now or in the future. "Must be authorized to work in the US" by itself is also `no`.
  *(decision 6)*
- `unstated` when the posting says nothing about work authorization or sponsorship.

### Required and preferred skills

Codes from the taxonomy (`docs/SKILLS.md`). The tool shows each code with its description.

- Use a code only when the posting clearly asks the candidate for what the code
  describes. Skip skills with no code (Go, Java); don't stretch a code to cover them.
- Count what is asked of the candidate: qualifications, "you have", "experience with",
  and responsibilities that clearly need the skill ("you'll own our eval suite" → EVALS).
  Don't count the company's products, customers or benefits ("we build voice agents for
  banks" doesn't by itself require VOICE or DOMAIN).
- **Preferred** when the posting hedges: "nice to have", "bonus", "preferred", "a plus",
  "ideally", "familiarity with … is helpful". A tech-stack list without a requirement
  ("our stack: TypeScript, Postgres, AWS") is also preferred.
- **Required**: everything else the posting asks for.
- Each code goes in one list at most. Asked for as both (say, a responsibility and a
  "bonus" line) → required.
- **Alternatives** ("Python or C++", "Python, C++, or similar"): no single one is
  required, so every named one with a code goes in **preferred**. *(decision 12)* (The tool blocks a
  code in both lists, which is almost always a misclick.)

### Notes

Anything that made a field hard, in a few words: "level span Senior/Staff", "pay given
as monthly", "two different remote rules". These notes feed error analysis and the open
questions.

## Relevance labels (matching eval)

For one profile and one match run, the tool shows the run's top 20 postings: title,
company, track, pay and a link to the original posting. They are in a fixed shuffle,
not the ranker's order, and without the why-notes, so that the grade is about you and the
posting. Grade each one:

| Grade | Meaning |
|---|---|
| 0 | not relevant: wrong kind of role, level, place or pay for this profile |
| 1 | maybe: right area, but I probably wouldn't open it |
| 2 | would open: worth reading the posting |
| 3 | would apply |

Grade for the profile you selected (a friend's profile: think about *their* goals). A
grade belongs to the (profile, posting) pair, so it carries over to later runs. Relevance
labels are personal data and live only in `evals/private/` (gitignored).

## Judge labels (why-note faithfulness)

For each "why it matches" note, the tool shows exactly what the LLM judge sees: the
posting header, the paragraphs the note cites, and the note. Answer: **is every claim the
note makes about the posting supported by those paragraphs?**

- `yes` when every claim about the posting (its work, stack, level, pay, location,
  remote policy) is supported by the cited text. Paraphrase is fine.
- `no` when any claim about the posting isn't supported, overstates it ("requires" when
  the posting says "nice to have") or contradicts it. Say which claim in Reason.
- Claims about *you* (the profile: "you have 5 years of Python") are out of scope: the
  judge checks faithfulness to the posting only. Don't mark a note unfaithful because of
  them.
- The judge's verdicts are never shown in the tool. Label first; agreement is computed
  afterwards (`make judge-calibrate`, Cohen's kappa ≥ 0.6 before the judge may gate
  anything).

Line-drawing rules (decided 2026-12-13, D-049):
- **J1** A level inferred from the stated years ("mid-level" for "3+ years" with no level
  named) is `yes`: it follows this guide's seniority rules.
- **J2** A role-type claim the cited text doesn't support is `no`: "a management role" for
  a Product Manager job with nothing about managing people.
- **J3** Calling a skill "a plus" or "a bonus" when the posting doesn't mark it optional is
  `no`. "A bonus match" about *your* fit is out of scope, so `yes`.
- **J4** A paraphrase that keeps the cited meaning is `yes`: "remote" from a cited
  "remote-first" paragraph, "cloud skills" for a Kubernetes paragraph, "context
  engineering" for "give agents the structured context". "5+ years" is a five-year minimum.
- **J5** (decided 2026-12-14, D-053) Calling the job research ("a research role", "the
  research work") is `yes` when the header or cited text names research (a Research title or
  department, "applied research", experiments, developing new methods), or when the main cited
  work is training models or new ML methods (decision 3). It is `no` when the header and cited
  text describe a product engineering role in which training is one duty among deploying,
  building pipelines and integrating models into the product, and research isn't mentioned.

## Decisions (2026-11-29)

Decided before labeling started. Where a decision differs from what the v1 prompt does
(marked **differs**), v1 will be scored wrong on those postings until a new prompt
version adopts the rule. That is expected, and a good first target for error analysis.

| # | Question | Decision | vs prompt v1 |
|---|---|---|---|
| 1 | "Senior/Staff" (a span of levels) | The lower level: `senior` | same |
| 2 | Internships and new grad | Internships and co-ops are **excluded** from the golden set (the sampler drops them by title). New grad → `junior` | new grad: same in effect (years rule); internship exclusion is an eval-set rule |
| 3 | "AI Research Scientist" / "Research Engineer" | `research` only when the main job is training models or new ML methods | same |
| 4 | Solutions Engineer (pre-sales) | `forward_deployed`; pure sales support with no deploy or integration work is `other` | same |
| 5 | One-sided pay ("up to $250K") | Skipped: no range | same |
| 6 | "Must be authorized to work in the US" alone | `no` (not `unstated`) | **differs**: v1 says `unstated` |
| 7 | A range not tied to a place | Repeated once per location it covers (changed 2026-12-10 from "one empty-location row" to match how labels were actually made, D-043) | same |
| 8 | Region names | SF Bay Area as a region → `SFO-BA`; cities stay cities; other regions as written | **differs**: v1 writes its own spelling, so these count as location misses |
| 9 | Monthly or weekly pay | Skipped | same |
| 10 | "Sponsorship considered case by case" | `yes` | same |
| 11 | Player-coach engineering manager with direct reports | `manager` | same as the rule above; v1 may still pick `staff_plus` |
| 12 | Alternative skills ("Python or C++") *(2026-12-10)* | Every named one with a code → preferred | **not covered** by v1 |
| 13 | Years with a sub-requirement ("5+, including 2+ in RL") *(2026-12-10)* | The overall number | not covered by v1; "lowest" there means alternatives |
| 14 | A bare "$" for a job outside the US *(2026-12-10)* | The local dollar (CAD, AUD, SGD…) | **differs**: v1 reads "$" as USD |
| 15 | A non-managing "Lead" outside engineering ("People Operations Lead") *(2026-12-10)* | `staff_plus`, like an engineering Lead, even when the years say `senior` | not covered by v1 |
| 16 | "All Levels", or levels given only as growth paths *(2026-12-10)* | Not a stated level: years decide, else `unknown` | not covered by v1 |
| 17 | "Early-career" roles and fellowships *(2026-12-10)* | `junior`, like new grad | not covered by v1 |
| 18 | Pay with no currency symbol or code ("172K-220K base") *(2026-12-10)* | Skipped: no range | v5 skips it (v1–v4 assigned USD) |

## Where labels go

| What | File | Committed? |
|---|---|---|
| Posting labels, dev | `evals/data/dev/labels.jsonl` | yes |
| Posting labels, holdout | `evals/data/holdout/labels.jsonl` | yes |
| Relevance labels | `evals/private/relevance.jsonl` | no (personal data) |
| Judge labels | `evals/private/judge_labels.jsonl` | no (notes mention the profile) |
| Pre-label suggestions | `evals/private/suggestions.jsonl` | no (derived from posting text; never gold) |

A posting label pins the posting's `content_hash`. If the posting text changes after
sampling, the tool refuses to save a label for it (the runner would refuse a stale label
anyway).
