# RD-01 — Manual walkthrough of the run-plan UI

Gate before step #12 (`RUN_PLAN_UI_ENABLED = true`), `06` gate table and `07` §6b. Screens:
[05-frontend-ux.md](05-frontend-ux.md) §2–§8.

- **Prepared:** 2026-11-29, on `master` `76eff98`.
- **Walked through by:** __________ **Date:** __________ **Browser:** __________
- **Verdict:** ☐ pass ☐ pass with follow-ups ☐ fail

## Setup

| Part | Value |
| --- | --- |
| App | `http://127.0.0.1:5178` (Vite dev server bound to loopback; from another machine: `ssh -L 5178:127.0.0.1:5178 <user>@<server>`) |
| Web code | `master` with `RUN_PLAN_UI_ENABLED = true`, changed in the preparation worktree only, not committed |
| API | `master`, `127.0.0.1:18171` |
| Database | disposable container `agonez-it-rd01`, restored from a scratch copy of the 2026-11-29 backup. Production is not involved |

### Walkthrough data (created through the API)

| Run | id | What it holds | Used in |
| --- | --- | --- | --- |
| **RD-01 A main** | 18 | Starts 26 Nov, 6 weeks. D1, D2 completed; D4 of 29 Nov **in progress**; saved prescriptions for the next session of the other workouts; D6 of 8 Dec **cancelled**. No unapplied changes | §1–§6 |
| **RD-01 B history** | 19 | Starts 2 Nov, 8 weeks. r2 applied: D1 exercise 1 replaced, D1 exercise 5 removed. D1 completed 2 and 9 Nov (old exercise), 16 and 23 Nov (new) | §1, §7 |
| **RD-01 C ended** | 20 | Cancelled run with one completed workout and a saved, unapplied change | §9 |
| **RD-01 plan** | library plan 34 | Source of the three runs. 7 days: D1, D2, D4, D5, D6 training; D3, D7 rest | §8, §10 |

D1…D7 are the day columns of the plan. Run A's run plan is plan 35.

### Rules

- Go in order: later sections use what earlier ones changed.
- Do not change the other (converted, real) runs. Opening them is fine.
- "Tab X" and "tab Y" are two browser tabs of the app.
- Expected numbers hold for a walkthrough on 29 Nov – 2 Dec 2026. Later, past sessions turn
  "missed" and week 2 starts, so counts can differ; note what you see.
- To block one request: DevTools → Network → right-click the request → "Block request URL" (or the
  "Request blocking" panel). Do not use "Offline": the dev server may reload the page.
- Fill the last column: `ok`, or what you saw (screenshot file name, console error).

## 1. Entry points (`05` §2, §3) — runs B and A, read only

| # | ✓ | Step | Expected | Result / notes |
| --- | --- | --- | --- | --- |
| 1.1 | [ ] | Open run B from Execution | Run bar: "Run plan: RD-01 plan · copied from P034 · RD-01 plan" | |
| 1.2 | [ ] | "Manage runs" | Each run shows the same "Run plan: … · copied from …" line; no bare run-plan code instead of it. Close with Esc | |
| 1.3 | [ ] | Look at the tabs | Fifth tab **Run plan** after Loads; no dot on run B | |
| 1.4 | [ ] | Open the Run plan tab of run B | Eyebrow "Run plan", "r2 · applied <date time>", plan name, ownership sentence naming the source ("never affects … in My Plans"), "Edit run plan" and "Save as new plan…". No unapplied banner | |
| 1.5 | [ ] | Current definition | "7 days · 5 workouts · … exercises · … sets"; plan-at-a-glance, read-only: rest days narrow, set summaries like "3 × 6–8 @RIR2", role dot with tooltip. Clicking a day or exercise does nothing. The view's toolbar (lens, show reps) works | |
| 1.6 | [ ] | Modification history | r2 with the note starting "RD-01:" and "36 sessions updated"; r1 "Copied from P034 · … when the run was created" | |
| 1.7 | [ ] | "View" on r1 | Drawer with r1's definition (old D1 exercise 1, exercise 5 present), readable and scrollable. Closes with ×, Esc and a backdrop click; focus returns to "View" | |
| 1.8 | [ ] | Switch the theme (light/dark) with the drawer open or on the tab | Readable in both | |

