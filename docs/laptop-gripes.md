# Gripes from the laptop

The laptop gets the megaphone and nothing else: no list, no buttons, no workers. A gripe, words
and pictures, goes over SSH to the desktop, where it joins the others. Its row says "from
laptop-fedora" and is handled as one from the desktop: a small, clear fix starts by itself and
lands on dev for your Keep or Undo; anything else waits for Launch. A note that holds a fix and,
apart from it, something new is split in two: the fix goes on like any other, the new part
waits under Features (LOCAL-SETUP.md, "From ticket to dev").

- The laptop always calls the desktop, never the other way round.
- It goes over Tailscale only. The desktop's SSH server does not listen on the home wifi, and takes
  keys only, never a password.
- On Tailscale the laptop may reach that one door on the desktop and nothing else (step 2). That
  step matters: Lumbergh on the desktop has no password, and whoever reaches it can type into
  your sessions.
- The laptop's key can do one thing on the desktop: hand in one gripe. No shell, no other
  command, no forwarding.
- If the desktop can't be reached, the gripe waits on the laptop and is tried again every 15
  minutes. It is deleted from the laptop once the desktop has it.
- Pictures go to the desktop and to your own Claude. **Keep work screens out of them.**

Not tried yet: the real route between two machines. It was proven on the desktop alone, against a
throwaway SSH server.

