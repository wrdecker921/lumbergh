"""File one issue in Linear: only ever when Billy presses "Send to Linear".

The key is his own, saved by him at ``KEY_FILE`` and limited to creating issues. It is read
for each call and goes into that call's header, nowhere else: not into a log, an error, an
answer of this API, or the dev data copy (local/dev-backend leaves the file out). Title and
description are untrusted text and only ever travel as GraphQL variables.
"""

import re
import stat
from pathlib import Path

import httpx

URL = "https://api.linear.app/graphql"
KEY_FILE = Path.home() / ".config" / "lumbergh" / "linear-api-key"
ISSUE_URL = re.compile(r"https://linear\.app/[\w./-]+")
TIMEOUT = 20.0
_CREATE = (
    "mutation($input: IssueCreateInput!) {"
    " issueCreate(input: $input) { success issue { identifier url } } }"
)
_FIND = "query($id: String!) { issue(id: $id) { identifier url } }"


# Linear's refusal when an issue with our id is there already.
_TAKEN = re.compile(r"already (exists|in use|taken)|duplicate|must be unique", re.IGNORECASE)


class LinearError(Exception):
    """Why it was not filed, safe to show."""


def key_problem() -> str | None:
    """What is missing before anything can be sent, or None. Never anything of the key."""
    try:
        _key()
    except LinearError as e:
        return str(e)
    return None


def _key() -> str:
    try:
        mode = KEY_FILE.stat().st_mode
        key = KEY_FILE.read_text().strip()
    except (OSError, ValueError):
        raise LinearError("the Linear key is not set up yet") from None
    if stat.S_IMODE(mode) & 0o077:
        raise LinearError(
            "other users can read the Linear key: chmod 600 ~/.config/lumbergh/linear-api-key"
        )
    if not re.fullmatch(r"[\x21-\x7e]{8,500}", key):
        raise LinearError("the Linear key file does not hold a single key")
    return key


def _call(query: str, variables: dict) -> dict:
    """One call's ``data``. Anything else is a LinearError without a trace of the key."""
    key = _key()
    try:
        r = httpx.post(
            URL,
            json={"query": query, "variables": variables},
            headers={"Authorization": key},
            timeout=TIMEOUT,
            follow_redirects=False,
        )
    except (httpx.ConnectError, httpx.ConnectTimeout):
        raise LinearError("could not reach Linear") from None
    except httpx.HTTPError:
        raise LinearError("Linear did not answer in time") from None
    try:
        answer = r.json()
    except ValueError:
        answer = None
    answer = answer if isinstance(answer, dict) else {}
    errors = answer.get("errors")
    data = answer.get("data")
    made = data.get("issueCreate") if isinstance(data, dict) else None
    if isinstance(made, dict) and made.get("success") is True:
        return answer["data"]  # filed, even if the key may not read the issue back
    if r.status_code in (401, 403) and not errors:
        raise LinearError("Linear refused the key")
    if r.status_code == 429:
        raise LinearError("Linear asks to slow down; try again in a while")
    if errors or r.status_code != 200 or not isinstance(answer.get("data"), dict):
        why = _said(errors, key) if errors else f"it answered {r.status_code}"
        raise LinearError(f"Linear said no: {why}")
    return answer["data"]


def _said(errors: object, key: str) -> str:
    first = errors[0] if isinstance(errors, list) and errors else {}
    first = first if isinstance(first, dict) else {}
    more = first.get("extensions")
    more = more if isinstance(more, dict) else {}
    text = str(more.get("userPresentableMessage") or first.get("message") or "no reason given")
    text = "".join(c for c in " ".join(text.split()) if c.isprintable())
    return text.replace(key, "(key)")[:300]


def _issue(found: object) -> tuple[str | None, str | None]:
    """(QUA-1, its link), each only if it looks like one."""
    found = found if isinstance(found, dict) else {}
    number, url = str(found.get("identifier") or ""), str(found.get("url") or "")
    return (
        number if re.fullmatch(r"[A-Z0-9]{1,10}-\d{1,7}", number) else None,
        url if ISSUE_URL.fullmatch(url) else None,
    )


def create(
    where: dict, uuid: str, title: str, description: str, *, retry: bool
) -> tuple[str | None, str | None]:
    """File the issue and return its number and link. ``uuid`` is the issue's own id, chosen
    by us and kept between tries, so Linear cannot file the same gripe twice. ``retry``: there
    was an earlier try, so on a refusal look whether that one went through after all."""
    wanted = {
        "id": uuid,
        "teamId": where["team_id"],
        "title": title,
        "description": description,
    }
    for ours, theirs in (("project_id", "projectId"), ("state_id", "stateId")):
        if where.get(ours):
            wanted[theirs] = where[ours]
    try:
        made = _call(_CREATE, {"input": wanted}).get("issueCreate")
    except LinearError as refused:
        if not retry:
            raise
        try:
            there = _issue(_call(_FIND, {"id": uuid}).get("issue"))
        except LinearError:
            there = (None, None)  # the key may be allowed to create issues only
        if not there[0] and not _TAKEN.search(str(refused)):
            raise refused from None
        return there  # without a number when all we know is that our own id is taken
    if not isinstance(made, dict) or made.get("success") is not True:
        raise LinearError("Linear did not file it and gave no reason")
    return _issue(made.get("issue"))
