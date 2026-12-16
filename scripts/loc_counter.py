#!/usr/bin/env python3
"""
Deterministic LOC counter for jlaportebot.

Strategy (API-only, no cloning, fully deterministic):
1. OWNED repos (public + private): use stats/contributors API for per-author LOC
2. EXTERNAL repos (no fork/own): use pulls API for PR diff stats
3. LIFETIME cache: per-repo values cached in loc_lifetime_cache.json
   — if a repo returns 0 this run (API failure/rate limit), keep stale cached value
4. Monotonic: LOC should only increase or stay the same, never drop

Root causes fixed:
- Clone timeouts (120s) silently returning (0,0,0) → entire repos vanish each run
- Public-only API endpoint missing private repos (lobster-os, cruisewatch-pro)
- No caching → non-deterministic results based on network conditions
"""
import json
import os
import shlex
import subprocess
import sys
import time
import tempfile
from datetime import datetime, timezone
from pathlib import Path

USERNAME = os.environ.get("GITHUB_USERNAME", "jlaportebot")
OUTPUT_DIR = os.environ.get("OUTPUT_DIR", ".")
CACHE_FILE = Path(__file__).parent / "loc_lifetime_cache.json"

sys.path.insert(0, str(Path(__file__).parent))
from theme import W, defs, canvas, close_svg, stat_card, EMERALD, ROSE, TOTAL

EMAILS = [
    f"{USERNAME}@gmail.com",
    f"{USERNAME}@users.noreply.github.com",
]


def run(cmd, timeout=60):
    """Run a shell command, return (stdout, returncode)."""
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        return r.stdout.strip(), r.returncode
    except subprocess.TimeoutExpired:
        return "", 1
    except Exception:
        return "", 1


def load_cache():
    """Load the per-repo lifetime cache."""
    if CACHE_FILE.exists():
        try:
            with open(CACHE_FILE) as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError):
            pass
    return {"repos": {}, "last_updated": None, "lifetime_total": {"added": 0, "deleted": 0, "commits": 0}}


def save_cache(cache):
    """Save the per-repo lifetime cache."""
    cache["last_updated"] = datetime.now(timezone.utc).isoformat()
    with open(CACHE_FILE, "w") as f:
        json.dump(cache, f, indent=2)


def get_owned_repos():
    """Fetch ALL owned repos (public + private) via authenticated API."""
    cmd = (
        "gh api 'user/repos?per_page=100&affiliation=owner' --paginate "
        "--jq '.[].full_name' 2>/dev/null"
    )
    out, rc = run(cmd, timeout=120)
    if not out or rc != 0:
        return []
    return sorted(set(line.strip() for line in out.split("\n") if line.strip()))


def get_owned_repo_stats(repo):
    """Get per-author LOC via stats/contributors API. Handles 202 async."""
    cmd = f"gh api repos/{repo}/stats/contributors 2>/dev/null"
    for attempt in range(2):
        out, rc = run(cmd, timeout=60)
        if not out or rc != 0:
            time.sleep(1)
            continue
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            time.sleep(1)
            continue
        if not isinstance(data, list):
            time.sleep(1)
            continue
        for contributor in data:
            author = contributor.get("author") or {}
            if author.get("login", "").lower() == USERNAME.lower():
                weeks = contributor.get("weeks", [])
                added = sum(w.get("a", 0) for w in weeks)
                deleted = sum(w.get("d", 0) for w in weeks)
                commits = sum(w.get("c", 0) for w in weeks)
                return added, deleted, commits
        return 0, 0, 0
    return None, None, None


SEARCH_PAGE_SIZE = 100
SEARCH_MAX_PAGES = 10
PR_LIST_JQ = '.items[] | "\\(.repository_url) \\(.number)"'


def search_closed_pr_page_cmd(page):
    """Shell command for one page of closed PRs authored by USERNAME."""
    query = shlex.quote(f"type:pr author:{USERNAME} is:closed")
    return (
        f"gh api -X GET search/issues -f q={query} "
        f"-f per_page={SEARCH_PAGE_SIZE} -f page={page} "
        f"--jq {shlex.quote(PR_LIST_JQ)} 2>/dev/null"
    )


def parse_pr_line(line):
    """Turn '<repository_url> <number>' into (owner/repo, number) for external repos."""
    url, _, number = line.strip().rpartition(" ")
    parts = url.rstrip("/").split("/")
    if len(parts) < 2 or not number.isdigit():
        return None
    repo = f"{parts[-2]}/{parts[-1]}"
    if repo.lower().startswith(f"{USERNAME.lower()}/"):
        return None
    return repo, int(number)


