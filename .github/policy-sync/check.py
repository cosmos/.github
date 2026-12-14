#!/usr/bin/env python3
"""Compare every public security-policy page to one list of canonical facts.

Reports mismatches. With --apply it opens one GitHub issue per (page, fact)
mismatch in the current repository. It never edits a page and never closes an
issue.
"""
import argparse
import http.client
import json
import re
import subprocess
import sys
import tomllib
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

FETCH_ERRORS = (OSError, ValueError, http.client.HTTPException)
LABEL = "policy-sync"
CLEARED_LABEL = "policy-sync-cleared"
LINK_RE = re.compile(r"https?://docs\.cosmos\.network/[^\s)>\]\"'*`]*release-family[^\s)>\]\"'*`]*")


@dataclass(frozen=True)
class Mismatch:
    page: str
    fact: str
    detail: str
    frozen: bool = False

    @property
    def marker(self):
        return marker(self.page, self.fact)


def marker(page, fact):
    return f"<!-- policy-sync:{page}:{fact} -->"


def normalize(text):
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[*_`]", "", text)
    return re.sub(r"\s+", " ", text).strip().lower()


def context(text, match, width=40):
    return text[max(0, match.start() - width):match.end() + width]


def check_link_text(raw, canonical):
    """Return the supported-versions links in raw that differ from canonical."""
    links = (m.group(0).rstrip(".,;:") for m in LINK_RE.finditer(raw))
    return sorted({link for link in links if link != canonical})


def run_checks(pages, facts, canonical, link_ok=True):
    """pages: id -> {"text": str, "frozen": bool}. Returns a list of Mismatch."""
    found = []
    for fact in facts:
        ids = list(pages) if fact["pages"] == "all" else fact["pages"]
        for pid in ids:
            page = pages.get(pid)
            if page is None:
                continue
            frozen = page["frozen"]
            norm = normalize(page["text"])
            for fragment in fact.get("require", []):
                if normalize(fragment) not in norm:
                    found.append(Mismatch(
                        pid, fact["id"], f"Missing text: `{fragment}`", frozen))
            for pattern in fact.get("banned", []):
                m = re.search(pattern, norm)
                if m:
                    found.append(Mismatch(
                        pid, fact["id"],
                        f"Banned text `{m.group(0)}` found near: `{context(norm, m)}`",
                        frozen))
            if fact["id"] == "supported-versions-link":
                for link in check_link_text(page["text"], canonical):
                    found.append(Mismatch(
                        pid, fact["id"],
                        f"Link `{link}` differs from canonical `{canonical}`", frozen))
                if not link_ok and LINK_RE.search(page["text"]):
                    found.append(Mismatch(
                        pid, fact["id"], f"Canonical URL `{canonical}` does not resolve",
                        frozen))
    return group(found)


def group(found):
    """Merge mismatches that share a marker, so one (page, fact) is one issue."""
    merged = {}
    for m in found:
        if m.marker in merged:
            old = merged[m.marker]
            merged[m.marker] = Mismatch(m.page, m.fact, f"{old.detail}\n\n{m.detail}", m.frozen)
        else:
            merged[m.marker] = m
    return list(merged.values())


def page_of(mk):
    return mk.removeprefix("<!-- policy-sync:").split(":", 1)[0]


def fact_of(mk):
    return mk.removeprefix("<!-- policy-sync:").split(":", 1)[1].removesuffix(" -->")


def plan(mismatches, open_issues, acknowledged=frozenset(), fetched=None,
         unsettled=frozenset()):
    """open_issues: marker -> issue number. acknowledged: markers of issues a
    maintainer closed while still labeled. fetched: page ids that were fetched,
    or None for all. unsettled: fact ids that could not be evaluated this run;
    their open issues are left alone. Returns (to_create, to_clear)."""
    live = [m for m in mismatches if not m.frozen]
    live_markers = {m.marker for m in live}
    to_create = [m for m in live
                 if m.marker not in open_issues and m.marker not in acknowledged]
    to_clear = {mk: n for mk, n in open_issues.items()
                if mk not in live_markers
                and fact_of(mk) not in unsettled
                and (fetched is None or page_of(mk) in fetched)}
    return to_create, to_clear


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "policy-sync-check"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8")


def url_resolves(url):
    """True on success, False on a definite 404 or 410, None when unknown (any
    other failure). Unknown never opens an issue and never clears one."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "policy-sync-check"})
        with urllib.request.urlopen(req, timeout=30):
            return True
    except urllib.error.HTTPError as e:
        if e.code in (404, 410):
            return False
        print(f"[warning] could not probe {url}: HTTP {e.code}", file=sys.stderr)
        return None
    except FETCH_ERRORS as e:
        print(f"[warning] could not probe {url}: {e}", file=sys.stderr)
        return None


def gh(*args):
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def policy_issues():
    """Returns (open: marker -> number, acknowledged: markers of closed issues
    that still carry the policy-sync label)."""
    out = gh("issue", "list", "--label", LABEL, "--state", "all",
             "--json", "number,body,state", "--limit", "1000")
    opened, acknowledged = {}, set()
    for issue in json.loads(out):
        m = re.search(r"<!-- policy-sync:[^>]+ -->", issue["body"] or "")
        if not m:
            continue
        if issue["state"] == "OPEN":
            opened[m.group(0)] = issue["number"]
        else:
            acknowledged.add(m.group(0))
    return opened, acknowledged


def issue_body(m, urls):
    return (
        f"{m.detail}\n\n"
        f"Page: {urls[m.page]}\n"
        f"Fact: `{m.fact}` in `.github/policy-sync/facts.toml`\n\n"
        "The weekly policy sync check opened this issue. It never edits a page. "
        "Fix the page or update the fact, and the check comments here once the "
        "mismatch clears.\n\n"
        f"{m.marker}\n"
    )


def apply(to_create, to_clear, urls):
    gh("label", "create", LABEL, "--force", "--color", "d4c5f9",
       "--description", "Public policy pages disagree with the canonical facts")
    gh("label", "create", CLEARED_LABEL, "--force", "--color", "c2e0c6",
       "--description", "Policy sync mismatch no longer present")
    failures = 0
    for m in to_create:
        title = f"Policy sync: {m.fact} mismatch on {m.page}"
        try:
            gh("issue", "create", "--title", title, "--label", LABEL,
               "--body", issue_body(m, urls))
        except subprocess.CalledProcessError as e:
            failures += 1
            print(f"[gh error] create {m.marker}: {e.stderr.strip()}", file=sys.stderr)
    for number in to_clear.values():
        # Comment first: if the label swap then fails, the issue keeps its label and
        # the next run retries (at worst a repeated comment). The reverse order could
        # drop the label and lose the comment for good.
        try:
            gh("issue", "comment", str(number), "--body",
               "The mismatch is no longer present. Close this issue if the fix is final.")
            gh("issue", "edit", str(number), "--remove-label", LABEL,
               "--add-label", CLEARED_LABEL)
        except subprocess.CalledProcessError as e:
            failures += 1
            print(f"[gh error] clear #{number}: {e.stderr.strip()}", file=sys.stderr)
    return failures


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--facts", default=str(Path(__file__).with_name("facts.toml")))
    ap.add_argument("--apply", action="store_true",
                    help="open and comment on issues (default: print only)")
    args = ap.parse_args(argv)

    cfg = tomllib.loads(Path(args.facts).read_text())
    urls = {p["id"]: p["url"] for p in cfg["page"]}
    pages, errors = {}, []
    for p in cfg["page"]:
        try:
            pages[p["id"]] = {"text": fetch(p["url"]), "frozen": p.get("frozen", False)}
        except FETCH_ERRORS as e:
            errors.append(f"{p['id']}: {e}")
    link_ok = url_resolves(cfg["canonical_url"])
    mismatches = run_checks(pages, cfg["fact"], cfg["canonical_url"], link_ok is not False)
    unsettled = {"supported-versions-link"} if link_ok is None else set()

    for m in mismatches:
        tag = "info (frozen)" if m.frozen else "mismatch"
        print(f"[{tag}] {m.page} / {m.fact}: {m.detail}")
    for e in errors:
        print(f"[fetch error] {e}", file=sys.stderr)
    print(f"{len(pages)} pages checked, {sum(not m.frozen for m in mismatches)} "
          f"mismatches, {sum(m.frozen for m in mismatches)} frozen, "
          f"{len(errors)} fetch errors")

    failures = 0
    if args.apply:
        opened, acknowledged = policy_issues()
        # A page that was not fetched is neither reported nor cleared this run.
        to_create, to_clear = plan(mismatches, opened, acknowledged, set(pages), unsettled)
        failures = apply(to_create, to_clear, urls)
        print(f"opened {len(to_create)}, cleared {len(to_clear)}, gh failures {failures}")
    return 1 if errors or failures else 0


if __name__ == "__main__":
    sys.exit(main())
