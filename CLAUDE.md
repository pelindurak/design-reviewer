Read @AGENTS.md, @DEVELOPMENT.md and @fetch-agent/NOTES.md before making changes.

## Commits

- Keep commit messages short: one line.
- Do not add AI attribution, such as "made by Claude" or `Co-Authored-By` lines.

## Agentverse

- `avctl` is installed. Use it to deploy and manage the Design Reviewer agent; never tell the user to paste files into the Agentverse editor.
- Agent address: `agent1qvm8sr62enqrxsle92k8v95tzgad6rftxpp86seecrms90eghyh8zzt29rj` (from `fetch-agent/.avctl/config.toml`).
- Deploy from `fetch-agent/` with `avctl hosting deploy --name "Design Reviewer"`. Always pass `--name`, because it defaults to "My Locally-Built Agent". It reads the address from `.avctl/config.toml`, uploads the `.py` files and `.env`, syncs `README.md`, the description and the starter prompts as the profile, and restarts the agent by itself, so never stop or start it by hand. Then check `avctl hosting status <address>` and `avctl hosting logs <address>`. Run `avctl <command> --help` for flags.
- Never use `avctl hosting refine`: it regenerates the code on Agentverse and may drop local fixes.
- Keep real keys out of `.env`, since it is uploaded with the code. Use `avctl hosting secret set`.
- Run `avctl auth status` first. If it says logged out or expired, ask the user to run `avctl auth login`.

## Vercel

- The Vercel CLI (`vercel`) is installed and logged in (team `shippers2`, project `design-reviewer`, production URL `https://design-reviewer-lilac.vercel.app`). Use it to deploy the export service yourself.
- The project's Root Directory setting is `export-service`, so deploy from the **repo root**, never from `export-service/`: `vercel deploy --prod --yes`. The repo root is linked already (`.vercel/` is git-ignored). Then check `https://design-reviewer-lilac.vercel.app/api/health` returns `{"ok": true}`.
- Env vars (`EXPORT_API_KEY`, `CRON_SECRET`, the Blob token) are already set on the project. Never print them or put them in files.
- If `vercel whoami` says logged out, ask the user to run `vercel login`.