## 2. Editor in run context (`05` §4) — run A

| # | ✓ | Step | Expected | Result / notes |
| --- | --- | --- | --- | --- |
| 2.1 | [ ] | Run A → Run plan | "r1 · applied …", no unapplied banner, one history entry | |
| 2.2 | [ ] | "Edit run plan" | URL `/execution/runs/18/plan/edit`. No Execution tabs. Eyebrow "Run plan · RD-01 A main"; tabs PLAN, ANALYSIS, MODULATION (disabled) | |
| 2.3 | [ ] | Ownership strip | "You are editing this run's own plan. Changes to days, workouts, exercises and sets reach the run only when you apply them; the name, description, colour and cover update as soon as you save. … in My Plans is not affected." and "r1 applied · draft r2". Cannot be dismissed | |
| 2.4 | [ ] | Identity panel | Caption "Updates immediately — no Apply needed." | |
| 2.5 | [ ] | Days | No "Add training day" button; days have no duplicate (⧉) or remove (×); ↑ ↓, "Add workout unit" on rest days and "Remove workout" are there; note "A running plan keeps its 7-day microcycle. …" | |
| 2.6 | [ ] | Toolbar, nothing changed | Back arrow, status "Up to date", Export JSON, Save as new plan…, "Save draft" (Ctrl S, disabled), "Apply to run…" (disabled) | |
| 2.7 | [ ] | Change only the plan **colour**, press Ctrl+S | Status "Unsaved changes" → "Saved" (not "Saved · not applied"); Apply stays disabled. The new colour shows on the Run plan tab at once | |
| 2.8 | [ ] | ANALYSIS tab, then back | Analyses the working copy, no Execution tabs appear | |
| 2.9 | [ ] | Make any edit, do not save, click the back arrow | Confirm "Leave this plan and discard unsaved changes?"; cancelling keeps the editor and the edit. Then leave and discard | |
| 2.10 | [ ] | Open `/plans/35` directly | Redirects to `/execution/runs/18/plan/edit`; no flash of the library editor; browser Back does not bounce | |
| 2.11 | [ ] | My Plans | No run plan (P035…P037) is listed; "RD-01 plan" is, and its editor is the library one (add/duplicate/remove day, "Save plan", no strip) | |

## 3. Discard (`05` §3) — run A

| # | ✓ | Step | Expected | Result / notes |
| --- | --- | --- | --- | --- |
| 3.1 | [ ] | In the editor change the reps of one set, "Save draft" | Status "Saved · not applied"; "Apply to run…" enabled; strip "r1 applied · draft r2" | |
| 3.2 | [ ] | Back arrow | No confirm (saved changes do not block). Run plan tab: dot on the tab (tooltip/label "Unapplied changes"), banner "You have saved changes that are not applied to this run yet." with "Review & apply…" and "Discard" | |
| 3.3 | [ ] | "Discard", then Cancel in the confirm | Confirm text names r1 and says name, description, colour and cover stay. Nothing changes | |
| 3.4 | [ ] | Tab Y: open the editor, change another set, "Save draft". Tab X (not reloaded): "Discard" → OK | Error "The working copy changed in another window, so nothing was discarded. …"; the banner stays; the tab is re-read | |
| 3.5 | [ ] | "Discard" → OK | Banner and dot disappear without a full-page skeleton; definition unchanged; no new history entry. Editor shows the original sets; the colour from 2.7 stays | |

## 4. The changes for Apply, and Save as new plan… (`05` §4.2, §7) — run A

Make these in the run-plan editor. Change D1 exercise 1 **in place** (pick another exercise in the
same slot; do not delete and re-add the slot).

