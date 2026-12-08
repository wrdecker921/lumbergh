"""The suite never touches the developer's own Lumbergh data or tmux server.

Both leaked before: a fork test stored a session called fork3 (workdir in pytest's
tmp) in the real sessions.json, so it showed on the live dashboard as an inactive
session; and the tmux integration tests made their lbtest-* sessions on the user's
own tmux server, where the live backend's monitor picked them up and kept a
session_data file for each.
"""

import os
import subprocess
from pathlib import Path

from lumbergh import constants, db_utils


def test_lumbergh_data_lives_in_a_throwaway_folder():
    real = Path.home() / ".config" / "lumbergh"
    assert real != constants.CONFIG_DIR
    assert real not in Path(db_utils.get_sessions_db().storage._handle.name).parents


def test_tmux_commands_reach_a_private_server():
    assert "TMUX" not in os.environ
    socket = subprocess.run(
        [constants.TMUX_CMD, "display-message", "-p", "#{socket_path}"],
        capture_output=True,
        text=True,
    )
    # With no server running there is nothing to print; either way the socket the
    # client would use must be under the suite's own TMUX_TMPDIR.
    assert "lumbergh-suite-" in os.environ["TMUX_TMPDIR"]
    if socket.returncode == 0:
        assert socket.stdout.startswith(os.environ["TMUX_TMPDIR"])
