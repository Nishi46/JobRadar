"""The labeling tool (M3): `make label`, then open http://localhost:8501.

Three modes, picked in the sidebar:

1. Postings: golden-set labels, following docs/LABELING.md.
2. Relevance: grade a match run's top postings 0-3 for the matching eval.
3. Judge labels: say whether each why-note is faithful to the posting, to calibrate the
   LLM judge.

This file only draws widgets. Every decision (order, validation, what is shown) is in
label_logic.py, which has tests. Relevance and judge records belong to agent D's
modules, imported inside their mode functions, so the postings mode works (and this
file imports) even when the database or those modules are unavailable.

The postings view never shows the model's extraction, ATS pay or auto labels, and
doesn't link to the live posting (an Ashby page shows its pay box). Once BLIND_MINIMUM
dev labels were made blind, an unlabeled dev posting's form may start from a pre-label
suggestion (`make prelabel`, a different prompt and model than the extractor); the
banner says so and the saved label records it (`prefill`). The holdout stays blind. The
relevance view shows the run's postings in a fixed shuffle, not the ranker's order, and
not the why-notes.
"""

from datetime import UTC, datetime
from typing import Any

import streamlit as st

from jobradar.evals import io
from jobradar.evals import label_logic as ll
from jobradar.evals.schema import GoldenItem, PostingLabel, Split
from jobradar.taxonomy import SKILL_CODES

MODES = ("Postings", "Relevance", "Judge labels")
SPLITS: tuple[Split, ...] = ("dev", "holdout")


def main() -> None:
    st.set_page_config(page_title="JobRadar labeling", layout="wide")
    mode = st.sidebar.radio("Mode", MODES)
    labeler = st.sidebar.text_input("Labeler", value="me") or "me"
    if mode == MODES[0]:
        postings_mode(labeler)
    elif mode == MODES[1]:
        relevance_mode()
    else:
        judge_mode()


# --- 1. postings (blind) -------------------------------------------------------------


def postings_mode(labeler: str) -> None:
    manifest = io.read_manifest()
    if manifest is None:
        st.info("No golden set yet: run `make golden-sample` first.")
        return
    split: Split = st.sidebar.radio("Split", SPLITS, horizontal=True) or "dev"
    if split == "holdout":
        st.sidebar.warning(
            "Holdout: labeling it is fine. Never look at holdout results while changing prompts."
        )
    labels = io.read_labels(split)
    _sidebar_counts(manifest.items, split, labels)
    blind = ll.blind_count(io.read_labels("dev"))
    suggestions = io.read_suggestions() if split == "dev" else {}
    _sidebar_prefill(split, blind, len(suggestions))

    order = ll.labeling_order(manifest.items, split)
    done = set(labels)
    nav = _nav(split)
    # Jump straight to one posting (e.g. to fix a label after a rule change). Any key in
    # this split works, labeled or not; Back returns to where you were.
    goto = st.sidebar.text_input("Go to posting key", key=f"goto:{split}").strip()
    if goto and st.sidebar.button("Go", key=f"go:{split}"):
        if goto in order:
            if nav["current"] and nav["current"] != goto:
                nav["history"].append(nav["current"])
            nav["current"] = goto
        else:
            st.sidebar.error(f"{goto!r} is not a {split} posting key")
    current = nav["current"]
    if current is None or current not in order:
        current = ll.next_key(order, done=done, skipped=nav["skipped"], after=None)
        nav["current"] = current

    labeled, total = ll.progress(order, done)
    st.progress(labeled / total if total else 1.0, text=f"{split}: {labeled}/{total} labeled")
    if current is None:
        st.success(f"Every {split} item is labeled.")
        if nav["history"] and st.button("Back"):
            nav["current"] = nav["history"].pop()
            st.rerun()
        return

    items = {i.key: i for i in manifest.items}
    start = ll.initial_form(
        items[current],
        split,
        existing=labels.get(current),
        suggestion=suggestions.get(current),
        blind_labeled=blind,
    )
    _label_one(items[current], labels.get(current), start, split, labeler, order, done, nav)


def _sidebar_prefill(split: Split, blind: int, n_suggestions: int) -> None:
    if split == "holdout":
        st.sidebar.caption("Holdout: always blind, no suggestions.")
    elif blind < ll.BLIND_MINIMUM:
        st.sidebar.caption(
            f"Blind dev labels: {blind}/{ll.BLIND_MINIMUM}. Suggestions start after "
            f"{ll.BLIND_MINIMUM}."
        )
    else:
        st.sidebar.caption(f"Blind dev labels: {blind}. Suggestions on ({n_suggestions} made).")


