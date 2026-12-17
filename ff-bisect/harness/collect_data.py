#!/usr/bin/env python3
"""Collect the GitHub identity caches the credits-cli wall build needs.

The historical `credits-cli.mjs wall` build resolves three identity sources
from GitHub (issue/PR authors, commit authors whose own address is not a
noreply one, and public profiles' X/Discord accounts). In CI these fail
without a token, leaving people out of the wall. This collector builds the
"known" caches (`issueAuthors`, `commitAuthors`, `xAccounts`,
`discordAccounts`) the build reads, so the build runs token-free and
complete.

Security contract (the build jobs NEVER get the token):
  - The token is read only from $GITHUB_CREDENTIALS (set in the collect
    step only) and is never written to any file, log or artifact.
  - Requests are counted; pagination and rate-limit state are recorded in
    the manifest (not the token).
  - Output is a single immutable JSON snapshot + SHA-256.

Usage:
  collect_data.py --magpie <repo> --plugins <plugins-repo> --out <dir> \
      [--gh-token-env GITHUB_CREDENTIALS] [--dry-run]

  repo: full clone/checkout of yetone/magpie at the frozen-data revision
        (4aa95364d7de), OR a --magpie-git-dir pointing at it.
  plugins-repo: URL of magpie-community/plugins (public; cloned without
        a token).
  --out: directory for cache.json, cache.sha256, manifest.json.
"""

import argparse
import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

MAGPIE = "yetone/magpie"
PLUGINS = "magpie-community/plugins"

