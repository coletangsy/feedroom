# Feedroom instructions

## Browser and computer use

- Browser and computer-use tools are authorized by default for in-scope research in this repository. Prefer Google Chrome for browser work unless the user specifies another browser.
- Open research tabs, search, navigate, and read public sources without asking for routine confirmation. Use browser interaction directly when needed; do not require a failed web-reader attempt first.
- Follow the tools' permission requirements for consequential actions. This research authorization does not expand the task to sending messages, purchases, or account/security changes.

## Daily Threads digest

Use `feedroom collect` to inspect candidate JSON, `feedroom preview` for a source-title draft, and `feedroom preview --editorial` for the Cantonese digest.

- Ground each headline in its event evidence. Keep the Hong Kong date on the first line and place up to six headlines below it.
- The local Docker host owns the daily trigger. See the [README](README.md) for Compose and publishing.
- Keep runtime journals and credentials out of Git. Use fixtures and a mocked Threads client for automated checks.
- Run `python3 -m unittest discover -s tests -v` for Python changes.

## Releases

- Use sequential versions starting at `v00001`. Create each short-lived `release/vXXXXX` branch from current `main`. Feature and fix PRs for that release target its release branch and record changes under `Unreleased`.
- After acceptance, move the release notes into a dated changelog section and merge the release PR to `main`. Publish the same version as a Git tag and GitHub Release only after Feedroom checks pass on the exact merge commit. See the [release procedure](README.md#發版).

## After a pull request merges into `main`

- Confirm the PR was merged into `main` on GitHub and record its head and merge SHAs. Check the [branch cleanup workflow](.github/workflows/delete-merged-branch.yml) for the remote source branch result. Run `node --test .github/tests/delete-merged-branch.node-test.mjs` when changing that workflow.
- On the Docker host, check `git status --short --branch` and `git worktree list`. Run `git fetch --prune origin`, switch the scheduled checkout to `main` with `git switch -- main`, and fast-forward it with `git merge --ff-only origin/main`. Confirm the checkout is clean, `HEAD` equals `origin/main`, and the PR merge commit is an ancestor of `HEAD` before rebuilding. Preserve any local changes or commits that prevent this sync and report the blocker.
- Remove only the merged PR's local branch with `git branch -d` after confirming its tip is in `main`. For a squash or rebase merge, use `git branch -D` only if the local tip exactly matches the verified PR head SHA and the PR merge commit is in `main`. If the branch is checked out in a separate worktree created for this PR, remove that worktree only when it is clean and the branch is verified. Keep any branch with unmerged local commits.
- Deploy from a published release tag after syncing `main`. Read the loaded scheduler's arguments to identify each scheduled Compose service. The loaded Mac LaunchAgents use `feedroom-cards publish --with-cards` daily at 09:30 HKT and `feedroom-cards paper-publish` every Thursday at 15:00 HKT. Check for a loaded Sunday `weekly-publish` job before changing its schedule. Follow the [Docker image policy](README.md#本機-docker-映像政策) to build, verify and activate the versioned image. Preserve the `threads-state` volume. Remove superseded scheduler images after verification and report branch cleanup, the release version and SHA, active and removed image IDs, and verification results.

## Documentation

- [README](README.md) covers the daily digest format, setup, previews, and scheduling.
- [ARCHITECTURE.md](ARCHITECTURE.md) describes collection, editorial validation, publication, and recovery.
- [CHANGELOG.md](CHANGELOG.md) records delivered behavior and documentation changes.
- Update `ARCHITECTURE.md` when sources, candidate fields, selection limits, scheduling, delivery permissions, or seen-state handling changes. Update `CHANGELOG.md` for user-visible or workflow-significant changes.

## GitHub issue tracking

- Before creating a working branch for a bug fix or feature, confirm the original GitHub issue and its acceptance criteria. Reuse an existing issue for the same work. If needed, open one with context, expected behavior, and verification steps.
- Reference the original issue in the PR. Use `Closes #123` only if merging into the default branch satisfies all acceptance criteria. Use a plain issue link for a PR to a release branch, partial work, or work awaiting a release, deployment, or acceptance check.
- After merge, verify the original criteria and record the PR and any required release, deployment, or acceptance evidence on the issue. Once all criteria pass, close the issue as `completed` if it is still open. Read back the GitHub state and closure reason even when GitHub closes it automatically. Keep incomplete issues open and record the next step.
