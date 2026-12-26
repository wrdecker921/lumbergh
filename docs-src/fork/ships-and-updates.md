---
sources:
  - local/lb-update
  - local/lb-ship-tag
  - local/lb-ship-verify
  - local/lb-signed-tags
  - local/lb-plugin-tag
  - local/lb-plugin-sync
  - backend/lumbergh/self_update.py
  - backend/lumbergh/routers/self_update.py
  - backend/lumbergh/plugin_follow.py
  - backend/lumbergh/routers/plugin_follow.py
  - frontend/src/components/SelfUpdateNotice.tsx
checked_against: 5f51345
---

# Ships and updates

The desktop is the machine that ships. Every ship gets a signed tag. The laptop follows ships:
it moves only to a commit that carries a tag signed by the desktop's key, and can do so by
itself when nothing is busy. Plugin releases work the same way, with a key of their own.

## lb-update

`local/lb-update` brings a checkout up to date. It works from wherever the checkout lives.

1. **Where to.** With a trusted ship key on this machine (`~/.config/lumbergh/ship-signers`) it
   moves only to the newest signed ship and refuses anything else. Without one it fast-forwards
   to the branch's upstream and prints "ships are NOT verified on this machine" (not on the
   machine that ships). A diverged branch stops it. On the machine that ships, a checkout
   ahead of the fork counts as up to date.
