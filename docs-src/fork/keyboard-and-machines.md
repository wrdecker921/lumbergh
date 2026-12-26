---
sources:
  - frontend/src/hooks/useSessionSwitchKeys.ts
  - frontend/src/utils/sessionNumbers.ts
  - frontend/src/utils/sessionOrder.ts
  - backend/lumbergh/workstation.py
  - frontend/src/utils/terminalPicturePaste.ts
  - frontend/src/components/Terminal.tsx
  - backend/lumbergh/routers/shared.py
  - backend/lumbergh/main.py
checked_against: 8cfeda5
---

# Session keys, pasted pictures, and which machine is this

## Session keys

On a session page, on a desktop browser, also while the terminal has focus:

| keys | go to |
|---|---|
| Alt+Left / Alt+Right | the previous or next session in the sidebar's order |
| Alt+Up / Alt+Down | the previous or next session that needs you (stuck or asking) |
| Alt+1 ... Alt+9, Alt+0 | the first ten rows the sidebar shows (top row or number pad) |

- Hold Alt a moment to see the numbers beside the rows.
- Rows hidden by the "Needs you" filter take no number. Sessions past the tenth have none.
- If nothing needs you, Alt+Up/Down shows "Nothing needs you".
- Alt+Shift+digit and Ctrl+Alt are left alone.
- Alt+digit is taken from the browser's tab switching and the shell's numeric argument.
  Alt+Left/Right costs the browser's Back and Forward on session pages.
- On macOS, where Option+arrow and Option+digit already mean something, the browser keeps them.
- Ctrl+[ and Ctrl+] no longer switch sessions. In a terminal Ctrl+[ is Escape, which now
  reaches Claude again.

Code: `frontend/src/hooks/useSessionSwitchKeys.ts`, numbering in `utils/sessionNumbers.ts`,
order in `utils/sessionOrder.ts`.


## Pictures pasted into the terminal

With a screenshot on the clipboard, Ctrl+V or Shift+Insert in the terminal saves the picture to
Shared and pastes its path into the session, followed by a space and no Enter. Claude Code shows it
as `[Image #1]`. The browser reads the clipboard, so the session needs no display of its own and
the browser can be on another machine.

- Text pastes work as before, and text wins when the clipboard holds both.
- Ctrl+V needs Settings, General, "Ctrl+V pastes in the terminal" on. With it off, Ctrl+V sends a
  literal ^V as before. Ctrl+Shift+V carries only text (in Chrome at least), never a picture.
- Each upload gets its own name (`screenshot_<date>_<time>_<8 hex>.<ext>`, the extension kept to
  letters and numbers), so two pictures in the same second are both kept.
- Several pictures go in the order they were pasted. A notice shows while they are on their way;
  a failure says which step failed ("The picture didn't upload", or "The picture is in Shared, but
  didn't reach the session") and stays up for a few seconds.
- The path goes to the session the picture was pasted in, even after you switch to another one.
  It is sent through the send endpoint with `paste: true`, which uses a tmux buffer of its own, so
  two sends at once never paste each other's text.

Code: `frontend/src/utils/terminalPicturePaste.ts`, `frontend/src/components/Terminal.tsx`,
`backend/lumbergh/routers/shared.py` (upload), `backend/lumbergh/main.py` (send).

## Which machine is this: desktop or laptop

One line in `~/.config/lumbergh/workstation.env` says which machine Lumbergh runs on:

```bash
echo 'LUMBERGH_WORKSTATION=desktop' > ~/.config/lumbergh/workstation.env   # then restart Lumbergh
```

- Values are `desktop` and `laptop`. No file, an empty value, or anything else means `laptop`.
  That is the cautious side: a new machine starts without desktop-only features and needs no
  setup for that.
- Lumbergh reads the file itself, once, however it was started. A change needs a restart.
- An environment variable of the same name wins over the file.
- The format is `KEY=value` lines; `export`, quotes, `#` comments, Windows line ends and a BOM
  are all fine.
- The build is the same everywhere.
- `dev-backend start` copies the file to the dev sandbox with the rest of prod's data.
- It is not called `.env` because Claude's own settings on this machine refuse to read files of
  that name.

### Other lines in the same file

| line | read by | page |
|---|---|---|
| `LUMBERGH_USAGE=off` | `workstation.setting()` in the backend (the environment wins) | [Usage counts](usage-counts.md) |
| `LUMBERGH_DEV_PAGE_HOST=127.0.0.1` | `local/dev-backend`, from the file only | [Dev sandbox](dev-sandbox.md), [Security](security.md) |

### Desktop only so far

- The full gripe system. A laptop can at most send (see [Gripes](gripes.md)).

A new desktop-only feature asks `workstation.is_desktop()` in the backend
(`backend/lumbergh/workstation.py`). Hiding it in the page is not enough.

### Check it works

```bash
cd backend && uv run python -c 'from lumbergh import workstation; print(workstation.name())'
```

Run it from the checkout's `backend/` folder. It prints `desktop` or `laptop`.
