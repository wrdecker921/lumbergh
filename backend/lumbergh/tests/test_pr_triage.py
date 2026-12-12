"""The PRs tab's groups, on made-up data in GitHub's GraphQL shape (lumbergh.pr_triage)."""

from datetime import UTC, datetime, timedelta

from lumbergh import pr_triage as t

NOW = datetime(2026, 12, 12, 16, 0, tzinfo=UTC)
ME = "me"
TEAMS = {"data-eng", "data eng", "acme/data-eng"}


def iso(hours_ago: float) -> str:
    return (NOW - timedelta(hours=hours_ago)).isoformat().replace("+00:00", "Z")


def pr(number, *, author="pat", age_h=2, draft=False, decision="REVIEW_REQUIRED", **parts):
    """A PR node. parts: requests, request_events, reviews, comments, threads, commits,
    body, ci, merged_h."""
    commits = parts.get("commits", [age_h])
    return {
        "number": number,
        "title": f"PR {number}",
        "url": f"https://github.com/acme/proj/pull/{number}",
        "isDraft": draft,
        "createdAt": iso(age_h),
        "updatedAt": iso(0.5),
        "mergedAt": iso(parts["merged_h"]) if "merged_h" in parts else None,
        "additions": 10,
        "deletions": 2,
        "reviewDecision": decision,
        "headRefName": f"b{number}",
        "body": parts.get("body", ""),
        "author": {"login": author},
        "reviewRequests": {"nodes": [{"requestedReviewer": r} for r in parts.get("requests", [])]},
        "reviews": {
            "nodes": [
                {"author": {"login": who}, "state": st, "submittedAt": iso(h), "body": b}
                for who, st, h, b in parts.get("reviews", [])
            ]
        },
        "comments": {
            "nodes": [
                {"author": {"login": who}, "createdAt": iso(h), "body": b}
                for who, h, b in parts.get("comments", [])
            ]
        },
        "reviewThreads": {
            "nodes": [
                {
                    "isResolved": resolved,
                    "comments": {
                        "nodes": [
                            {"author": {"login": who}, "createdAt": iso(h), "body": "x"}
                            for who, h in thread
                        ]
                    },
                }
                for resolved, thread in parts.get("threads", [])
            ]
        },
        "commits": {
            "nodes": [
                {
                    "commit": {
                        "committedDate": iso(h),
                        "statusCheckRollup": {"state": parts.get("ci", "SUCCESS")},
                    }
                }
                for h in commits
            ]
        },
        "timelineItems": {
            "nodes": [
                {"createdAt": iso(h), "requestedReviewer": r}
                for r, h in parts.get("request_events", [])
            ]
        },
    }


USER_ME = {"__typename": "User", "login": ME}
MY_TEAM = {"__typename": "Team", "slug": "data-eng", "name": "Data Eng"}
OTHER_TEAM = {"__typename": "Team", "slug": "platform", "name": "Platform"}


def run(open_prs, merged=()):
    return t.triage(list(open_prs), list(merged), ME, TEAMS, NOW)


def group(result, key):
    return next(g for g in result["groups"] if g["key"] == key)["rows"]


def where(result, number):
    found = [(g["key"], r) for g in result["groups"] for r in g["rows"] if r["number"] == number]
    assert len(found) == 1, f"#{number} appears {len(found)} times"
    return found[0]


def test_a_request_of_me_or_my_team_needs_me_with_one_tag():
    res = run(
        [
            pr(1, requests=[USER_ME], request_events=[(USER_ME, 5)]),
            pr(2, requests=[MY_TEAM], request_events=[(MY_TEAM, 3)]),
            pr(3, requests=[OTHER_TEAM]),
        ]
    )
    for n in (1, 2):
        key, row = where(res, n)
        assert key == "needs"
        assert row["tags"] == ["requested"]
    assert where(res, 3)[0] == "other"
    assert res["needs"] == 2


def test_a_mention_counts_until_i_answer_it():
    unanswered = pr(4, comments=[("pat", 3, "@me can you look at the rollout?")])
    answered = pr(5, comments=[("pat", 3, "@me thoughts?"), (ME, 2, "looks fine")])
    team = pr(6, body="cc @acme/data-eng")
    not_me = pr(7, comments=[("pat", 3, "@meadow see this, mail me@acme.com")])
    res = run([unanswered, answered, team, not_me])
    assert where(res, 4)[1]["tags"] == ["mentioned"]
    assert where(res, 5)[0] == "other"
    assert where(res, 6)[1]["tags"] == ["mentioned"]
    assert where(res, 7)[0] == "other"


def test_a_mention_in_a_review_comment_counts():
    res = run(
        [pr(8, threads=[(False, [("pat", 4)])], reviews=[("kim", "COMMENTED", 4, "@ME please")])]
    )
    assert where(res, 8)[1]["tags"] == ["mentioned"]