2. **Packages.** If `backend/pyproject.toml`, `backend/uv.lock`, `frontend/package.json` or
   `frontend/package-lock.json` changed, it stops before moving. Run
   `local/lb-update --with-packages` by hand to take the ship and install what it lists
   (`uv sync` with this machine's own `uv.lock`, which the repo does not carry, and `npm ci`).
3. **Build.** Rebuilds the frontend and installs `lb-hook` to `~/.local/bin`.
4. **Restart.** Only when `~/.config/lumbergh/autostart.sh` has a `CHECKOUT=` that is this
   checkout and a backend from this checkout is running. It stops exactly those pids. Inside a
   systemd user service it waits for the service to bring Lumbergh back; otherwise it starts
   `autostart.sh` itself. Anything else: "Updated. Restart Lumbergh yourself, then hard reload."

A failed build, or a Lumbergh that does not come back within about 75 seconds, puts the old
commit back and rebuilds it. tmux sessions are never touched.

| flag | does |
|---|---|
| `--dry-run` | prints each step, changes nothing |
| `--verified` | refuses without a trusted ship key |
| `--to <40-char commit>` | only that signed ship (what the automatic update approved); implies `--verified` |
| `--no-pull` | rebuild and restart what is checked out (a rollback) |
| `--with-packages` | by hand only: also install changed packages |

## Signed ships (on the desktop)

The ship key lives only on the desktop at `~/.config/lumbergh/ship-signing` (owner-only, used for
nothing else). After moving prod forward:

```bash
tag=$(local/lb-ship-tag)                 # signs HEAD as ship/<YYYY-MM-DD>-<n>, prints the tag
git push fork my-local-changes "refs/tags/$tag"
```

The day is UTC; `n` counts up.

## Following ships (on the laptop)

Once, by hand:

1. Put the desktop's PUBLIC ship key in `~/.config/lumbergh/ship-signers`, one line:
   ```
   lumbergh-ship namespaces="git" ssh-ed25519 AAAA...example...
   ```
   The real key is `~/.config/lumbergh/ship-signing.pub` on the desktop. Check the fingerprint
   matches: `ssh-keygen -lf <(cut -d' ' -f3- ~/.config/lumbergh/ship-signers)`. The file lives
   outside the checkout so nothing pulled can change it.
2. The first time, the laptop's scripts still come from an unverified pull. Check the first ship
   by hand:
   ```bash
   git fetch origin 'refs/tags/ship/*:refs/tags/ship/*'
   git -c gpg.ssh.allowedSignersFile=$HOME/.config/lumbergh/ship-signers verify-tag <newest ship tag>
   ```
   It must say `Good "git" signature for lumbergh-ship`.

What `lb-ship-verify` accepts (the checks are in `lb-signed-tags`): a real annotated tag under
`ship/`, with an SSH signature (PGP and X.509 are refused) that checks out against the trusted
file, whose commit is at or ahead of what runs here and on the remote branch. The furthest one
wins. It fetches over GitHub's public https address with no credential, no prompt and none of
your git config.

Exit codes: 0 found, 4 nothing newer, 3 no trusted file here, 1 refused.

### Updating by itself

```bash
touch ~/.config/lumbergh/auto-update        # on
rm ~/.config/lumbergh/auto-update           # off
```

`LUMBERGH_AUTO_UPDATE=1` or `=0` in the environment also works; `0` wins over the file. It is
always off on the machine that ships (it has `ship-signing`) and in a dev sandbox.

When on (`self_update.py`), Lumbergh checks about 90 seconds after it starts and every 30
minutes (plus or minus 5). With a verified newer ship:

- a changed package file stops it, and the page says so; take that ship by hand with
  `--with-packages`;
- otherwise it waits until no session is mid-turn, no review or queued PR is running and no
  gripe is being sent, then runs `lb-update --to <commit>`, detached.

Afterwards the page shows what changed and one line to go back. That line removes the
`auto-update` file, resets to the old commit and runs `lb-update --no-pull`. A ship that failed
here is listed in `~/.config/lumbergh/self-update-skip` and not tried again; a newer one is. The
log is `~/.config/lumbergh/self-update.log`; the state is `self-update.json`, also at
`GET /api/self-update`.

## Signed plugin releases

Claude Code cannot check signatures, so on the laptop Claude installs the plugin only from a copy
Lumbergh has checked.

### On the desktop, once per approved release, by hand

The releasing session reports the full commit hash and version. Then:

```bash
local/lb-plugin-tag --repo <your clone of the plugin repo> --commit <full 40-char hash> --version <X.Y.Z>
# read every changed file it lists; ! marks marketplace, hook, script and permission changes
local/lb-plugin-tag --repo <your clone of the plugin repo> --commit <same hash> --version <X.Y.Z> --sign --push
```

It refuses a short or symbolic commit, a commit not on `origin/main`, a diverged `main`, a
`plugin.json` that does not say that version, a version not higher than the last signed one, a
marketplace that lists the plugin other than once by a `./` path, and a release with a symbolic
link. `--sign` signs the tag `<plugin>--v<version>` with `~/.config/lumbergh/plugin-signing`,
separate from the ship key. Never run it from a hook or a timer.

### On the laptop, once

1. A read-only deploy key for the plugin repo at `~/.config/lumbergh/plugin-deploy-key`. For an
   SSH address the fetch uses only that key (no agent, no `~/.ssh/config`) and refuses without it.
2. `~/.config/lumbergh/plugin-follow` with `repo=<the repo's SSH URL>`, and `plugin=<plugin>`
   and `branch=` if they differ from the defaults.
3. `~/.config/lumbergh/plugin-signers`: `release namespaces="git" ssh-ed25519 AAAA...example...`
   (the desktop's `plugin-signing.pub`).
4. Run `local/lb-plugin-sync` once. It publishes the newest signed release to
   `~/.local/share/lumbergh/plugin-releases/<plugin>/current` and keeps the last three.
5. Point Claude's marketplace at that copy:
   ```bash
   claude plugin marketplace remove <marketplace>
   claude plugin marketplace add ~/.local/share/lumbergh/plugin-releases/<plugin>/current
   claude plugin install <plugin>@<marketplace>
   ```

From then on Lumbergh syncs about 2 minutes after start and every 30 minutes, signed releases
only, forward only, each one swapped in whole. Settings, General shows the installed version, the
newest signed release, and an Update button that runs Claude Code's own `plugin update`. It
refuses while the marketplace points anywhere else. Off: delete `plugin-follow`. Always off on
the desktop (it has `plugin-signing`) and in a dev sandbox.

## Check it works

- `local/lb-ship-verify; echo $?` on the laptop: a commit and tag, then 0 (or 4, up to date).
- `local/lb-update --dry-run` shows what it would do.
- `curl -s localhost:8420/api/self-update` and `/api/plugin-follow` show each one's state.