def list_external_prs():
    """All (repo, number) pairs for closed PRs by USERNAME outside their own repos."""
    pr_list = []
    for page in range(1, SEARCH_MAX_PAGES + 1):
        out, rc = run(search_closed_pr_page_cmd(page), timeout=120)
        if rc != 0 or not out:
            break
        lines = out.split("\n")
        pr_list.extend(pr for pr in map(parse_pr_line, lines) if pr)
        if len(lines) < SEARCH_PAGE_SIZE:
            break
    return pr_list


def get_pr_diff_stats(repo, number):
    """(additions, deletions) for one pull request, or (0, 0) if the API call fails."""
    out, _ = run(
        f"gh api repos/{repo}/pulls/{number} --jq '.additions,.deletions' 2>/dev/null",
        timeout=15,
    )
    lines = out.strip().split("\n")
    if len(lines) < 2:
        return 0, 0
    try:
        return int(lines[0]), int(lines[1])
    except ValueError:
        return 0, 0


def get_external_repos_stats():
    """Diff stats for every external repo the user has closed PRs in.

    Returns {repo_name: {"added", "deleted", "count"}}.
    """
    repo_prs = {}
    for repo, number in list_external_prs():
        repo_prs.setdefault(repo, []).append(number)
    print(f"  Found {sum(len(v) for v in repo_prs.values())} external PRs in {len(repo_prs)} repos", flush=True)

    stats = {}
    for repo, pr_nums in repo_prs.items():
        added = deleted = 0
        for number in pr_nums:
            pr_added, pr_deleted = get_pr_diff_stats(repo, number)
            added += pr_added
            deleted += pr_deleted
        stats[repo] = {"added": added, "deleted": deleted, "count": len(pr_nums)}
    return stats


def format_number(n):
    if n >= 1_000_000:
        return f"{n/1_000_000:.1f}M"
    elif n >= 1_000:
        return f"{n/1_000:.1f}K"
    else:
        return str(n)


def generate_svg(total_added, total_deleted, repo_count, commit_count):
    """Render LOC stats using the same abyssal art style as the token/activity charts."""
    net = total_added - total_deleted

    parts = []
    parts.append(canvas(W, 340, "l", "Lifetime Lines of Code",
                        "Added · removed · net • all commits by @jlaportebot",
                        f"Updated {datetime.now(timezone.utc).strftime('%b %d, %Y')}"))
    parts.append(defs("l"))

    cw = (W - 64 - 40) / 3  # card width for 3 across

    def human(n):
        if n >= 1_000_000:
            return f"{n/1_000_000:.1f}M"
        elif n >= 1_000:
            return f"{n/1_000:.1f}K"
        return str(int(n))

    # Card 1: Lines Added
    parts.append(stat_card(32, 120, cw, 160, "Lines Added",
                           human(total_added), EMERALD,
                           value_size=30,
                           sublabel=f"across {repo_count:,} repositories"))

    # Card 2: Lines Removed
    cx = 32 + cw + 20
    parts.append(stat_card(cx, 120, cw, 160, "Lines Removed",
                           human(total_deleted), ROSE,
                           value_size=30,
                           sublabel=f"{commit_str(commit_count)} commits tracked"))

    # Card 3: Net Lines
    tx = cx + cw + 20
    parts.append(stat_card(tx, 120, cw, 160, "Net Lines (Added − Removed)",
                           human(net), TOTAL,
                           value_size=30,
                           sublabel=f"cumulative lifetime total"))

    parts.append(close_svg([]))
    return "\n".join(parts)


def commit_str(n):
    if n >= 1_000_000:
        return f"{n/1_000_000:.1f}M"
    elif n >= 1_000:
        return f"{n/1_000:.1f}K"
    return str(int(n))


def merge_repo_stats(cache, repo, added, deleted, commits, repo_type):
    """Record fresh numbers for a repo, never letting its lifetime totals shrink."""
    prev = cache["repos"].get(repo, {})
    entry = {
        "added": max(added, prev.get("added", 0)),
        "deleted": max(deleted, prev.get("deleted", 0)),
        "commits": max(commits, prev.get("commits", 0)),
        "type": repo_type,
        "last_updated": datetime.now(timezone.utc).isoformat(),
    }
    cache["repos"][repo] = entry
    return entry