def test_the_ball_comes_back_by_commits_resolved_threads_or_a_re_request():
    reviewed = [(ME, "CHANGES_REQUESTED", 10, "")]
    by_commits = pr(10, age_h=20, reviews=reviewed, commits=[20, 5, 4])
    by_threads = pr(
        11,
        age_h=20,
        reviews=reviewed,
        commits=[20],
        threads=[(True, [(ME, 10)]), (True, [(ME, 10)]), (True, [(ME, 10)])],
    )
    by_reply = pr(
        12, age_h=20, reviews=reviewed, commits=[20], threads=[(False, [(ME, 10), ("pat", 2)])]
    )
    by_rerequest = pr(
        13,
        age_h=20,
        reviews=reviewed,
        commits=[20],
        requests=[USER_ME],
        request_events=[(USER_ME, 1)],
    )
    waiting = pr(14, age_h=20, reviews=reviewed, commits=[20], threads=[(False, [(ME, 10)])])
    res = run([by_commits, by_threads, by_reply, by_rerequest, waiting])
    assert where(res, 10)[1]["detail"] == "2 new commits"
    assert where(res, 11)[1]["detail"] == "3/3 threads resolved"
    assert where(res, 12)[1]["detail"] == "1 reply"
    assert where(res, 13)[1]["detail"] == "re-requested"
    for n in (10, 11, 12, 13):
        assert where(res, n)[1]["tags"] == ["back to you"], n
    key, row = where(res, 14)
    assert key == "author"
    assert row["tags"] == ["you asked for changes"]


def test_drafts_show_only_when_they_ask_for_me():
    res = run(
        [
            pr(20, draft=True),
            pr(21, draft=True, requests=[MY_TEAM]),
            pr(22, draft=True, body="@me early look?"),
            pr(23, draft=True, age_h=24 * 30),  # an old draft is not pinned
        ]
    )
    assert where(res, 21)[0] == "needs"
    assert where(res, 22)[0] == "needs"
    assert res["drafts_hidden"] == 2
    assert all(r["number"] not in (20, 23) for g in res["groups"] for r in g["rows"])


def test_approved_open_and_merged_are_told_apart_and_old_merges_drop_off():
    approved = pr(30, decision="APPROVED")
    merged_mine = pr(31, decision="APPROVED", merged_h=3, reviews=[(ME, "APPROVED", 5, "")])
    merged_old = pr(32, decision="APPROVED", merged_h=13, reviews=[(ME, "APPROVED", 20, "")])
    merged_not_mine = pr(33, decision="APPROVED", merged_h=2)
    res = run([approved], [merged_mine, merged_old, merged_not_mine])
    assert where(res, 30)[0] == "approved"
    # Every merge of the last 12 hours, mine marked and first; older ones drop off.
    assert [(r["number"], r["tags"]) for r in group(res, "merged")] == [
        (31, ["merged", "you"]),
        (33, ["merged"]),
    ]


def test_a_week_old_open_pr_is_pinned_whatever_else_it_is():
    old_approved = pr(40, age_h=24 * 8, decision="APPROVED")
    old_requested = pr(41, age_h=24 * 9, requests=[USER_ME], request_events=[(USER_ME, 24 * 9)])
    res = run([old_approved, old_requested])
    assert where(res, 40)[1]["tags"] == ["7d+"]
    assert where(res, 41)[1]["tags"] == ["7d+", "requested"]
    # Oldest first among the pinned.
    assert [r["number"] for r in group(res, "needs")] == [41, 40]


def test_needs_you_orders_by_what_pinned_it_then_longest_waiting():
    res = run(
        [
            pr(50, requests=[USER_ME], request_events=[(USER_ME, 2)]),
            pr(51, requests=[USER_ME], request_events=[(USER_ME, 30)]),
            pr(52, comments=[("pat", 1, "@me")]),
            pr(53, age_h=40, reviews=[(ME, "COMMENTED", 30, "")], commits=[40, 1]),
            pr(54, age_h=24 * 8),
        ]
    )
    assert [r["number"] for r in group(res, "needs")] == [54, 53, 52, 51, 50]


def test_other_groups_are_oldest_first_and_merged_newest_first():
    res = run(
        [pr(60, age_h=5), pr(61, age_h=50), pr(62, age_h=20)],
        [
            pr(63, merged_h=1, author=ME),
            pr(64, merged_h=6, author=ME),
        ],
    )
    assert [r["number"] for r in group(res, "other")] == [61, 62, 60]
    assert [r["number"] for r in group(res, "merged")] == [63, 64]  # both mine: newest first


def test_each_row_carries_its_ci_state():
    res = run([pr(70, ci="FAILURE"), pr(71, ci="PENDING"), pr(72, ci="SUCCESS")])
    assert [where(res, n)[1]["ci"] for n in (70, 71, 72)] == ["failing", "running", "passing"]


def test_my_approval_waiting_on_other_reviewers_is_with_others_not_me():
    res = run([pr(80, reviews=[(ME, "APPROVED", 3, "")])])
    key, row = where(res, 80)
    assert key == "author"
    assert row["tags"] == ["you approved"]
