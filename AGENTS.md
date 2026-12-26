# Feedroom instructions

## Browser and computer use

- Browser and computer-use tools are authorized by default for in-scope research in this repository. Prefer Google Chrome for browser work unless the user specifies another browser.
- Open research tabs, search, navigate, and read public sources without asking for routine confirmation. Use browser interaction directly when needed; do not require a failed web-reader attempt first.
- Follow the tools' permission requirements for consequential actions. This research authorization does not expand the task to sending messages, purchases, or account/security changes.

## Daily Threads story

Use `feedroom collect` to inspect candidate JSON, `feedroom preview` for a source-title draft, and `feedroom preview --editorial` for the Cantonese story.

- Select one supported event or skip. Open directly with a concrete finding and explain its practical relevance in conversational Hong Kong Cantonese. Omit date headers, edition labels and bullets. Keep the Hong Kong run date in the journal.
- The local Docker host owns the daily trigger. See the [README](README.md) for Compose and publishing.
- Keep runtime journals and credentials out of Git. Use fixtures and a mocked Threads client for automated checks.
- Run `python3 -m unittest discover -s tests -v` for Python changes.

## Releases

- Use sequential versions starting at `v00001`. Create each short-lived `release/vXXXXX` branch from current `main`. Feature and fix PRs for that release target its release branch and record changes under `Unreleased`.
- After acceptance, move the release notes into a dated changelog section and merge the release PR to `main`. Publish the same version as a Git tag and GitHub Release only after Feedroom checks pass on the exact merge commit. See the [release procedure](README.md#發版).

## After a pull request merges into `main`

- Confirm the PR was merged into `main` on GitHub and record its head and merge SHAs.
- On the Docker host, check `git status --short --branch` and `git worktree list`. Run `git fetch --prune origin`, switch the scheduled checkout to `main` with `git switch -- main`, and fast-forward it with `git merge --ff-only origin/main`. Confirm the checkout is clean, `HEAD` equals `origin/main`, and the PR merge commit is an ancestor of `HEAD` before rebuilding. Preserve any local changes or commits that prevent this sync and report the blocker.
- Remove only the merged PR's local branch with `git branch -d` after confirming its tip is in `main`. For a squash or rebase merge, use `git branch -D` only if the local tip exactly matches the verified PR head SHA and the PR merge commit is in `main`. If the branch is checked out in a separate worktree created for this PR, remove that worktree only when it is clean and the branch is verified. Keep any branch with unmerged local commits.
- Deploy from a published release tag after syncing `main`. Read the loaded scheduler's arguments to identify each scheduled Compose service. The loaded Mac LaunchAgents use `feedroom-cards publish --with-cards` daily at 09:30 HKT and `feedroom-cards paper-publish` every Thursday at 15:00 HKT. Check for a loaded Sunday `weekly-publish` job before changing its schedule. Follow the [Docker image policy](README.md#本機-docker-映像政策) to build, verify and activate the versioned image. Preserve the `threads-state` volume. Remove superseded scheduler images after verification and report branch cleanup, the release version and SHA, active and removed image IDs, and verification results.

## Documentation

- [README](README.md) covers the daily story format, setup, previews, and scheduling.
- [ARCHITECTURE.md](ARCHITECTURE.md) describes collection, editorial validation, publication, and recovery.
- [CHANGELOG.md](CHANGELOG.md) records delivered behavior and documentation changes.
- Update `ARCHITECTURE.md` when sources, candidate fields, selection limits, scheduling, delivery permissions, or seen-state handling changes. Update `CHANGELOG.md` for user-visible or workflow-significant changes.

## Repository language

Use Hong Kong Traditional Chinese for conversation unless the user requests another language.

Always write repository guidance, technical documentation, file and branch names, code identifiers, comments, changelogs, templates, test descriptions, issues, commit messages, pull requests and reviews in English.

Write the daily story in Cantonese and preserve the language of source headlines. Preserve exact quotations, source data and externally defined identifiers when accuracy depends on the original wording. Write any accompanying explanation in English.

## GitHub issue tracking

Follow the user's authorization for each action. These instructions do not authorize commits, remote changes, merges or deployments.

1. Read the README, relevant code, tests and local instructions. Check `git status --short --branch` and verify the remote, account and default branch.
2. For features and bug fixes, reuse or create [an issue](.github/ISSUE_TEMPLATE/task.md) and confirm the expected behavior, acceptance criteria and verification steps before branching. Documentation-only, maintenance-only and configuration-only changes may skip issue creation. Without an issue, keep the task branch prefix, omit the issue number and remove issue placeholders and closing keywords from the PR.
3. Verify the personal owner login. Include `--assignee OWNER` in `gh issue create` and same-repository `gh pr create`. Check `gh issue view N --json assignees` or `gh pr view N --json assignees`. If missing, use `gh issue edit N --add-assignee OWNER` or `gh pr edit N --add-assignee OWNER` and verify again. Preserve other assignees. Report any unauthorized write as pending.

### Work on a feature branch

1. Start current-release work from the latest remote `release/vXXXXX` branch. Use a short-lived task branch such as `chore/42-update-guidance`. Keep edits off integration and default branches.
2. For work that will resolve the issue on merge, use **Development → Create a branch** on the issue and check out that branch locally. Verify the link. For release-branch PRs and partial work, use an unlinked task branch so the issue can stay open.
3. Keep the diff focused. Preserve unrelated edits and exclude credentials, local settings and private data. Add a focused check for changed behavior, run the applicable project checks and review both staged and unstaged diffs.

### Open and verify the pull request

1. Open a PR against the same release branch for current-release work. Reserve the default branch for the release PR after acceptance. Use the [PR template](.github/pull_request_template.md), include test evidence and remaining risks, and verify the owner is assigned to the PR.
2. Put one `Closes #42` line per completed issue in the PR body when merging into the default branch meets all acceptance criteria. Replace the example number and remove any unused placeholder.
3. Use `Refs` followed by the plain issue URL for partial work, integration PRs or pending release, deployment or acceptance checks. Verify the PR's Development section lists only issues intended to close. Check for automatic links from branches and closing keywords in commits.
4. After merge, verify the merge SHA, issue states and closure reasons. For merges into the default branch, run `python3 .github/scripts/cleanup-merged-branch.py N` from a trusted checkout with the PR number. Review the origin, branch and SHA. Repeat with `--apply` only when remote cleanup is authorized. Report deletion or retention. Follow the post-merge procedure above for `main`.
5. Report what was verified locally, on GitHub and in any deployed environment separately. Record the PR and required acceptance evidence on the issue. Close it as `completed` only after every criterion passes. Otherwise leave it open with the next step.

## Local maintenance checks

Use authenticated GitHub CLI, Git and Python 3.9+ from the repository root. Web-created items need a separate assignment check. Keep automatic head branch deletion off. The local command skips forks, protected or changed tips and open PR dependencies. Its SHA lease protects newer commits. Run `python3 -B .github/scripts/test_cleanup.py` after changes to cleanup.

For a task merged through a numbered release, fetch the latest history and preview with `python3 .github/scripts/cleanup-merged-branch.py TASK_PR --via-release-pr RELEASE_PR`. Supply the task PR first and the merged release PR second. Without this option, the command still requires a direct merge to the default branch.

The release check verifies both same-repository merges and commit ancestry from the task tip through `release/vXXXXX` to the current default branch. It works even after the release branch is gone. It retains branches with missing evidence, ambiguous PR names or recorded task branch deletion or restoration. A ref recreated at the same SHA without a recorded event can be indistinguishable. Keep the branch if ownership is uncertain. Review the task ref, SHA and release route before any separately authorized `--apply`. Only the task ref is targeted in this mode.
