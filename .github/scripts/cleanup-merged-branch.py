"""Check one merged PR's remote source branch. Deletion requires --apply."""

import argparse
import json
import re
import subprocess
from urllib.parse import quote


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def merged_in(pr, repo):
    return (pr.get("merged") is True
            and all((pr[side]["repo"] or {}).get("full_name") == repo for side in ("base", "head")))


def release_check(api, repo, default, task, number, release_number):
    """Return a retention reason unless both historical merges are proven."""
    release = task["base"]["ref"]
    branch = task["head"]["ref"]
    if (not re.fullmatch(r"release/v[0-9]{5}", release) or release == default
            or branch.startswith("release/") or number == release_number):
        return "Keep: expected a task merged into a numbered release"
    delivery = api(f"/pulls/{release_number}")
    if (not merged_in(delivery, repo) or delivery["base"]["ref"] != default
            or delivery["head"]["ref"] != release):
        return "Keep: release PR did not deliver this release to the default branch"

    # Compare immutable PR commits, even when the release ref no longer exists.
    current = api("/branches/" + quote(default, safe=""))["commit"]["sha"]
    chain = [task["head"]["sha"], task.get("merge_commit_sha"),
             delivery["head"]["sha"], delivery.get("merge_commit_sha"), current]
    if not all(re.fullmatch("[0-9a-f]{40}", sha or "") for sha in chain):
        return "Keep: incomplete release commit evidence"
    try:
        for older, newer in zip(chain, chain[1:]):
            output("git", "--no-replace-objects", "merge-base", "--is-ancestor", older, newer)
    except subprocess.CalledProcessError:
        return "Keep: release ancestry unproven or local commits missing"

    for name, expected in ((branch, number), (release, release_number)):
        head = quote(repo.split("/")[0] + ":" + name, safe="")
        matches = api(f"/pulls?state=all&head={head}&per_page=2")
        if len(matches) != 1 or matches[0]["number"] != expected:
            return "Keep: missing or reused PR branch name"
    events = api(f"/issues/{number}/events?per_page=100")
    if len(events) >= 100 or any(event["event"] in {"head_ref_deleted", "head_ref_restored"}
                                 for event in events):
        return "Keep: task branch recreated or event history incomplete"


def cleanup(number, apply=False, via_release_pr=None):
    origin = output("git", "remote", "get-url", "--push", "--all", "origin")
    match = re.fullmatch(r"(?:https://github\.com/|git@github\.com:)([\w.-]+/[\w.-]+)", origin)
    if not match:
        raise ValueError("Expected one GitHub origin push URL")
    repo = match[1].removesuffix(".git")

    def api(path=""):
        return json.loads(output("gh", "api", "--hostname", "github.com", f"repos/{repo}{path}"))

    info = api()
    pr = api(f"/pulls/{number}")
    head, base = pr["head"], pr["base"]
    default = info["default_branch"]
    if info["full_name"] != repo or not merged_in(pr, repo):
        return "Keep: expected a merged PR within origin"
    if via_release_pr is None and base["ref"] != default:
        return "Keep: merge did not target the default branch"
    branch, sha = head["ref"], head["sha"]
    if not branch or branch in {"main", default, base["ref"]}:
        return "Keep: missing, main, default or base branch"
    if not re.fullmatch("[0-9a-f]{40}", sha or ""):
        raise ValueError("Missing or invalid merged head SHA")
    ref = f"refs/heads/{branch}"
    output("git", "check-ref-format", ref)
    if via_release_pr is not None:
        reason = release_check(api, repo, default, pr, number, via_release_pr)
        if reason:
            return reason

    def tip():
        return output("git", "ls-remote", "--refs", origin, ref)

    if tip() != f"{sha}\t{ref}":
        return "Keep: branch absent or tip changed"
    details = api("/branches/" + quote(branch, safe=""))
    if details.get("protected") is not False or details["commit"]["sha"] != sha:
        return "Keep: protected, unknown protection or changed tip"
    for key, value in (("head", repo.split("/")[0] + ":" + branch), ("base", branch)):
        pulls = api(f"/pulls?state=open&{key}={quote(value, safe='')}&per_page=1")
        if pulls != []:
            return "Keep: possible open PR dependency"
    if not apply:
        route = f" via {base['ref']} PR #{via_release_pr} to {default}" if via_release_pr else ""
        return f"Dry run: eligible {repo} {ref} at {sha}{route}"
    # A PR may still open after the reads. The lease protects concurrent pushes.
    result = subprocess.run(["git", "push", f"--force-with-lease={ref}:{sha}", origin, f":{ref}"])
    latest = tip()
    if latest:
        if latest != f"{sha}\t{ref}":
            return "Keep: branch advanced during cleanup"
        result.check_returncode()
        raise RuntimeError("Remote branch still exists")
    return f"Verified absent: {repo} {ref}"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("number", type=int, help="merged pull request number")
    parser.add_argument("--via-release-pr", type=int, help="merged release PR delivering this task")
    parser.add_argument("--apply", action="store_true", help="delete the eligible remote branch")
    args = parser.parse_args()
    if args.number < 1 or (args.via_release_pr is not None and args.via_release_pr < 1):
        parser.error("Expected a positive PR number")
    print(cleanup(args.number, args.apply, args.via_release_pr))