| # | ✓ | Step | Expected | Result / notes |
| --- | --- | --- | --- | --- |
| 4.1 | [ ] | (a) D1: replace the exercise of exercise 1. (b) D1: remove exercise 5. (c) D2: add one set to exercise 1. (d) D2: add one new exercise at the end, with at least one set. (e) D6: "Remove workout". (f) Move D2 down one place (it becomes D3; D2 becomes the rest day). **Do not save yet** | Edits are possible; day count stays 7; no layout breakage | |
| 4.2 | [ ] | Click "Save as new plan…" now | Notice "Save your changes first."; no dialog | |
| 4.3 | [ ] | "Save draft" | Notice goes; status "Saved · not applied" | |
| 4.4 | [ ] | "Save as new plan…" | Dialog "Save as a new plan in My Plans"; name "RD-01 plan — RD-01 A main" in the focused field; Source: "Current run definition (r1, …)" preselected and "Working copy with unapplied changes"; independence sentence | |
| 4.5 | [ ] | Choose **Working copy**, add " WC" to the name, "Create plan" | `"…" was added to My Plans.` with "Open in My Plans" and "Start a run from it" | |
| 4.6 | [ ] | "Open in My Plans" | Library editor of the new plan with changes (a)–(f); the browser's Back returns | |
| 4.7 | [ ] | Run plan tab → "Save as new plan…" → keep "Current run definition", add " r1" to the name, create, "Start a run from it" | New Run screen; the newest plan (" r1") is preselected. Its definition is the **old** one. Cancel without creating | |
| 4.8 | [ ] | Run plan tab again | Still r1, unapplied banner still there: promotion changed nothing in the run | |

## 5. Apply dialog (`05` §5) — run A

| # | ✓ | Step | Expected | Result / notes |
| --- | --- | --- | --- | --- |
| 5.1 | [ ] | "Review & apply…" | "Checking what will change…" briefly, then "Apply changes to this run?" / "Revision r2 replaces r1 from today (…). Completed workouts keep exactly what you did." | |
| 5.2 | [ ] | Impact lines | ✓ 21 upcoming sessions follow the new plan · ✓ 5 sessions move to their new day from next week · ✓ 23 saved prescriptions keep their loads · + Added: <new exercise> (D2 workout) · − Removed: <exercise 5, named by its slot> (D1 workout) — its history stays in Analysis · − Removed workout: <D6 workout> — 5 upcoming sessions removed; 1 cancelled or missed session stays in history · ⏵ <D4 workout>, in progress, finishes on r1 · "Your cancellations are kept." | |
| 5.3 | [ ] | Warnings | "These saved prescriptions will be discarded:" with 15 lines (name · date · loads kg — reason): 12 of the D6 workout "workout removed", then "exercise replaced", "exercise removed", "sets changed". Second warning: workout comments on removed sessions are deleted and not listed, naming the D6 workout | |
| 5.4 | [ ] | Layout of this long dialog; also at ~700 px width and a short window | Body scrolls; Cancel and "Apply r2" stay reachable | |
| 5.5 | [ ] | Cancel. Open the editor and use "Apply to run…"; close with Esc; reopen and close with a backdrop click | Same impact from the editor; nothing applied each time | |
| 5.6 | [ ] | Still in the editor: block `*run-plan/apply*` in DevTools, open the dialog | "The changes could not be checked." with "Try again". Unblock → "Try again" → review appears | |
| 5.7 | [ ] | Type a note ("RD-01 walkthrough"), block the URL again, "Apply r2" | "The changes could not be applied. Trying again is safe." The review and the note stay | |
| 5.8 | [ ] | Unblock, press "Apply r2" again | "Applying…", controls disabled, dialog closes. Message "Applied as revision r2. 21 upcoming sessions now follow it." with "View run plan"; status "Up to date" or "Saved", strip "r2 applied · draft r3" | |
| 5.9 | [ ] | Run plan tab | r2 applied, no banner, no dot; definition shows the new days; history r2 with the note and "21 sessions updated · 15 prescriptions discarded"; "View" on r1 shows the old definition | |

