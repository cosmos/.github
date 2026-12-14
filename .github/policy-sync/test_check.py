import check


def page(text, frozen=False):
    return {"text": text, "frozen": frozen}


CANON = "https://docs.cosmos.network/sdk/latest/release-family"


def test_normalize_strips_markdown_and_whitespace():
    assert check.normalize("The **supported\n set** is [here](http://x).") == \
        "the supported set is here."


def test_missing_required_fragment():
    facts = [{"id": "f", "pages": ["a"], "require": ["supported set"]}]
    out = check.run_checks({"a": page("nothing here")}, facts, CANON)
    assert [(m.page, m.fact) for m in out] == [("a", "f")]


def test_required_fragment_matches_across_wrapped_lines_and_emphasis():
    facts = [{"id": "f", "pages": ["a"], "require": ["supported set"]}]
    assert check.run_checks({"a": page("the **supported\nset**")}, facts, CANON) == []


def test_banned_term_across_line_break():
    facts = [{"id": "f", "pages": "all", "banned": [r"release\s+famil(?:y|ies)"]}]
    out = check.run_checks({"a": page("old release\nfamily text")}, facts, CANON)
    assert len(out) == 1 and "release family" in out[0].detail


def test_frozen_page_is_reported_but_not_planned():
    facts = [{"id": "f", "pages": "all", "banned": ["bad"]}]
    out = check.run_checks({"a": page("bad", frozen=True)}, facts, CANON)
    assert out[0].frozen
    assert check.plan(out, {}) == ([], {})


def test_link_must_be_canonical_but_other_hosts_are_ignored():
    facts = [{"id": "supported-versions-link", "pages": ["a"]}]
    ok = "[x](https://docs.cosmos.network/sdk/latest/release-family) " \
         "https://github.com/cosmos/docs/blob/main/sdk/latest/release-family.mdx"
    assert check.run_checks({"a": page(ok)}, facts, CANON) == []
    bad = "https://docs.cosmos.network/sdk/next/release-family."
    out = check.run_checks({"a": page(bad)}, facts, CANON)
    assert len(out) == 1 and "sdk/next/release-family`" in out[0].detail


def test_unresolvable_canonical_url_is_a_mismatch():
    facts = [{"id": "supported-versions-link", "pages": ["a"]}]
    out = check.run_checks({"a": page(CANON)}, facts, CANON, link_ok=False)
    assert len(out) == 1 and "does not resolve" in out[0].detail


def test_plan_dedups_by_marker_and_clears_resolved():
    m = check.Mismatch("a", "f", "d")
    existing = {m.marker: 7, check.marker("b", "g"): 9}
    to_create, to_clear = check.plan([m], existing)
    assert to_create == [] and to_clear == {check.marker("b", "g"): 9}
    assert check.plan([m], {})[0] == [m]


def test_one_issue_per_page_and_fact_even_with_several_missing_fragments():
    facts = [{"id": "f", "pages": ["a"], "require": ["one", "two"]}]
    out = check.run_checks({"a": page("zzz")}, facts, CANON)
    assert len(out) == 1 and "`one`" in out[0].detail and "`two`" in out[0].detail


def test_closed_issue_is_acknowledged_and_not_recreated():
    m = check.Mismatch("a", "f", "d")
    assert check.plan([m], {}, {m.marker}) == ([], {})


def test_unfetched_page_is_not_cleared():
    mk = check.marker("a", "f")
    assert check.plan([], {mk: 3}, fetched={"b"}) == ([], {})
    assert check.plan([], {mk: 3}, fetched={"a"}) == ([], {mk: 3})


def test_bolded_link_does_not_capture_emphasis():
    facts = [{"id": "supported-versions-link", "pages": ["a"]}]
    text = "**https://docs.cosmos.network/sdk/latest/release-family**"
    assert check.run_checks({"a": page(text)}, facts, CANON) == []


def test_unknown_link_probe_leaves_link_issue_open():
    mk = check.marker("a", "supported-versions-link")
    assert check.plan([], {mk: 4}, unsettled={"supported-versions-link"}) == ([], {})
    assert check.plan([], {mk: 4}) == ([], {mk: 4})


def test_probe_returns_none_on_non_404_http_error_and_false_on_404(monkeypatch):
    import urllib.error

    def raiser(code):
        def f(*a, **k):
            raise urllib.error.HTTPError("u", code, "x", {}, None)
        return f

    monkeypatch.setattr(check.urllib.request, "urlopen", raiser(503))
    assert check.url_resolves("https://x") is None
    monkeypatch.setattr(check.urllib.request, "urlopen", raiser(404))
    assert check.url_resolves("https://x") is False


def test_clear_posts_comment_before_swapping_label(monkeypatch):
    calls = []
    monkeypatch.setattr(check, "gh", lambda *a: calls.append(a[:2]) or "")
    assert check.apply([], {"m": 5}, {}) == 0
    kinds = [c for c in calls if c[0] == "issue"]
    assert kinds == [("issue", "comment"), ("issue", "edit")]


def test_failed_comment_keeps_label_so_next_run_retries(monkeypatch):
    import subprocess
    calls = []

    def fake(*a):
        calls.append(a[:2])
        if a[:2] == ("issue", "comment"):
            raise subprocess.CalledProcessError(1, "gh", stderr="boom")
        return ""

    monkeypatch.setattr(check, "gh", fake)
    assert check.apply([], {"m": 5}, {}) == 1
    assert ("issue", "edit") not in calls