def _sidebar_counts(items: list[GoldenItem], split: Split, labels: dict[str, Any]) -> None:
    # The current split's count comes from the labels already loaded; the other split's
    # count is just a key count, nothing from its labels is shown.
    for s in SPLITS:
        keys = set(labels) if s == split else set(io.read_labels(s))
        n, total = ll.progress(ll.labeling_order(items, s), keys)
        st.sidebar.write(f"**{s}**: {n}/{total} labeled")


def _nav(split: Split) -> dict[str, Any]:
    """Per-split navigation in session state: current key, visited keys (for Back), and
    keys skipped this session. Skips aren't saved: a new session offers them again."""
    key = f"nav:{split}"
    if key not in st.session_state:
        st.session_state[key] = {"current": None, "history": [], "skipped": set()}
    nav: dict[str, Any] = st.session_state[key]
    return nav


def _label_one(
    item: GoldenItem,
    existing: PostingLabel | None,
    start: ll.FormStart,
    split: Split,
    labeler: str,
    order: list[str],
    done: set[str],
    nav: dict[str, Any],
) -> None:
    snapshot = io.read_snapshots().get(item.key)
    problem = ll.snapshot_problem(item, snapshot)
    if problem:
        st.error(f"{item.key}: {problem}. Saving is disabled for this item.")
    left, right = st.columns([3, 2], gap="large")
    with left:
        if snapshot is not None:
            _show_posting(ll.posting_view(snapshot))
        st.caption(f"{item.key} · stratum {item.stratum}" + (" · labeled" if existing else ""))
    with right:
        if start.prefill and existing is None:
            st.warning(
                f"Prefilled by {start.prefill}. Check every field against the posting "
                "and fix what's wrong; tick unsure yourself. Never accept a field unread."
            )
        elif start.prefill:
            st.caption(f"This label started from a suggestion ({start.prefill}).")
        values, action = _label_form(item.key, start.values, disabled=problem is not None)
    if action == "save":
        _save(item, values, start.prefill, split, labeler, order, done, nav)
    elif action == "skip":
        nav["skipped"].add(item.key)
        _advance(item.key, order, done, nav)
    elif action == "back" and nav["history"]:
        nav["current"] = nav["history"].pop()
        st.rerun()


def _show_posting(view: ll.PostingView) -> None:
    st.subheader(view.title)
    # st.text, not markdown: posting text is shown verbatim, so a "*" or "#" in it
    # can't change what the labeler reads.
    st.text(f"[0] {view.header}")
    for pid, text in view.paragraphs:
        st.text(f"[{pid}] {text}")


def _label_form(key: str, v: ll.FormValues, *, disabled: bool) -> tuple[ll.FormValues, str | None]:
    """Draw the form; return its values and which button was pressed (None = none).

    Inside st.form, so typing doesn't rerun the script on every keystroke. Widget keys
    include the item key, so moving to another posting starts from that posting's own
    starting values (ll.initial_form), never from the previous posting's answers.
    """
    unsure: list[str] = []

    def unsure_box(field: str) -> None:
        if st.checkbox(f"unsure: {field}", value=field in v.unsure, key=f"u:{field}:{key}"):
            unsure.append(field)

    with st.form(f"form:{key}"):
        track = st.multiselect("Track", ll.TRACKS, default=v.track, key=f"track:{key}")
        unsure_box("track")
        seniority = _select("Seniority", ll.SENIORITIES, v.seniority, f"sen:{key}")
        unsure_box("seniority")
        years = st.number_input(
            "Minimum years (empty = none stated)",
            min_value=0,
            step=1,
            value=v.years_min,
            key=f"years:{key}",
        )
        unsure_box("years_min")
        locations = st.text_area(
            "Locations (one per line)", value=v.locations_text, key=f"loc:{key}"
        )
        unsure_box("locations")
        st.write("Salary ranges (two-sided pay stated in the description only)")
        salary = st.data_editor(
            _salary_frame(v.salary_rows),
            num_rows="dynamic",
            key=f"salary:{key}",
            column_config={
                "location": st.column_config.TextColumn(
                    "location", help="One of the locations above, or empty", default=""
                ),
                "min": st.column_config.NumberColumn("min", min_value=0, step=1),
                "max": st.column_config.NumberColumn("max", min_value=0, step=1),
                "currency": st.column_config.TextColumn("currency", default="USD"),
                "pay_type": st.column_config.SelectboxColumn(
                    "pay_type", options=list(ll.PAY_TYPES), default="annual_base"
                ),
            },
        )
        unsure_box("salary")
        remote = _select("Remote policy", ll.REMOTE_POLICIES, v.remote_policy, f"rem:{key}")
        unsure_box("remote_policy")
        visa = _select("Visa sponsorship", ll.VISAS, v.visa_sponsorship, f"visa:{key}")
        unsure_box("visa_sponsorship")
        codes = sorted(SKILL_CODES)
        required = st.multiselect(
            "Required skills",
            codes,
            default=v.required_skills,
            format_func=ll.skill_option,
            key=f"req:{key}",
        )
        unsure_box("required_skills")
        preferred = st.multiselect(
            "Preferred skills",
            codes,
            default=v.preferred_skills,
            format_func=ll.skill_option,
            key=f"pref:{key}",
        )
        unsure_box("preferred_skills")
        notes = st.text_area("Notes", value=v.notes, key=f"notes:{key}")
        save_col, skip_col, back_col = st.columns(3)
        with save_col:
            save = st.form_submit_button("Save", type="primary", disabled=disabled)
        with skip_col:
            skip = st.form_submit_button("Skip")
        with back_col:
            back = st.form_submit_button("Back")

    values = ll.FormValues(
        track=list(track),
        seniority=seniority,
        years_min=None if years is None else int(years),
        salary_rows=ll.salary_rows_from_editor(salary.to_dict(orient="list")),
        locations_text=locations or "",
        remote_policy=remote,
        visa_sponsorship=visa,
        required_skills=list(required),
        preferred_skills=list(preferred),
        unsure=unsure,
        notes=notes or "",
    )
    action = "save" if save else "skip" if skip else "back" if back else None
    return values, action