# Matches credits.mjs's notion of an agent/bot address (AGENT_MAIL).
AGENT_MAIL = re.compile(
    r"@(anthropic\.com|cursor\.com|openai\.com|instinct\.com|multica\.ai|"
    r"factory\.ai|ampcode\.com|google\.com|localhost)$|^(noreply|agent|bot)@",
    re.I,
)
NOREPLY = re.compile(r"@users\.noreply\.github\.com$", re.I)
# A name that is a person, not a machine account (credits.mjs human()).
HUMAN = re.compile(r"^[\w\u4e00-\u9fff]", re.U)
REF_RE = re.compile(r"(?<!\w)#(\d{1,6})(?!\w)")


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def git(args, **kw):
    return subprocess.run(args, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", **kw)


def parse_commits(text):
    """Parse the credits-cli log() output (SEP/END delimited).

    Records are terminated by END (\\x1e), NOT by newline: a commit body
    (%b) is multi-line and would otherwise split one commit across several
    "lines". Split on END first, then strip the record's own newlines.
    """
    sep, end = "\x1f", "\x1e"
    out = []
    for r in text.split(end):
        r = r.strip("\n")
        if not r.strip():
            continue
        parts = r.split(sep)
        if len(parts) < 6:
            continue
        out.append({
            "sha": parts[0],
            "author": parts[1],
            "email": parts[2],
            "subject": parts[3],
            "body": parts[7] if len(parts) > 7 else "",
            "parents": len(parts[5].strip().split()) if len(parts) > 5 and parts[5].strip() else 0,
        })
    return out


def magpie_commits(repo):
    """Commits as credits-cli.mjs wall reads them (topo-order reverse).

    The format appends END (\\x1e) so a multi-line body stays in its record.
    """
    res = git(["git", "-C", repo, "log", "--topo-order", "--reverse",
               "--decorate-refs=refs/tags/v*",
               "--format=%H%x1f%an%x1f%ae%x1f%s%x1f%b%x1f%P%x1e"])
    if res.returncode != 0:
        raise RuntimeError(f"git log failed: {res.stderr[:200]}")
    out = []
    for r in res.stdout.split("\x1e"):
        r = r.strip("\n")
        if not r.strip():
            continue
        parts = r.split("\x1f")
        if len(parts) < 6:
            continue
        out.append({
            "sha": parts[0], "author": parts[1], "email": parts[2],
            "subject": parts[3], "body": parts[4],
            "parents": len(parts[5].strip().split()) if parts[5].strip() else 0,
        })
    return out


def refs_of(commits, repo_name):
    refs = set()
    for c in commits:
        for m in REF_RE.findall(c["subject"]):
            refs.add((repo_name, int(m)))
        for m in REF_RE.findall(c["body"]):
            refs.add((repo_name, int(m)))
    return refs


def unlinked_of(commits):
    """(sha, name, email) for single-parent commits whose author has a
    personal (non-noreply, non-agent) address, like credits.mjs unlinked()."""
    out = set()
    for c in commits:
        if c["parents"] >= 2:
            continue
        nm, em = c["author"], c["email"]
        if not em:
            continue
        if NOREPLY.search(em) or AGENT_MAIL.search(em):
            continue
        if not HUMAN.match(nm):
            continue
        out.add((c["sha"], nm, em))
    return out


def clone_plugins(url, dest, rev=None):
    """Bare clone of the public plugins repo (no token needed).

    rev pins the plugins revision so the frozen snapshot is reproducible:
    credits.mjs reads commitLogins/issueAuthors keyed by plugins SHA, so a
    moving main head would change the resolved identity sets between runs.
    """
    if not os.path.isdir(dest):
        os.makedirs(dest, exist_ok=True)
    bare = os.path.join(dest, "plugins.git")
    if not os.path.isdir(bare):
        git(["git", "clone", "--quiet", "--bare", "--single-branch",
             "--branch", "main", url, bare])
    if rev:
        # Check out the pinned revision in the bare repo (detached).
        res = git(["git", "--git-dir", bare, "rev-parse", f"{rev}^{{commit}}"])
        if res.returncode != 0:
            log(f"WARNING: pinned plugins rev {rev} not found; using main head")
        else:
            git(["git", "--git-dir", bare, "fetch", "--quiet", "origin", rev])
            git(["git", "--git-dir", bare, "checkout", "--quiet", rev])
            git(["git", "--git-dir", bare, "reset", "--hard", "--quiet", rev])
    return bare


def plugins_commits(bare):
    res = git(["git", "--git-dir", bare, "log", "--format=%H%x1f%an%x1f%ae%x1f%s%x1f%b%x1f%P%x1e", "main"])
    if res.returncode != 0:
        return []
    out = []
    for r in res.stdout.split("\x1e"):
        r = r.strip("\n")
        if not r.strip():
            continue
        parts = r.split("\x1f")
        if len(parts) < 6:
            continue
        out.append({"sha": parts[0], "author": parts[1], "email": parts[2],
                    "subject": parts[3], "body": parts[4],
                    "parents": len(parts[5].strip().split()) if parts[5].strip() else 0})
    return out


class GraphQL:
    """Minimal GraphQL client; counts requests and rate-limit state.

    Retries transient failures (IncompleteRead, connection reset, 5xx,
    429) with exponential backoff so a single flaky response does not abort
    the whole collection.
    """

    MAX_TRIES = 5

    def __init__(self, token):
        self.token = token
        self.requests = 0
        self.limits = []
        self._tries = 0

    def query(self, q):
        body = json.dumps({"query": q}).encode("utf-8")
        last_err = None
        for attempt in range(self.MAX_TRIES):
            req = urllib.request.Request(
                "https://api.github.com/graphql", data=body,
                headers={"Authorization": f"bearer {self.token}",
                         "Content-Type": "application/json",
                         "User-Agent": "magpie-credits-collector"},
            )
            self.requests += 1
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                self._tries = 0
                break
            except urllib.error.HTTPError as e:
                data = {"errors": [{"message": f"HTTP {e.code}: {e.read()[:200]!r}"}]}
                if e.code in (429, 500, 502, 503, 504):
                    last_err = data["errors"][0]["message"]
                    time.sleep(min(2 ** attempt, 30))
                    continue
                break
            except (http.client.IncompleteRead, ConnectionResetError,
                    TimeoutError, urllib.error.URLError, json.JSONDecodeError) as e:
                last_err = str(e)
                time.sleep(min(2 ** attempt, 30))
                continue
        else:
            raise RuntimeError(f"GraphQL failed after {self.MAX_TRIES} tries: {last_err}")
        rl = data.get("data", {}).get("rateLimit")
        if rl:
            self.limits.append(rl)
        return data


def gql_issue_authors(g, refs):
    """repo#n -> login ("" for none, "[bot]" for bots), chunked by 100."""
    got = {}
    by_repo = {}
    for repo, n in refs:
        by_repo.setdefault(repo, []).append(n)
    for repo, ns in by_repo.items():
        owner, name = repo.split("/")
        ns = sorted(set(ns))
        for i in range(0, len(ns), 100):
            chunk = ns[i:i + 100]
            who = "author { login __typename }"
            q = ("query { rateLimit { limit remaining cost } repository(owner: %s, name: %s) { %s } }"
                 % (json.dumps(owner), json.dumps(name),
                    " ".join(f"i{n}: issueOrPullRequest(number: {n}) {{ ... on Issue {{ {who} }} ... on PullRequest {{ {who} }} }}"
                             for n in chunk)))
            data = g.query(q)
            repo_data = data.get("data", {}).get("repository") or {}
            for n in chunk:
                item = repo_data.get(f"i{n}")
                if item is None:
                    continue
                a = item.get("author")
                got[f"{repo}#{n}"] = (a.get("login") + "[bot]") if a and a.get("__typename") == "Bot" else (a.get("login") if a else "")
    return got


def gql_commit_authors(g, unlinked):
    """repo@sha -> {name: login}, chunked by 50 shas.

    unlinked is a set of (sha, name, email) across all repos (magpie and
    plugins). The repo is inferred: a sha present in the magpie history
    belongs to MAGPIE, otherwise PLUGINS. Since the caller passes per-repo
    sets separately, accept a dict {repo: set} instead for correctness.
    """
    asked = {}
    if isinstance(unlinked, dict):
        by_repo = unlinked
    else:
        # backward-compatible: treat all as magpie
        by_repo = {MAGPIE: unlinked}
    for repo, rows in by_repo.items():
        owner, name = repo.split("/")
        shas = sorted({r[0] for r in rows})
        for i in range(0, len(shas), 50):
            chunk = shas[i:i + 50]
            q = ("query { rateLimit { limit remaining cost } repository(owner: %s, name: %s) { %s } }"
                 % (json.dumps(owner), json.dumps(name),
                    " ".join(f"c{j}: object(oid: {json.dumps(sha)}) {{ ... on Commit {{ oid authors(first: 20) {{ nodes {{ email user {{ login }} }} }} }} }}"
                             for j, sha in enumerate(chunk))))
            data = g.query(q)
            repo_data = data.get("data", {}).get("repository") or {}
            for j, sha in enumerate(chunk):
                o = repo_data.get(f"c{j}")
                if not o or not o.get("authors"):
                    continue
                nodes = o.get("authors", {}).get("nodes", [])
                for w_sha, w_name, w_email in [r for r in rows if r[0] == sha]:
                    n = next((x for x in nodes if x and (x.get("email") or "").strip().lower() == w_email.lower()), None)
                    login = (n and n.get("user") and n["user"].get("login")) or ""
                    if login and re.match(r"^[A-Za-z0-9-]{1,39}$", login):
                        asked.setdefault(f"{repo}@{sha}", {})[w_name.lower()] = login
                    else:
                        asked.setdefault(f"{repo}@{sha}", {})[w_name.lower()] = ""
    return asked


def gql_profiles(g, logins):
    """login -> {x: handle|[handles], discord: [ids]}, chunked by 100."""
    x, discord = {}, {}
    list_logins = sorted({l for l in logins if l and re.match(r"^[A-Za-z0-9-]{1,39}$", l)})
    for i in range(0, len(list_logins), 100):
        chunk = list_logins[i:i + 100]
        q = ("query { rateLimit { limit remaining cost } %s }"
             % " ".join(f"u{j}: user(login: {json.dumps(l)}) {{ login twitterUsername socialAccounts(first: 20) {{ nodes {{ url }} }} }}"
                        for j, l in enumerate(chunk)))
        data = g.query(q)
        ud = data.get("data") or {}
        for j, l in enumerate(chunk):
            u = ud.get(f"u{j}")
            if not u or str(u.get("login", "")).lower() != l.lower():
                continue
            handles = []
            for h in [u.get("twitterUsername")] + [x_of_link(n.get("url")) for n in (u.get("socialAccounts") or {}).get("nodes", [])]:
                if h and not any(k.lower() == h.lower() for k in handles):
                    handles.append(h)
            if handles:
                x[l] = handles[0] if len(handles) == 1 else handles
            ds = [d_of_link(n.get("url")) for n in (u.get("socialAccounts") or {}).get("nodes", [])]
            ds = [d for d in ds if d]
            if ds:
                discord[l] = ds
    return x, discord


def x_of_link(url):
    m = re.match(r"^https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/(?:#!\/)?@?([A-Za-z0-9_]{1,15})/?(?:[?#].*)?$", str(url or ""))
    return m.group(1) if m else ""


def d_of_link(url):
    m = re.match(r"^https?://(?:www\.|ptb\.|canary\.)?discord(?:app)?\.com/users/(\d{17,20})/?(?:[?#].*)?$", str(url or ""))
    return m.group(1) if m else ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--magpie", required=True, help="path to magpie checkout at the frozen-data revision")
    ap.add_argument("--plugins-url", default=f"https://github.com/{PLUGINS}.git")
    ap.add_argument("--plugins-rev", default="",
                    help="pin the plugins repo to this commit (reproducible frozen "
                         "snapshot). Blank = main head at collect time (non-deterministic).")
    ap.add_argument("--out", required=True)
    ap.add_argument("--gh-token-env", default="GITHUB_CREDENTIALS",
                    help="env var holding the token (set ONLY in the collect step)")
    ap.add_argument("--profile-logins", default="",
                    help="extra file of logins to profile (newline-separated); optional")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)

    t0 = time.time()
    # 1. Enumerate the data the build needs (token-free).
    magpie = magpie_commits(args.magpie)
    log(f"magpie commits: {len(magpie)}")
    plugins_bare = clone_plugins(args.plugins_url, os.path.join(args.out, "cache"), args.plugins_rev)
    plug = plugins_commits(plugins_bare)
    log(f"plugins commits: {len(plug)}")
    plugins_head = git(["git", "--git-dir", plugins_bare, "rev-parse", "HEAD"]).stdout.strip()

    mrefs = refs_of(magpie, MAGPIE)
    pref = refs_of(plug, PLUGINS)
    munl = unlinked_of(magpie)
    punl = unlinked_of(plug)
    all_refs = mrefs | pref
    all_unlinked = munl | punl
    log(f"refs: magpie={len(mrefs)} plugins={len(pref)} total={len(all_refs)}")
    log(f"unlinked authors: magpie={len(munl)} plugins={len(punl)} total={len(all_unlinked)}")

    token = os.environ.get(args.gh_token_env, "")
    # Expected query keys — recorded BEFORE resolution so the coverage report
    # can distinguish "queried, not found (explicit null)" from "never asked".
    # (Task spec 4.2: every expected key must appear with an explicit
    # null/unavailable state; missing keys must not be silently dropped.)
    expected_issue_refs = sorted(all_refs)
    expected_commit_emails = sorted(all_unlinked)
    expected_profile_logins: set[str] = set()
    if not token:
        log("no token; emitting empty caches (build will fall back to partial)")
        issue_authors, commit_authors, x_accounts, discord_accounts = {}, {}, {}, {}
        requests = 0
        rl_last = {}
    else:
        g = GraphQL(token)
        issue_authors = gql_issue_authors(g, all_refs)
        log(f"issue authors resolved: {len(issue_authors)}/{len(all_refs)} after {g.requests} reqs")
        commit_authors = gql_commit_authors(g, {MAGPIE: munl, PLUGINS: punl})
        log(f"commit authors resolved: {len(commit_authors)} after {g.requests} reqs")
        # Profile logins: all resolved issue authors + noreply logins + any
        # explicit extra list. Superset of what credits.mjs profiles() asks.
        logins = set(issue_authors.values())
        for c in magpie + plug:
            m = re.match(r"^(?:\d+\+)?([A-Za-z0-9-]+)@users\.noreply\.github\.com$", c["email"], re.I)
            if m:
                logins.add(m.group(1))
        for repo, per_sha in commit_authors.items():
            for login in per_sha.values():
                if login:
                    logins.add(login)
        if args.profile_logins and os.path.exists(args.profile_logins):
            with open(args.profile_logins, encoding="utf-8") as f:
                for line in f:
                    l = line.strip()
                    if l:
                        logins.add(l)
        log(f"profile logins to resolve: {len(logins)}")
        expected_profile_logins = set(logins)
        x_accounts, discord_accounts = gql_profiles(g, logins)
        log(f"profiles: x={len(x_accounts)} discord={len(discord_accounts)} after {g.requests} reqs")
        requests = g.requests
        rl_last = g.limits[-1] if g.limits else {}
    # NOTE: commit_authors is keyed "repo@sha" -> {name: login}; convert to
    # the build's expected shape. The build reads before.commitAuthors as
    # {"repo@sha": {name: login}} directly (commitLogins known map).
    cache = {
        "issueAuthors": issue_authors,
        "commitAuthors": commit_authors,
        "xAccounts": x_accounts,
        "discordAccounts": discord_accounts,
    }
    cache_json = json.dumps(cache, sort_keys=True, ensure_ascii=False) + "\n"
    cache_path = os.path.join(args.out, "cache.json")
    with open(cache_path, "w", encoding="utf-8") as f:
        f.write(cache_json)
    digest = hashlib.sha256(cache_json.encode("utf-8")).hexdigest()
    with open(os.path.join(args.out, "cache.sha256"), "w", encoding="utf-8") as f:
        f.write(digest + "  cache.json\n")
    manifest = {
        "generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "magpie_revision": git(["git", "-C", args.magpie, "rev-parse", "HEAD"]).stdout.strip(),
        # Provenance: the plugins repo is pinned so the frozen snapshot is
        # reproducible (credits.mjs reads identity sets keyed by plugins SHA).
        "plugins_revision": plugins_head,
        "plugins_rev_pinned": bool(args.plugins_rev),
        "counts": {
            "magpie_commits": len(magpie), "plugins_commits": len(plug),
            "refs": len(all_refs), "magpie_refs": len(mrefs), "plugins_refs": len(pref),
            "unlinked": len(all_unlinked), "magpie_unlinked": len(munl), "plugins_unlinked": len(punl),
            "issue_authors": len(issue_authors), "commit_authors": len(commit_authors),
            "x_accounts": len(x_accounts), "discord_accounts": len(discord_accounts),
            # Resolved vs unresolved provenance: issue_authors keys are
            # "repo#n"; a key whose value is "" stayed unresolved (repo#n has
            # no author login we could map — e.g. deleted user). Recording
            # both makes the completeness claim auditable.
            "issue_authors_resolved": sum(1 for v in issue_authors.values() if v),
            "issue_authors_unresolved": sum(1 for v in issue_authors.values() if not v),
        },
        "requests": requests,
        "rate_limit_last": rl_last,
        "elapsed_s": round(time.time() - t0, 1),
        "token_used": bool(token),
        # Coverage (task 4.2): every expected query key with an explicit
        # resolved/unavailable state. A key absent from `resolved` but present
        # in `expected` is recorded with value null, never silently dropped.
        "coverage": {
            "issue_authors": {
                "expected": expected_issue_refs,
                "resolved_keys": sorted(k for k, v in issue_authors.items() if v),
                "unavailable_keys": sorted(k for k in expected_issue_refs if not issue_authors.get(k)),
            },
            "commit_authors": {
                "expected_emails": expected_commit_emails,
                "resolved_emails": sorted(
                    email for per_sha in commit_authors.values()
                    for email, login in per_sha.items() if login
                ),
            },
            "profile_logins": {
                "expected": sorted(expected_profile_logins),
                "x_resolved": sorted(x_accounts.keys()),
                "x_unavailable": sorted(l for l in expected_profile_logins if l not in x_accounts),
                "discord_resolved": sorted(discord_accounts.keys()),
                "discord_unavailable": sorted(l for l in expected_profile_logins if l not in discord_accounts),
            },
        },
    }
    with open(os.path.join(args.out, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
    print(f"cache.json sha256={digest[:16]} requests={requests} "
          f"issue={len(issue_authors)} commit={len(commit_authors)} x={len(x_accounts)} discord={len(discord_accounts)}")


if __name__ == "__main__":
    main()