## 6. Run A after Apply: other screens (`05` §8)

| # | ✓ | Step | Expected | Result / notes |
| --- | --- | --- | --- | --- |
| 6.1 | [ ] | Overview | Latest events: "Run plan modified →", opens the Run plan tab. Completed and in-progress sessions unchanged; D6 sessions gone except the cancelled one; D2 workout on D3 from week 2 | |
| 6.2 | [ ] | Week cards (Overview) and Timeline rows | Setup observation, please judge: the revision mark sits on **week 1** (the week holding the Apply) and reads **r1**, because week 1 itself stays on r1; weeks 2+ read r2 without a mark. Is that understandable? | |
| 6.3 | [ ] | Timeline journal, filter "Plan changes" | "Run plan modified" with the note and a "View run plan →" link that works; link aligned under the entry | |
| 6.4 | [ ] | Timeline: select the cancelled D6 session of 8 Dec → "Restore to scheduled" | Inline "This workout is no longer in the run plan, so its cancellation can't be undone."; the session stays cancelled | |
| 6.5 | [ ] | Analysis queue | No D6 workout; D1 has no removed exercise; the replaced exercise shows the new name and no old "last" loads | |
| 6.6 | [ ] | A workout trace (from Analysis or a Timeline session) | Tabs: the D6 workout carries the "Removed from plan" chip. In D1's trace the removed exercise is the last column with the chip; chip does not break headers | |
| 6.7 | [ ] | Click the removed exercise's column | Exercise trace with "Removed from plan"; no editable prescription | |
| 6.8 | [ ] | Open an editable prescription in Analysis | Note: "Set count, rep range and RIR come from plan revision r2. To change them for future weeks, edit the run plan and apply the changes." | |

## 7. Run B: load histories across a replaced exercise (`05` §8)

| # | ✓ | Step | Expected | Result / notes |
| --- | --- | --- | --- | --- |
| 7.1 | [ ] | Loads, select only the D1 workout's first series, scale kg | Line **broken** between 9 Nov and 16 Nov (40 → 42.5, then 50 → 52.5); no connecting segment | |
| 7.2 | [ ] | Hover the points | Tooltip names the old exercise before the break, the new one after | |
| 7.3 | [ ] | Scale "relative" | Each part starts from its own first value (no jump to a value relative to the other exercise) | |
| 7.4 | [ ] | Sidebar | The series is named after the **new** exercise, change +5%. The removed exercise still has its series (2 points) | |
| 7.5 | [ ] | Workout trace of D1 | First column: sparkbars with a dashed divider at the replacement, bar tooltips with exercise names, +5%. Removed exercise last, with the chip | |
| 7.6 | [ ] | Same matrix, revision row | "r1 → r2" row before **week 3**: the 16 and 23 Nov workouts were recorded after the Apply (done that way by the setup), although the Apply event is in week 4 (see also 6.2) | |
| 7.7 | [ ] | Click the first column (exercise trace) | Load per set strip: lines break at the replacement; tooltips name the performed exercise; the header names the latest exercise; no dotted "next" line from the old exercise | |
| 7.8 | [ ] | Overview and Timeline journal | "Run plan modified" with the "RD-01:" note, linking to the tab | |

## 8. New Run screen and error cases (`05` §5, §8)