# Explicit column types: from an empty table pandas would infer float for every column,
# and the editor then refuses a text column over float data.
_SALARY_DTYPES = {
    "location": "object",
    "min": "float64",
    "max": "float64",
    "currency": "object",
    "pay_type": "object",
}


def _salary_frame(rows: list[dict[str, Any]]) -> Any:
    import pandas as pd  # a streamlit dependency; untyped, so this returns Any

    data = ll.salary_editor_data(rows)
    return pd.DataFrame({c: pd.Series(data[c], dtype=_SALARY_DTYPES[c]) for c in data})


def _select(label: str, options: tuple[str, ...], value: str | None, key: str) -> str | None:
    # index=None: nothing preselected, so every choice is a deliberate one.
    index = options.index(value) if value in options else None
    choice = st.selectbox(label, options, index=index, key=key)
    return None if choice is None else str(choice)


def _save(
    item: GoldenItem,
    values: ll.FormValues,
    prefill: str | None,
    split: Split,
    labeler: str,
    order: list[str],
    done: set[str],
    nav: dict[str, Any],
) -> None:
    result = ll.build_label(
        item=item, values=values, labeler=labeler, now=datetime.now(UTC), prefill=prefill
    )
    for error in result.errors:
        st.error(error)
    if result.label is None:
        return
    # Warnings don't block, but they are shown once before saving: the second Save of
    # the same values goes through.
    confirm_key = f"confirmed:{item.key}"
    if result.warnings and st.session_state.get(confirm_key) != result.warnings:
        for warning in result.warnings:
            st.warning(warning)
        st.info("Press Save again to keep the label as it is.")
        st.session_state[confirm_key] = result.warnings
        return
    st.session_state.pop(confirm_key, None)
    io.upsert_label(split, result.label)
    done.add(item.key)
    _advance(item.key, order, done, nav)


def _advance(current: str, order: list[str], done: set[str], nav: dict[str, Any]) -> None:
    nav["history"].append(current)
    nav["current"] = ll.next_key(order, done=done, skipped=nav["skipped"], after=current)
    st.rerun()


# --- shared: profile and run picker --------------------------------------------------


def _pick_run(conn: Any) -> tuple[str, int] | None:
    profiles = ll.profiles_with_ok_runs(conn)
    if not profiles:
        st.info("No profile has an ok match run yet: run `make match PROFILE=<name>`.")
        return None
    profile = st.sidebar.selectbox("Profile", profiles)
    if profile is None:
        return None
    runs = ll.ok_runs(conn, str(profile))
    run = st.sidebar.selectbox(
        "Match run (newest first)",
        runs,
        format_func=lambda r: f"run {r.id} · {r.created_at:%Y-%m-%d %H:%M}",
    )
    if run is None:
        return None
    return str(profile), run.id


def _connect() -> Any:
    from jobradar.db import connect

    try:
        return connect(autocommit=True)
    except Exception as e:  # any connection failure: show it instead of a traceback
        st.error(f"Can't reach the database ({e}). Is it up? `make dev`")
        return None


# --- 2. relevance --------------------------------------------------------------------


