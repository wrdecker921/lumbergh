---
sources:
  - backend/lumbergh/caller.py
  - backend/lumbergh/main.py
  - backend/lumbergh/auth.py
  - backend/lumbergh/cli.py
  - backend/lumbergh/routers/claude_telemetry.py
  - frontend/viteCallerGuard.ts
  - local/dev-backend
  - local/fedora/autostart.sh.example
  - .githooks/pre-push
  - frontend/.npmrc
checked_against: 8cfeda5
---

# Security

Four separate guards. Each covers one way in and says what it does not cover.

## Who can reach Lumbergh

Lumbergh listens on every network interface by default (`cli.py`, `--host 0.0.0.0`), with no
password unless you set one. Whoever reaches its port can type into your sessions. So:

**Desktop:** only the desktop itself, and Tailscale through `tailscale serve` (https, port 8444:
the phone's address). Not the home wifi, not `http://<name or address>:8420`.

- Prod: `--host 127.0.0.1` in `~/.config/lumbergh/autostart.sh`. Undo: take it out, restart
  Lumbergh.
- Dev page: `LUMBERGH_DEV_PAGE_HOST=127.0.0.1` in `~/.config/lumbergh/workstation.env`, read by
  `local/dev-backend`. Undo: take it out, then `local/dev-backend stop` and `start`.
- `tailscale serve --bg --https=8444 http://localhost:8420` still works with it.

**Fedora laptop:** keep `--host 127.0.0.1` (it is in `local/fedora/autostart.sh.example`).
Fedora Workstation's firewall allows incoming ports 1025 to 65535; other editions may differ
(`firewall-cmd --list-all` shows it).

**Check:** `ss -ltn | grep -E ':(8420|5173) '` shows `127.0.0.1`, not `0.0.0.0` or `*`.

## Only Lumbergh's own page may call it

Any website open in your browser can send requests to `localhost:8420`. Nothing under `/api`,
and no live terminal, answers a page other than Lumbergh's own (`caller.OwnPageOnly`, the
outermost middleware). Code: `backend/lumbergh/caller.py`.

- "Its own" is worked out per request: the page's origin must be the very address the request
  was sent to. Localhost, the machine's name, its Tailscale address and `tailscale serve` all
  work, on every machine, with no list to keep.
- A website could point a name of its own at this machine. So the name must be one no website
  can hand out: an IP address, a bare name, or a name under `ts.net`, `local` or
  `localhost`. Opening Lumbergh by any other name, such as a domain of your own, is refused.
- Scripts (`lb`, `lb-send`, hooks, curl) send no `Origin` and work as before.
- No website can show Lumbergh in a frame (`frame-ancestors 'self'`, `X-Frame-Options:
  SAMEORIGIN`), where a click meant for it could land in Lumbergh.
- A refused request gets 403 "Lumbergh only answers its own page"; a refused websocket closes
  with code 4403.
- The glasses page opened from Lumbergh (`/glasses`) works. The glasses app packed as its own
  file (`glasses/pack.sh`) runs from another address, so it is refused.
- Behind the dev page Vite sees the real caller and vouches for it, terminals included
  (`frontend/viteCallerGuard.ts`). A request Vite marked as from outside is refused.

Stricter still, per endpoint:

| endpoint | rule |
|---|---|
| `/api/gripe` | own page, and only loopback or Tailscale addresses (`only_nearby`) |
| `/api/usage` | own page only (`only_own_page`); write-only |
| `/api/claude-telemetry` | loopback only, never from any page, never relayed |

This is about websites. It does not keep other people on the same network out: that takes a
password, or listening on fewer addresses (above).

## Secret check before every push

`.githooks/pre-push` scans the commits no remote has yet and stops the push if one contains
something that looks like a password or key. It names the file and line, never the value
(`--redact=100`). It does not read commit messages.

- The scanner is betterleaks at one pinned build (sha256 in the hook). A missing or different
  build stops the push.
- It runs in a bubblewrap sandbox with no network, no environment, no home folder, and only this
  repo's git data, read-only. `bwrap` must be installed.

**Turn it on** once per clone, and again when the hook file changes. This covers every branch and
worktree of the clone:

```bash
install -m755 .githooks/pre-push "$(git rev-parse --git-common-dir)/hooks/pre-push"
```

It is a copy, not `core.hooksPath=.githooks`: that would skip the check on a branch without the
file, and run someone else's version on theirs.

**Allow a fake value** in a test with a `betterleaks:allow` comment on its line.

A machine that only pulls, such as the laptop, needs none of this.

## npm install scripts are off

`frontend/.npmrc` sets `ignore-scripts=true`. Packages still install, but none may run its own
code while installing, which is how hijacked npm packages usually get in. It also skips
`pre`/`post` hooks of `npm run`; `package.json` has none.

- It comes with the repo, so every machine gets it on the next `npm ci` or `npm install`.
- Only esbuild (and fsevents, on macOS) has such a script, and the build and tests pass without
  it.
- It does not stop bad code inside a package from running later, during a build or in the page.
- The same file sets `min-release-age=7`: package versions published in the last 7 days are
  refused. Do not remove either line.

If a build ever fails over this, decide before allowing one script; do not turn the setting off.
