

## Commit and push as you go

- Commit every substantial change (code, tests, SQL, docs) by path as soon as it works, and push immediately (`git push origin <current-branch>`). Do not save commits for the end — stopped or interrupted sessions leave uncommitted work behind.
- Stage only the files you changed for your task (never `git add -A`, `git add .`, or `git commit -a`), and never commit secrets (`.env`), data/output dumps, or throwaway probe scripts.
- If `git push` is rejected because the remote moved, fetch and merge/rebase cleanly and push again (never force-push).
- A task is not complete while your changes remain uncommitted or unpushed; include the pushed commit hash(es) in your final report.

<!-- OPENWIKI:START -->

## OpenWiki

This repository has a generated `openwiki/` evidence index. It is optional just-in-time context, not required startup reading.

- Do not enumerate, preload, or search wikis at task start. Use retrieval when the user asks for it, when unfamiliar architecture or dependency behavior materially affects the task, or when source inspection leaves an important uncertainty. Stop once the question is grounded.
- When those conditions apply and OpenWiki retrieval tools are available, use `openwiki_search` for just-in-time context and `openwiki_read` for the relevant complete sections. If search returns `workspace_required`, ask which listed workspace to use and retry with its ID.
- Use `openwiki_list_workspaces` or `openwiki_list_wikis` when workspace membership itself needs to be discovered.
- If the retrieval tools are unavailable, read `openwiki/quickstart.md` and follow its links to the relevant pages.
- Treat source code and tests as authoritative. A brief's unknowns and review items are verification gaps, not automatic requirements.
- Prefer the narrowest quiet validation that proves the changed behavior. Preserve complete failure output.

Use the repository's documented maintenance process to refresh generated pages after source changes. Check its configuration and completed runs before relying on automatic updates. Do not hand-edit generated OpenWiki pages unless explicitly asked; prefer updating source code/docs and letting OpenWiki regenerate.

<!-- OPENWIKI:END -->