def relevance_mode() -> None:
    from jobradar.evals import matching

    conn = _connect()
    if conn is None:
        return
    with conn:
        picked = _pick_run(conn)
        if picked is None:
            return
        profile, run_id = picked
        items = ll.relevance_items(conn, run_id, top_n=matching.LABEL_DEPTH)
    if not items:
        st.info("This run has no matches.")
        return

    labels = matching.read_relevance()
    by_key = {i.posting_key: i for i in items}
    order = ll.blind_order(list(by_key), salt=str(run_id))
    keyed = {k: matching.relevance_key(profile, k) for k in order}
    graded = sum(1 for k in order if keyed[k] in labels)
    st.progress(graded / len(order), text=f"{graded}/{len(order)} graded")
    st.caption(
        "Shown in a fixed shuffle, not the ranker's order, and without the why-notes, so "
        "the grade is about the posting and you. A grade carries over to later runs."
    )

    grades: dict[str, int | None] = {}
    with st.form(f"relevance:{run_id}"):
        for k in order:
            i = by_key[k]
            old = labels.get(keyed[k])
            with st.container(border=True):
                st.markdown(f"**{_md(i.title)}** · {_md(i.company)}")
                st.write(f"{', '.join(i.track) or 'track unknown'} · {i.pay}")
                st.markdown(f"[original posting]({i.url})")
                grade = st.radio(
                    "Grade",
                    list(ll.GRADES),
                    index=None if old is None else old.grade,
                    format_func=lambda g: f"{g} {ll.GRADES[g]}",
                    horizontal=True,
                    key=f"grade:{run_id}:{k}",
                )
                grades[k] = None if grade is None else int(grade)
        submitted = st.form_submit_button("Save grades", type="primary")
    if not submitted:
        return
    now = datetime.now(UTC)
    for k, grade in grades.items():
        old = labels.get(keyed[k])
        if grade is None or (old is not None and old.grade == grade):
            continue  # unchanged grades keep their original run id and time
        # model_validate, not the constructor: `grade` is a Literal[0..3] and the
        # radio's int is checked here rather than cast.
        labels[keyed[k]] = matching.RelevanceLabel.model_validate(
            {
                "key": keyed[k],
                "profile": profile,
                "posting_key": k,
                "match_run_id": run_id,
                "grade": grade,
                "labeled_at": now,
            }
        )
    io.write_jsonl(matching.RELEVANCE_PATH, labels.values())
    st.rerun()


# --- 3. judge labels -----------------------------------------------------------------


def judge_mode() -> None:
    from jobradar.evals import judge, plant

    conn = _connect()
    if conn is None:
        return
    with conn:
        picked = _pick_run(conn)
        if picked is None:
            return
        _, run_id = picked
        notes, changed = judge.load_notes(conn, [run_id])
    # A planted posting shows only its planted copy, mixed in blind (D-052).
    notes = plant.label_queue(notes, plant.read_planted())
    if changed:
        # Same rule as the judge: a note about text that has since changed can't be
        # checked against what the ranker read, so neither the judge nor you label it.
        st.caption(f"{len(changed)} note(s) skipped: their posting changed after the run.")
    if not notes:
        st.info("This run has no why-notes to label.")
        return

    labels = io.read_jsonl(judge.JUDGE_LABELS_PATH, judge.JudgeLabel)
    keys = [n.key for n in notes]
    done = sum(1 for k in keys if k in labels)
    st.progress(done / len(keys), text=f"{done}/{len(keys)} labeled")
    st.caption(
        "Faithful = every claim the note makes about the posting is supported by the cited "
        "paragraphs. Claims about you (the profile) are out of scope. The judge's verdicts "
        "are never shown here."
    )
    answers: dict[str, tuple[bool | None, str]] = {}
    with st.form(f"judge:{run_id}"):
        for note, k in zip(notes, keys, strict=True):
            old = labels.get(k)
            with st.container(border=True):
                # Exactly the text the judge reads, so both label the same input.
                shown = judge.render_judge_input(note)
                st.text(shown["posting"])
                st.markdown("**Why-note**")
                st.text(shown["note"])
                choice = st.radio(
                    "Faithful to the posting?",
                    ["yes", "no"],
                    index=None if old is None else (0 if old.faithful else 1),
                    horizontal=True,
                    key=f"faithful:{k}",
                )
                reason = st.text_input(
                    "Reason (optional)", value=old.reason if old else "", key=f"reason:{k}"
                )
                answers[k] = (None if choice is None else choice == "yes", reason or "")
        submitted = st.form_submit_button("Save labels", type="primary")
    if not submitted:
        return
    now = datetime.now(UTC)
    for k, (faithful, reason) in answers.items():
        old = labels.get(k)
        if faithful is None or (old and (old.faithful, old.reason) == (faithful, reason)):
            continue
        labels[k] = judge.JudgeLabel(key=k, faithful=faithful, reason=reason, labeled_at=now)
    io.write_jsonl(judge.JUDGE_LABELS_PATH, labels.values())
    st.rerun()


def _md(text: str) -> str:
    """Escape markdown in a title or company name, which come from the employer."""
    return "".join(f"\\{c}" if c in "\\`*_{}[]()#+-.!|<>~" else c for c in text)


if __name__ == "__main__":
    main()