| # | ✓ | Step | Expected | Result / notes |
| --- | --- | --- | --- | --- |
| 8.1 | [ ] | New plan run, plan "RD-01 plan" | Info notice "The run gets its own copy of this plan. … adjust the run from Execution → Run plan."; no draft warning; **no** revision selector | |
| 8.2 | [ ] | Select the demo plan whose name starts "5x week" (library plan 6) | Revision selector shown. Press create → nothing is created; "A run cannot be started from this plan yet. Fix these first:" with the problems listed (day, workout, exercise) and "Open the plan in My Plans" (link works; do not save there) | |
| 8.3 | [ ] | Back, change the plan selection | The problem list clears | |
| 8.4 | [ ] | Create a run **"RD-01 D errors"** from "RD-01 plan" (start today or tomorrow, 4 weeks) | Run created; run bar names the copy as source; Run plan tab shows r1 | |
| 8.5 | [ ] | **Nothing to apply:** D's editor, change only the plan **name** (e.g. add " D"), "Apply to run…" | Saves, then "Nothing to apply."; Close. The new name is already shown on the run | |
| 8.6 | [ ] | **Not executable:** add a workout unit on D3 and leave it empty, "Apply to run…" | "These changes cannot be applied to the run yet." with "Day 3 …: the workout has no exercises." (English) | |
| 8.7 | [ ] | "Show in editor" | Dialog closes, PLAN tab, scrolls to day 3, the workout is highlighted with the message. Remove the workout again, save | |
| 8.8 | [ ] | Same from the tab: add the empty workout, save, go to the Run plan tab, "Review & apply…" → "Show in editor" | Opens the editor; nothing highlighted until "Apply to run…" again (known gap). Remove the workout, save | |
| 8.9 | [ ] | **Stale editor:** open D's editor in X and Y. In Y change a set and save. In X change another set, "Save draft" | Banner "A newer draft exists on the server." with "Reload latest draft"; X's edit is not saved; reload shows Y's version | |
| 8.10 | [ ] | **Draft conflict in the dialog:** X: "Apply to run…" (dialog open). Y: reload the editor, change a set, save. X: "Apply r…" | Dialog closes; X shows the same conflict banner | |
| 8.11 | [ ] | Same with the dialog opened from the **Run plan tab** in X | Dialog closes; the tab shows the server's message (English) and re-reads | |
| 8.12 | [ ] | **Already applied:** open the dialog in X (tab). In Y (tab, same run) open it and apply. In X "Apply r…" | X reports success ("Applied as revision r2."); history has **one** new entry | |
| 8.13 | [ ] | **Plan changed:** make and save a change. Open the dialog in X, type a note. In Y apply, then in the editor save one more change. In X "Apply r…" | "This run's plan changed in another window." → "Reload and review" → new impact with the next revision numbers; the note is kept. Apply | |
| 8.14 | [ ] | **Run ended while open:** save a change, open the dialog in X. In Y: "Manage runs" → D (🗑) → "Cancel the run instead". In X "Apply r…" | "This run has ended. Its plan can no longer change what the run executes."; Close → tab/editor switches to ended mode | |

## 9. Ended runs (`05` §6) — run C (and D)

| # | ✓ | Step | Expected | Result / notes |
| --- | --- | --- | --- | --- |
| 9.1 | [ ] | Run C → Run plan | Banner "This run has ended. … You can still save it as a new plan."; no unapplied banner (although it has unapplied changes), no Apply, no Discard; "Edit run plan" and "Save as new plan…" present; definition and history shown | |
| 9.2 | [ ] | Look at the tab dot of this ended run | A dot is expected (the run has unapplied changes). Please judge: useful or misleading here? | |
| 9.3 | [ ] | "Edit run plan" | Strip "This run has ended. Changes here are only useful for Save as new plan."; no "Apply to run…"; "Save draft" is the primary button | |
| 9.4 | [ ] | Change a set, save | Saves | |
| 9.5 | [ ] | "Save as new plan…" → create from the working copy | Succeeds; the new plan has the changes | |

## 10. Source plan deleted (`05` §2.2, §3) — last data step

| # | ✓ | Step | Expected | Result / notes |
| --- | --- | --- | --- | --- |
| 10.1 | [ ] | My Plans → delete "RD-01 plan" | Deleted although runs were started from it | |
| 10.2 | [ ] | Run A: run bar, Run plan tab, history | "Run plan: … · source plan deleted"; "… The plan it was copied from has been deleted."; r1 "Copied from a plan that has since been deleted, …" | |
| 10.3 | [ ] | Run A editor | Strip ends "The plan it was copied from has been deleted." | |

