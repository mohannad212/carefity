# Working agreement for Claude sessions

The owner runs more than one Claude session on this repo at once: cloud sessions build features,
and a session on the owner's computer runs the backend and Metro for their phone (Expo Go). The
sessions can't see each other's branches or conversations. **`main` on GitHub is the only thing
they share**, so finished work must reach `main`, not stay on a feature branch.

## When a piece of work is finished (a cloud or feature-branch session)

1. Commit and push the branch.
2. Open a pull request into `main` (or update the open one), and update the branch from `main`
   first if `main` has moved.
3. Run the mobile checks locally (`npm run typecheck`, `npm run lint`, `npm run types:check`,
   `npx jest` in `mobile/`), and backend checks if the backend changed.
4. Wait for every CI check on the PR to pass, then **merge it into `main`** (merge commit). Never
   merge with a red or pending check; fix it first.
5. Tell the owner, in one block they can paste to their other session, what changed and what to
   run. For example: pull `main`, `npm install` in `mobile/` if `package.json` changed, `alembic
   upgrade head` in `backend/` if there's a migration, then `npx expo start -c` and reload Expo Go.

## When a session starts (especially the one on the owner's computer)

- `git fetch origin && git status`. If `main` has moved, pull it before running anything, and
  check `git log` for work merged by other sessions.
- After a pull, restart Metro with `npx expo start -c` so Expo Go doesn't serve an old bundle.

## graphify

A code knowledge graph lives in graphify-out/ (local only, excluded via .git/info/exclude).

- Before the first grep or source-file read for a codebase question, run `graphify query "<question>"`; use `graphify path "<A>" "<B>"` for relationships and `graphify explain "<concept>"` for one concept. Read raw files only for lines the graph located.
- After modifying code, run `graphify update .` (AST-only, no API cost).
