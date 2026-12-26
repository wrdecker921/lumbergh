---
sources:
  - backend/lumbergh/editor.py
  - backend/lumbergh/routers/editor.py
  - frontend/src/components/FileBrowser.tsx
checked_against: 5f51345
---

# Zed button

The Files panel has a **Zed** button. It opens the session's folder, plus the file you are
previewing, in Zed on the machine that runs Lumbergh. Pressing it from a phone opens Zed on that
machine's desktop, not on the phone.

It shows on desktop browsers only, and only where the server finds the editor
(`GET /api/editor` says `available`).

## How the server finds the editor

`editor.resolve_editor()` looks, in order:

1. `zed` (or `LUMBERGH_EDITOR_CMD`) on the server's PATH;
2. `~/.local/bin/<command>`, because a boot script's PATH often leaves it out;
3. under WSL only, Zed's Windows launcher at
   `/mnt/c/Users/*/AppData/Local/Programs/Zed/bin/zed`.

The command is fixed on the server and never comes from a request. It runs as an argument list,
no shell, detached. A file path from the page must be inside the session's folder.

## Native Linux (a Bazzite or Fedora desktop)

Install Zed the usual way so `zed` is on PATH or in `~/.local/bin`. When Lumbergh runs as a
systemd user service it has no display variables. The server then borrows `DISPLAY`,
`WAYLAND_DISPLAY`, `XAUTHORITY`, `XDG_SESSION_TYPE`, `XDG_CURRENT_DESKTOP` and
`DBUS_SESSION_BUS_ADDRESS` from `systemctl --user show-environment`. With still no display it
answers 409 "can't open here: no desktop session to open a window on", instead of starting a Zed
with no window.

## WSL

Install Zed on Windows, not inside WSL:

```powershell
winget install --id ZedIndustries.Zed -e
```

Its Windows install ships a WSL launcher, and the server finds it by itself, so the button needs
no setup.

Optional, to type `zed .` in terminals and tmux panes without restarting WSL:

```bash
Z=$(ls /mnt/c/Users/*/AppData/Local/Programs/Zed/bin/zed | head -1); echo "$Z"
mkdir -p ~/.local/bin
printf '#!/bin/sh\nexec "%s" "$@"\n' "$Z" > ~/.local/bin/zed && chmod +x ~/.local/bin/zed
```

Undo with `rm ~/.local/bin/zed`.

Zed's settings and keymap live on the Windows side (`%APPDATA%\Zed\settings.json`,
`keymap.json`). If the distro mounts `C:` read-only, a Zed window opened from WSL cannot save
them: edit them from a Zed started from the Windows Start menu.

## Another editor

Set `LUMBERGH_EDITOR_CMD` where Lumbergh starts (for example in `autostart.sh`), then restart
Lumbergh. It gets the folder and the file as arguments.

## Check it works

```bash
curl -s localhost:8420/api/editor          # {"available": true, "name": "zed"}
```

Then press the button. A 404 means the editor was not found; a 409 means there is no desktop
session to open a window on.