## 11. Editor toolbar at 700–1000 px (handoff T4.3, T5.2)

Run A's editor (all its buttons: Export JSON, Save as new plan…, Save draft, Apply to run…). Make
one edit so the status text is long. DevTools device toolbar, or resize the window.

| # | ✓ | Width | Expected | Result / notes |
| --- | --- | --- | --- | --- |
| 11.1 | [ ] | 1000 px | All buttons visible and readable; no overlap, no horizontal page scroll; title not crushed | |
| 11.2 | [ ] | 900 px | Same; buttons wrap cleanly | |
| 11.3 | [ ] | 800 px | Same; sticky toolbar does not cover content or the tabs | |
| 11.4 | [ ] | 700 px | Same; notices ("Save your changes first.", success message) fit | |
| 11.5 | [ ] | 700 px, language `de` | Longer labels still fit | |
| 11.6 | [ ] | 700 px: Run plan tab, history, drawer, promote dialog, tab bar with five tabs | Usable; nothing cut off | |
| 11.7 | [ ] | Library editor at 900 px | As before the feature | |

## 12. Polish (`pl`) skim (T4.6; no native speaker has read it)

Terms used: Run plan = "Plan realizacji", revision = "wersja", working copy = "kopia robocza".

| # | ✓ | Screen | Check | Result / notes |
| --- | --- | --- | --- | --- |
| 12.1 | [ ] | Run bar, tab bar, Run plan tab (run A or B) | Natural wording; summary "label: number"; no raw keys or English leftovers | |
| 12.2 | [ ] | History impact | Plural forms right (1 sesja, 2–4 sesje, 5+ sesji; same for prescriptions) | |
| 12.3 | [ ] | Run-plan editor: toolbar, strip, locked-days note, identity caption | Wording and fit | |
| 12.4 | [ ] | Apply dialog (save a change in run A first; cancel afterwards) | Impact lines, plurals, discard reasons, warnings, buttons. Server texts stay English (expected) | |
| 12.5 | [ ] | Promote dialog, Discard confirm, ended run C | Wording | |
| 12.6 | [ ] | New Run notice, "Removed from plan" chip, journal "Run plan modified", prescription note | Wording | |
| 12.7 | [ ] | Optional: `uk` (or another) on the tab, dialog and tab bar | Long strings fit | |

## Known behaviour (not failures)

From the handoff notes; report them only if one of them should block the gate.

- Server error texts and `run_plan_not_executable` issue messages are English in every language.
- "Show in editor" on the Run plan tab opens the editor without highlighting (T4.4).
- Dialogs have no focus trap (like the existing run manager).
- The editor's promote dialog preselects "Current run definition" although the editor shows the
  working copy (T5.2). "Start a run from it" preselects the new plan only because it is the newest.
- The Analysis tab's own save button keeps its library label in run context (T4.3).
- A retired exercise opened in Analysis is not in the queue, so its position reads "0 / N" (T4.5).
- Loads sidebar rows have no "Removed from plan" chip (T4.5).

## Other findings

| # | Where | What happened | Blocks #12? |
| --- | --- | --- | --- |
| F1 | | | |
| F2 | | | |
| F3 | | | |

## Frontend suites (`07` §6b)

Run 2026-11-29 on `76eff98` by the preparing agent:

| Check | Result |
| --- | --- |
| `npm run lint`, `npm run typecheck` (flag `false`, as committed) | exit 0 |
| `npm test` (flag `false`) | 36 files, 414 passed, none skipped |
| `npx vitest run` (flag `true`, this walkthrough's build) | 409 passed, 5 failed: the five flag-off assertions of `tests/run-plan-flag.test.ts`, expected (handoff/T4.5.md) |