def refresh_owned(cache, owned_repos):
    """Refresh owned repos from the API. Returns how many lookups failed."""
    failed = 0
    for i, repo in enumerate(owned_repos):
        print(f"  [own {i+1}/{len(owned_repos)}] {repo}... ", end="", flush=True)
        added, deleted, commits = get_owned_repo_stats(repo)
        if added is None:
            failed += 1
            print("API FAILED, keeping cached totals", flush=True)
            continue
        entry = merge_repo_stats(cache, repo, added, deleted, commits, "owned")
        print(f"+{entry['added']}/-{entry['deleted']} ({entry['commits']} commits)", flush=True)
    return failed


def refresh_external(cache):
    """Refresh external-repo PR stats from the API. Returns how many repos were seen."""
    ext_stats = get_external_repos_stats()
    for repo in sorted(ext_stats):
        s = ext_stats[repo]
        entry = merge_repo_stats(cache, repo, s["added"], s["deleted"], s["count"], "external")
        print(f"  [ext] {repo}... +{entry['added']}/-{entry['deleted']} ({s['count']} PRs)", flush=True)
    return len(ext_stats)


def sum_cache_totals(cache):
    """Lifetime totals across every repo ever recorded, including repos since deleted."""
    totals = {"added": 0, "deleted": 0, "commits": 0, "repos_with_commits": 0}
    for entry in cache["repos"].values():
        totals["added"] += entry.get("added", 0)
        totals["deleted"] += entry.get("deleted", 0)
        totals["commits"] += entry.get("commits", 0)
        if any(entry.get(k, 0) for k in ("added", "deleted", "commits")):
            totals["repos_with_commits"] += 1
    return totals


def warn_if_shrunk(previous, totals):
    """Lifetime totals must never fall; report loudly if they do."""
    for key in ("added", "deleted", "commits"):
        if previous.get(key, 0) > totals[key]:
            print(f"WARN: lifetime {key} fell from {previous[key]:,} to {totals[key]:,}", flush=True)


def main():
    print(f"Counting LOC for @{USERNAME} via API (deterministic, no cloning)...", flush=True)

    cache = load_cache()
    previous = dict(cache.get("lifetime_total") or {})

    owned_repos = get_owned_repos()
    print(f"\nPhase 1: Owned repos ({len(owned_repos)} via user/repos?affiliation=owner)", flush=True)
    repos_failed = refresh_owned(cache, owned_repos)

    print("\nPhase 2: External repos (closed PRs via search/issues)", flush=True)
    external_seen = refresh_external(cache)
    print(f"  External repos seen this run: {external_seen}", flush=True)

    totals = sum_cache_totals(cache)
    net = totals["added"] - totals["deleted"]
    warn_if_shrunk(previous, totals)

    print(f"\n{'='*60}", flush=True)
    print(f"TOTAL: +{totals['added']:,} / -{totals['deleted']:,} / net {net:,}", flush=True)
    print(f"Across {totals['repos_with_commits']} repos, {totals['commits']} commits/PRs", flush=True)
    print(f"Owned lookups failed this run: {repos_failed} (kept cached values)", flush=True)
    print(f"{'='*60}", flush=True)

    cache["lifetime_total"] = {**totals, "net": net}
    save_cache(cache)
    print(f"Cache → {CACHE_FILE}", flush=True)

    svg = generate_svg(totals["added"], totals["deleted"], totals["repos_with_commits"], totals["commits"])
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    svg_path = os.path.join(OUTPUT_DIR, "loc-stats.svg")
    with open(svg_path, "w") as f:
        f.write(svg)
    print(f"SVG → {svg_path}", flush=True)

    json_path = os.path.join(OUTPUT_DIR, "loc-stats.json")
    with open(json_path, "w") as f:
        json.dump({
            "username": USERNAME,
            "emails_matched": EMAILS,
            "total_added": totals["added"],
            "total_deleted": totals["deleted"],
            "net_lines": net,
            "total_commits": totals["commits"],
            "repos_with_commits": totals["repos_with_commits"],
            "repos_failed": repos_failed,
            "method": "api_stats_contributors + api_search_closed_prs (lifetime cache)",
            "updated": datetime.now(timezone.utc).isoformat()
        }, f, indent=2)
    print(f"JSON → {json_path}", flush=True)


if __name__ == "__main__":
    main()