**Lumbergh on the desktop has no password.** Since 2026-12-19 the desktop's answers only the desktop
itself and, through `tailscale serve`, your Tailscale (LOCAL-SETUP.md, "Who can reach Lumbergh on
the desktop"). So the home wifi is no way in, and what the laptop may do on Tailscale is up to step 2.

**Before anything else**, run `lb-update` on the laptop: an older Lumbergh there can't send gripes.

## 1. Desktop: turn on SSH, on Tailscale only (once)

The home network's firewall already lets SSH in, so the limits come first and the server after.

```bash
# Where it may listen and who may come in: this address, this user, keys only.
sudo tee /etc/ssh/sshd_config.d/10-tailscale-only.conf >/dev/null <<EOF
ListenAddress $(tailscale ip -4)
AllowUsers $USER
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
LoginGraceTime 20
ClientAliveInterval 15
ClientAliveCountMax 3
EOF
sudo chmod 600 /etc/ssh/sshd_config.d/10-tailscale-only.conf

# At boot SSH must wait until Tailscale has its address.
sudo mkdir -p /etc/systemd/system/sshd.service.d
sudo tee /etc/systemd/system/sshd.service.d/10-after-tailscale.conf >/dev/null <<'EOF'
[Unit]
Wants=tailscaled.service
After=tailscaled.service
StartLimitIntervalSec=0

[Service]
ExecStartPre=/usr/bin/bash -c 'for i in {1..30}; do ip -4 addr show tailscale0 2>/dev/null | grep -q "inet " && exit 0; sleep 1; done; exit 1'
Restart=on-failure
RestartSec=30
EOF

# The server's own keys, then read the settings back BEFORE starting it.
sudo ssh-keygen -A
sudo sshd -T | grep -iE '^(listenaddress|allowusers|permitrootlogin|passwordauthentication|kbdinteractiveauthentication) '
```

It should say one `ListenAddress`, starting with `100.`, your user, and three times `no`. If it
says `0.0.0.0` or `[::]`, or lists a second address, stop here.

SSH can also be started by systemd's socket, which listens on every network whatever the settings
above say. It must be off:

```bash
systemctl is-enabled sshd.socket; systemctl is-active sshd.socket   # must say: disabled, inactive
sudo systemctl disable --now sshd.socket                            # only if it said anything else
```

Then:

```bash
sudo systemctl daemon-reload && sudo systemctl enable sshd && sudo systemctl restart sshd
ss -ltn | grep ':22 '; tailscale ip -4   # one line, with this address, not 0.0.0.0, * or 192.168.
```

**What to know:** with Tailscale off there is no SSH either. It tries again about every minute and
never falls back to listening everywhere. If the desktop ever gets another Tailscale address,
run this part again, put the new address in the rule of step 2, then `local/lb-gripe-key show` and
paste its lines on the laptop again.

## 2. Tailscale: what the laptop may reach (once, BEFORE the laptop joins)

By default every device on your Tailscale reaches every other, on every port. In the Tailscale
admin page, under Access controls, replace the rule that allows everything with this, and put
the desktop's address in it (`tailscale ip -4` there). Keep anything else you have in the file.

```json
{
  "tagOwners": { "tag:laptop": ["autogroup:admin"] },
  "grants": [
    { "src": ["autogroup:member"], "dst": ["*"], "ip": ["*"] },
    { "src": ["tag:laptop"], "dst": ["100.x.y.z"], "ip": ["tcp:22"] }
  ]
}
```

Your own devices go on as before (any you tagged yourself need a rule of their own). A device with the tag reaches the desktop's SSH door only.
There must be no other rule left that allows everything (`"src": ["*"]`).
(Written from Tailscale's own format, not tried here. The check at the end of step 3 is what counts.)

## 3. Laptop: onto Tailscale, letting nothing in

**Never sign in to Tailscale on the laptop**, not in its browser either: a sign-in there is the
whole account, rules included. It joins with a key that works once and already carries the tag.

**Was the laptop on your Tailscale before?** Then it is still signed in as you and would reach
everything. On the laptop: `sudo tailscale logout` (Windows: the tray menu, Log out). On the desktop,
in the admin page under Machines, remove the old laptop. From now on nothing can reach the laptop
over Tailscale any more, your phone included; gripes don't need that.

**On the desktop**, in the admin page under Settings, Keys: Generate auth key. Not reusable, not
ephemeral, tag `tag:laptop`. Copy the key over to the laptop; once used it is worth nothing. If joining fails, revoke it
there and make a new one.

**Fedora**
```bash
sudo dnf install tailscale
sudo systemctl enable --now tailscaled
read -rsp "auth key: " K; echo; sudo tailscale up --shields-up --auth-key="$K"; unset K
tailscale debug prefs | grep ShieldsUp     # must say true
tailscale status --self --json | grep -A2 '"Tags"'   # must say tag:laptop
```

**WSL:** install Tailscale in Windows only, not inside WSL, and close its sign-in window. In a
PowerShell window run as administrator: `tailscale up --shields-up --auth-key=THE-KEY`. WSL's
traffic goes through it. Use the desktop's address, not its name: names may not work from WSL.
(Not checked from here: your network or the laptop's rules may not allow Tailscale.)

On the desktop, the admin page under Machines should show the laptop with `tag:laptop`.

**Both: check the door, and that it is the only one.** With Lumbergh running on the desktop (or it
says closed for the wrong reason), on the laptop, with the desktop's address:
```bash
for p in 22 8444 8443 443 8501 8321 8420 5173; do timeout 5 bash -c "</dev/tcp/100.x.y.z/$p" 2>/dev/null \
  && echo "$p open" || echo "$p closed"; done
```
Only `22 open` is right. 8444 is Lumbergh and matters most; 8443, 443, 8501 and 8321 are the other
pages on the desktop. 8420 and 5173 are closed to every device now, so they say nothing about the
rule. If any other says open, turn Tailscale off on the laptop at once
(`sudo tailscale down`): either it still has an old sign-in (above), or the rule of step 2 is wrong.

## 4. Laptop: its own key

The same on Fedora and in WSL. Make a new one on every install; never copy a private key across.

```bash
(umask 077; mkdir -p ~/.ssh); ssh-keygen -t ed25519 -N '' -C '' -f ~/.ssh/lb_gripe_ed25519
cat ~/.ssh/lb_gripe_ed25519.pub          # this line may be copied; the file without .pub never
```

## 5. Desktop: let that key in

```bash
cd ~/projects/lumbergh
local/lb-gripe-key add fedora            # or: add wsl. Then paste the line from step 4
```

The name is yours to pick. It prints three lines for the laptop: where the desktop is, and the
key that proves it is your desktop.

## 6. Laptop: paste those lines, then try it

In a terminal on the laptop (in WSL: the Linux one), paste the three lines that step 5 printed.
Then reload the laptop's own Lumbergh page. The megaphone is there. Send "TEST, ignore: hello" with a picture:

- it should say **Sent**;
- on the desktop the row says "from laptop-fedora". Drop it.

If it says **Waiting to send**, this shows why:
```bash
ssh -F /dev/null -i ~/.ssh/lb_gripe_ed25519 -o IdentitiesOnly=yes -o BatchMode=yes \
  -o StrictHostKeyChecking=yes -o UserKnownHostsFile=~/.config/lumbergh/gripe_known_hosts \
  "$(sed 's/.*\["//;s/"\].*//' ~/.config/lumbergh/gripe.json)" </dev/null
```
`refused: not a tar` is good: it got through, and there was no gripe in it.

**WSL, words arrive but a gripe with a picture keeps waiting:** then big packets get lost on the way
through Windows. Try `sudo ip link set dev eth0 mtu 1280` in WSL and send again. It lasts until WSL
restarts. (A known cure for this, not tested here.)

## Moving to another install (WSL to Fedora)

1. On the **old** one, see that nothing waits: no number on the megaphone, and this says 0:
   `ls ~/.config/lumbergh/gripes/outbox 2>/dev/null | wc -l`
2. On the **new** one do steps 3 to 6 with another name. Both keys work side by side.
3. When you are done with the old one, on the desktop: `local/lb-gripe-key remove wsl`, and remove
   the old machine in the Tailscale admin page.
   `local/lb-gripe-key show` lists what is left.
4. To take the usage counts along, copy `~/.config/lumbergh/usage.sqlite` and `usage.key` over
   before Lumbergh starts there for the first time. To only read an old file:
   `local/lb-usage --file PATH`.

## Sending the laptop's logs (added 2026-12-28)

The same door carries the laptop's own logs to the desktop, by hand, with nothing new to set up:

```bash
local/lb-logs-send            # send what is new
local/lb-logs-send held       # lines held back, and why
local/lb-logs-send release ID # send a held line next time
local/lb-logs-send held ID    # one held line in full, masked
local/lb-logs-send drop ID    # never send it
local/lb-logs-send discard    # set aside a batch the desktop refused, and go on
local/lb-logs-send restart worklog   # after rotating a log: send it from its start
```

- **What goes:** the new lines of `~/.claude/worklog/worklog.jsonl` and `questions.jsonl`, the
  finished days of `~/.config/lumbergh/claude-telemetry/`, and numbers built from Claude's own
  session files (below). No session file itself is ever sent.
- **Held back:** a worklog or question line stays on the laptop until released or dropped if
  - the secret check flags it: the same pinned scanner the pre-push check runs (betterleaks
    1.10.1, its sha256 in `.githooks/pre-push`), in the same sandbox, over the line and each
    string in it. Words alone hold nothing: a note about revoking tokens or auditing secret
    scopes goes; a key, a private key block or a password in a web address is held;
  - or it has an email address or nine or more digits in a row (a phone, card or account
    number, however grouped);
  - or it has a word of your own (customer or project names), one per line in
    `~/.config/lumbergh/log-carry/hold-words.txt`.

  `held` says which check matched and in which field, with every matched value cut to its
  first three characters; a long line is cut, and `held ID` shows it whole, still masked. A
  match that runs across lines holds every line it touches, and none of them is shown. A
  held line stays held until you release or drop it, whatever a later check would say.
- **The scanner on the laptop:** `betterleaks` on PATH, the pinned build (`betterleaks
  version` says 1.10.1; `sha256sum` matches `.githooks/pre-push`), and `bwrap`. It reads only
  what it is given and has no network inside the sandbox. Every scan ends with a made-up key
  the scanner must find, so a scan that stopped early or reported nothing does not count. If
  either is missing, it is another build, or it fails, no worklog or question line goes (nor
  any skill name) and the send says why. A send with no new lines to check does not need
  the scanner: telemetry and usage numbers, which hold no free text, still go. Skill names in the usage numbers
  go through it too.
- **The scanner's verdict is final for secrets.** Nothing here re-judges it or adds guesses
  of its own; this side checks only customer data. It is a best-effort filter, accepted as
  such on 2026-12-29: Claude's sessions work on tokens but never see their values.
- **Known limits:** the scanner looks for key shapes and named assignments, not prose, so
  these get past it (tested against the pinned build): a password in an ordinary sentence
  ("the password is ..."); a value after a short name it does not know (`DB_PASS=...`); a
  plain bearer token that is not a JWT or a known key shape; `Authorization: Basic ...`; a
  password on a command line (`--password X`, `mysql -pX`, `sshpass -p X`); and a password
  one level down in JSON (`{"password": {"value": X}}`). What it does hold: known key
  shapes, private key blocks, credentials in a URL, `curl -u`/`--user`, JWTs, and named
  assignments such as `password=...`, `API_KEY=...` or `{"auth": ...}`. Claude's sessions work on tokens without seeing their
  values, so such lines should not arise; keep values out of the worklog.
- **Telemetry** goes only where this Lumbergh keeps it: the folder above exists only when Claude's
  telemetry is pointed at this machine's Lumbergh. A machine whose Claude telemetry already goes
  somewhere else is left alone: change nothing in its Claude settings; it simply carries no
  telemetry, and the send says so. What does go loses the email, account and organization ids
  first.
- **Numbers from Claude's own session files:** before each send, `local/lb-session-numbers` reads
  every recently changed file under `~/.claude/projects/` (Claude Code's own session files, which
  hold prompts, replies and tool input) and writes only numbers and fixed names to
  `~/.config/lumbergh/session-numbers/`: tokens, cost worked out from
  `backend/lumbergh/model_prices.json` or marked unknown, tool names (every MCP tool as
  "mcp_tool") and skill names. A skill name goes only if `hold-words.txt` exists and the name
  passes it and the customer-data check, and the send's secret scanner passes it too;
  otherwise it is "held_skill".
  No prompt, reply, other tool input or output, path, repo or branch name is in them. Their
  finished days go along, into a folder of their own, never mixed with real telemetry. It works
  on the desktop too.
- **On the desktop** it lands under `~/lb-logs/<laptop>/` (`worklog/`, `questions/`,
  `claude-telemetry/`, `session-numbers/`), kept apart from the desktop's own logs and out of `~/lb-inbox`, which the
  gripe-reading session can read. A send that did not get an answer
  is sent again as the same batch, and the desktop files it once. The send line says how many
  usage numbers went ("usage numbers: N request(s), N tool use(s), N skill(s) over N day(s)").

## Turning it off

- Laptop: `rm ~/.config/lumbergh/gripe.json`. The megaphone goes with the next page load. Gripes
  that wait stay in `~/.config/lumbergh/gripes/outbox`.
- Desktop, one laptop: `local/lb-gripe-key remove fedora`.
- Desktop, all of it:
  ```bash
  sudo systemctl disable --now sshd && ! systemctl is-enabled --quiet sshd \
    && sudo rm /etc/ssh/sshd_config.d/10-tailscale-only.conf \
    && sudo rm -r /etc/systemd/system/sshd.service.d && sudo systemctl daemon-reload
  ```
  One command on purpose: without the first file SSH would listen everywhere, so it goes only once
  SSH is off for good. Then `local/lb-gripe-key show`, `remove` each, and remove the laptop in the
  Tailscale admin page. On the laptop: `rm ~/.ssh/lb_gripe_ed25519*`.
