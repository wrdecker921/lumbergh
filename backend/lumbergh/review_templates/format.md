Answer in exactly this markdown format and nothing else:

## Verdict
One of: **ship**, **fix first**, **rethink**, then one sentence why.

## Matches the goal?
One of: **yes**, **partly**, **no**, then one line.

## Findings
Number the findings R1, R2, R3, ... (most important first), each as its own list item
starting with its id, like `R1. **should** - file.py:42 - ...`. Each finding gives:
**severity** (blocker / should / verify / nit), `file:line`, what is wrong with the
failing input or scenario, the suggested fix, and a last line **How to verify:** the
concrete check (a test to write or run, a query, a command) that would settle it.
For a blocker or should, also say in a few words how likely it is to happen and what it costs
when it does (e.g. "rare, crashes one hook call"). Use **verify**, not should or blocker, for a risk that depends on real data or a live
system you cannot see; never rate something higher on a guess about live data.
Write "None." if there are none; do not invent findings to fill this section.
Note edge cases you checked and found fine after the findings, briefly.

## PR shape
Commits that do and then undo each other, unrelated concerns mixed into one change, or
anything else that would make this hard to review as a pull request. "Fine." if fine.

## Needs Billy
Only findings that change scope, touch data, or would be hard to undo, by id (R1, ...).
"None." if none. Everything else the author can decide alone.

## Not checked
Only what you did not look at or could not verify (for example: did not run the tests, the
diff was cut, needs live data). Never a problem you actually saw: anything you observed
going wrong - a missing dependency, an import of a package the project does not declare,
a test that cannot fail - is a finding above, with a severity, even if it is small.
