# Contributing

Issues are welcome: bug reports, questions and feature requests. Report
security problems privately; see [SECURITY.md](SECURITY.md).

## Pull requests from outside the team

1. For anything larger than a small fix, open an issue first and say what you
   want to change. It saves you work if the change does not fit, or belongs
   in the commercial edition (more organisations and users, roles, SSO, audit
   log, public API, webhooks, phone-system integrations, cross-call insights).
2. Fork the repository, branch from `main` and make the change. Setup and
   test commands are in the [README](README.md#development); the rules the
   code follows are in [CLAUDE.md](CLAUDE.md).
3. Open the pull request. A bot asks you to sign the
   [contributor licence agreement](CLA.md) by replying with one comment. You
   sign once. We ask because a commercial edition is built on this code; the
   agreement leaves the copyright with you. Everyone who wrote a commit in
   the pull request signs, and each commit's email must belong to a GitHub
   account, or the bot cannot tell who wrote it. The person who opens the
   pull request signs too. The `cla/verified` status stays red until
   everyone has signed; the `cla` check's summary names who is missing.
   Comment `recheck` to run the check again.
4. CI must be green and a maintainer must approve before it is merged.

Every new piece of UI text needs both the English and the Polish string. If
you do not write Polish, say so in the pull request and we will add it.

## Maintainer workflow

1. Branch from `main` (`phase-1`, `engine-contract`, `fix-upload-limit`, ...).
2. Keep a PR to one project where possible: web PRs touch `apps/web/`, engine
   PRs touch `apps/engine/`. A contract change touches both, in one PR.
3. Run the checks listed in `CLAUDE.md` before pushing; CI runs the same ones
   plus a full `docker compose` start.
4. Open a PR that names the spec items it builds ("items 59, 60").
5. CI must be green and the other maintainer must approve (branch
   protection enforces both, for admins too). Squash-merge, delete the
   branch.
6. No AI co-author lines or "Generated with" footers in commits or PRs.
7. Outside pull requests: merge only when the `cla/verified` status is green
   (it is set by `cla-verify.yml` running from `main`; the `cla` job runs
   the pull request's own copy of the workflow and proves nothing by itself)
   and every
   commit shows a linked GitHub account as its author. The check does not
   look at `Co-authored-by` lines or past the first 250 commits, so check
   those by hand. A commit can carry a maintainer's e-mail address without
   being written by one: the check always requires the signature of whoever
   opened the pull request, but read the commit list of an outside pull
   request yourself.
8. An outside pull request that touches `.github/` is never trusted on its
   checks alone: its workflows are the ones that ran. Read every line of the
   change, and do not approve its workflow runs before you have.
