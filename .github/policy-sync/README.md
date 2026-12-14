# Policy sync check

Compares every public security-policy page to the canonical facts in `facts.toml`
and opens one issue in this repository per mismatch. It never edits a page and
never closes an issue.

- Runs every Monday and on demand (`policy-sync` workflow). A manual run is a
  dry run unless `apply` is checked.
- Pages marked `frozen` are reported in the log but open no issue.
- An issue carries a `policy-sync:<page>:<fact>` marker, so a repeat run does not
  duplicate it. When a mismatch clears, the check comments and swaps the
  label to `policy-sync-cleared`. If the swap fails, the next run comments again.
- A canonical-URL probe that fails for any reason other than 404 or 410 is
  treated as unknown: it opens no issue and clears no `supported-versions-link` issue.
- Closing an issue while the mismatch persists acknowledges it, and the check
  does not open it again. Remove the `policy-sync` label from the closed issue to
  re-arm it. A closed issue stays acknowledged even if the fix lands and the
  page later regresses.
- A page that fails to fetch is skipped for that run, and the run fails. Issues
  for the other pages are still opened and cleared.

Run locally (prints only):

    python3 -I .github/policy-sync/check.py

Add a page or fact by editing `facts.toml`. Fragments are matched after markdown
links and emphasis are stripped, whitespace is collapsed and case is ignored.
