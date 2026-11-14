#!/usr/bin/env bash
# Persistent home-server supervisor — PER-HOST TEMPLATE.
# Install as ~/.config/lumbergh/ensure_services.sh and trim the heal lines
# to what this machine actually runs (the loop below ships with only
# Lumbergh; the desktop adds two more services, see the comments).
#
# A Windows Task Scheduler task starts it every 3 min through a hidden-vbs
# wrapper (wscript "...vbs" with Run ..., 0, False); flock guarantees exactly
# ONE instance runs. It loops forever in the foreground so its wsl.exe stays
# alive and keeps the WSL VM up, and every 30s restarts any app that is down.
exec 9>/tmp/home_supervisor.lock
flock -n 9 || exit 0   # another supervisor already holds the lock -> quit

heal() {  # $1 = port, $2 = launcher, $3 = optional health path (for subpath apps)
  curl -sf -o /dev/null --max-time 4 "http://localhost:$1$3" 2>/dev/null && return 0
  setsid nohup bash "$2" </dev/null >/dev/null 2>&1 &
}
start_remote_control() {  # the Claude app's door into this box; no port, so check the process
  # -fx = whole command line, exactly: a process merely *mentioning* the
  # phrase (an lb-send relaying instructions about it) must not count.
  # OPT-IN per host: this file (first line = cwd for new remote sessions)
  # is the switch. Absent -> this machine never starts remote control
  # (work laptop: account has it disabled, and the box shouldn't be
  # phone-reachable anyway). Desktop opts in with ~/projects.
  [ -r "$HOME/.config/lumbergh/remote-control-dir" ] || return 0
  local rc_dir
  rc_dir="$(head -n1 "$HOME/.config/lumbergh/remote-control-dir")"
  pgrep -fx 'claude remote[-]control' >/dev/null 2>&1 && return 0
  tmux has-session -t '=remote-control' 2>/dev/null \
    || tmux new-session -d -s remote-control -c "$rc_dir"
  # Typed into the shell so the window survives claude exiting.
  tmux send-keys -t '=remote-control:' 'claude remote-control' Enter
}
# BOOT-ONLY, deliberately outside the heal loop: a reboot brings remote
# control back, but exiting it on purpose keeps the box unreachable from
# the Claude app until the next boot (or a manual start).
start_remote_control

while true; do
  heal 8420 "$HOME/.config/lumbergh/autostart.sh"   # Lumbergh (every host)
  # --- per-host services below; the desktop also runs: ---
  # heal 8501 "$HOME/deploy/kricanovo/scripts/run_dashboard.sh" "/kricanovo/_stcore/health"  # Treasury (Kričanovo)
  # heal 8321 "$HOME/projects/chapparal/scripts/run_digest.sh"                               # Digest
  sleep 30
done
