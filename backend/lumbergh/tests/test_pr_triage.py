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
        "reviewRequests": {
            "nodes": [
                # A (reviewer, asCodeOwner) pair, or a bare reviewer (asCodeOwner false).
                {"requestedReviewer": r[0], "asCodeOwner": r[1]}
                if isinstance(r, tuple)
                else {"requestedReviewer": r, "asCodeOwner": False}
                for r in parts.get("requests", [])
            ]
        },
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


def run(open_prs, merged=(), commits=(), ships=()):
    return t.triage(
        list(open_prs), list(merged), ME, TEAMS, NOW, commits=list(commits), ships=list(ships)
    )


def commit(oid, headline="a change", *, age_h=2.0, prs=()):
    """A node of the watched branch's history, as the query returns it."""
    return {
        "oid": oid,
        "messageHeadline": headline,
        "committedDate": iso(age_h),
        "url": f"https://github.com/acme/proj/commit/{oid}",
        "associatedPullRequests": {
            "nodes": [{"url": f"https://github.com/acme/proj/pull/{n}"} for n in prs]
        },
    }


def ship(name, oid, *, annotated=True):
    """A ship/* tag ref: annotated tags hide their commit behind a Tag object."""
    return {"name": name, "target": {"target": {"oid": oid}} if annotated else {"oid": oid}}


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
    for n, tag in ((1, "requested"), (2, "team")):
        key, row = where(res, n)
        assert key == "needs"
        assert row["tags"] == [tag]
    assert where(res, 3)[0] == "other"
    assert res["needs"] == 2


def test_a_code_owner_request_is_tagged_apart_from_one_of_me_by_name():
    res = run(
        [
            pr(60, requests=[(MY_TEAM, True)], request_events=[(MY_TEAM, 3)]),
            pr(61, requests=[MY_TEAM], request_events=[(MY_TEAM, 3)]),
            # Asked by name and through the team: by name wins.
            pr(62, requests=[(MY_TEAM, True), USER_ME], request_events=[(USER_ME, 3)]),
            # Code owner, but not my team: not mine.
            pr(63, requests=[(OTHER_TEAM, True)]),
        ]
    )
    assert where(res, 60)[1]["tags"] == ["code owner"]
    assert where(res, 61)[1]["tags"] == ["team"]
    assert where(res, 62)[1]["tags"] == ["requested"]
    assert where(res, 63)[0] == "other"
    # By name first, then code owner, then team.
    assert [r["number"] for r in group(res, "needs")] == [62, 60, 61]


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


def test_a_week_old_open_pr_is_pinned_in_stale_with_its_real_status():
    old_approved = pr(40, age_h=24 * 8, decision="APPROVED")
    old_requested = pr(41, age_h=24 * 9, requests=[USER_ME], request_events=[(USER_ME, 24 * 9)])
    res = run([old_approved, old_requested])
    assert where(res, 40)[1]["tags"] == ["approved"]
    assert where(res, 40)[1]["move"] is False
    assert where(res, 41)[1]["tags"] == ["requested"]
    assert where(res, 41)[1]["move"] is True
    # Oldest first, and only my move counts on the tab.
    assert [r["number"] for r in group(res, "stale")] == [41, 40]
    assert group(res, "needs") == []
    assert res["needs"] == 1


def test_needs_you_orders_by_what_pinned_it_then_longest_waiting():
    res = run(
        [
            pr(50, requests=[USER_ME], request_events=[(USER_ME, 2)]),
            pr(51, requests=[USER_ME], request_events=[(USER_ME, 30)]),
            pr(52, comments=[("pat", 1, "@me")]),
            pr(53, age_h=40, reviews=[(ME, "COMMENTED", 30, "")], commits=[40, 1]),
        ]
    )
    assert [r["number"] for r in group(res, "needs")] == [53, 52, 51, 50]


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


# An old PR you approved, waiting on other required approvers, is not your move.


def test_old_prs_i_approved_are_stale_not_my_move():
    res = run(
        [
            pr(90, age_h=24 * 150, reviews=[(ME, "APPROVED", 24 * 100, "")]),
            pr(91, age_h=24 * 56, reviews=[(ME, "APPROVED", 24 * 50, "")]),
            pr(92, age_h=10, reviews=[(ME, "APPROVED", 5, "")]),
        ]
    )
    assert res["needs"] == 0
    assert [(r["number"], r["tags"], r["move"]) for r in group(res, "stale")] == [
        (90, ["you approved"], False),
        (91, ["you approved"], False),
    ]
    assert group(res, "needs") == []
    assert where(res, 92) == ("author", where(res, 92)[1])  # recent: waiting on others


def test_after_my_approval_only_a_real_signal_makes_it_my_move():
    approved = [(ME, "APPROVED", 24 * 20, "")]
    rerequested = pr(
        94, age_h=24 * 30, reviews=approved, requests=[USER_ME], request_events=[(USER_ME, 2)]
    )
    mentioned = pr(95, age_h=24 * 30, reviews=approved, comments=[("pat", 3, "@me one more look?")])
    new_commits = pr(96, age_h=24 * 30, reviews=approved, commits=[24 * 30, 5])  # approval stands
    old_request = pr(  # the request I answered with my approval
        89, age_h=24 * 30, reviews=approved, requests=[MY_TEAM], request_events=[(MY_TEAM, 24 * 29)]
    )
    res = run([rerequested, mentioned, new_commits, old_request])
    row = where(res, 94)[1]
    assert (row["tags"], row["detail"], row["move"]) == (["back to you"], "re-requested", True)
    assert where(res, 95)[1]["tags"] == ["mentioned"]
    assert where(res, 96)[1]["tags"] == ["you approved"]
    assert where(res, 89)[1]["tags"] == ["you approved"]
    assert res["needs"] == 2


def test_a_dismissed_approval_is_back_with_me():
    res = run(
        [
            pr(
                97,
                age_h=30,
                reviews=[(ME, "APPROVED", 20, ""), (ME, "DISMISSED", 20, "")],
                commits=[30, 6],
            )
        ]
    )
    key, row = where(res, 97)
    assert key == "needs"
    assert row["tags"] == ["back to you"]
    assert row["detail"] == "your approval was dismissed, 1 new commit"


def test_commented_then_silent_and_untouched_old_prs_are_stale_not_my_move():
    commented = pr(98, age_h=24 * 10, reviews=[(ME, "COMMENTED", 24 * 9, "")])
    untouched = pr(99, age_h=24 * 12)
    res = run([commented, untouched])
    assert [(r["number"], r["tags"], r["move"]) for r in group(res, "stale")] == [
        (99, ["no review yet"], False),
        (98, ["waiting on author"], False),
    ]
    assert res["needs"] == 0


def test_a_recent_draft_that_asks_for_me_is_in_needs_you():
    res = run([pr(88, draft=True, requests=[USER_ME])])
    assert where(res, 88)[0] == "needs"


def test_my_own_pr_waits_for_others_and_is_not_my_move():
    res = run(
        [
            pr(200, author=ME, requests=[MY_TEAM], request_events=[(MY_TEAM, 1)]),
            # I answered a thread on it (GitHub calls that a review of mine) and pushed.
            pr(
                201,
                author=ME,
                age_h=20,
                reviews=[("sam", "COMMENTED", 9, ""), (ME, "COMMENTED", 8, "")],
                threads=[(True, [("sam", 9), (ME, 8)])],
                commits=[20, 2],
            ),
            pr(202, author=ME, age_h=10, reviews=[("sam", "CHANGES_REQUESTED", 5, "")]),
            pr(203, author=ME, age_h=9, reviews=[("sam", "APPROVED", 5, "")]),
            pr(204, author=ME, comments=[("sam", 1, f"@{ME} which one?")]),
            pr(205, author=ME, decision="APPROVED", reviews=[("sam", "APPROVED", 1, "")]),
            pr(206, author=ME, age_h=24 * 9, requests=[MY_TEAM]),
            pr(207, author=ME, draft=True, requests=[MY_TEAM]),
        ]
    )
    assert [(r["number"], r["tags"]) for r in group(res, "mine")] == [
        (201, ["commented"]),
        (202, ["changes requested"]),
        (203, ["1 approval"]),
        (200, ["no review yet"]),
    ]
    assert where(res, 204)[0] == "needs"  # somebody asked me something
    assert where(res, 204)[1]["tags"] == ["mentioned"]
    assert (where(res, 205)[0], where(res, 205)[1]["tags"]) == ("approved", ["approved", "yours"])
    key, old = where(res, 206)
    assert (key, old["tags"], old["move"]) == ("stale", ["no review yet"], False)
    assert res["needs"] == 1
    assert res["drafts_hidden"] == 1


def test_a_later_comment_does_not_take_back_a_reviewers_verdict():
    said = [("sam", "CHANGES_REQUESTED", 5, ""), ("sam", "COMMENTED", 4, "")]
    assert where(run([pr(210, author=ME, reviews=said)]), 210)[1]["tags"] == ["changes requested"]
    said.append(("sam", "APPROVED", 1, ""))
    assert where(run([pr(210, author=ME, reviews=said)]), 210)[1]["tags"] == ["1 approval"]


def test_pushed_commits_join_the_merged_group_folded_by_linear_key():
    commits = [
        commit("a" * 40, "QUA-320 teach the categorizer", age_h=1),
        commit("b" * 40, "QUA-320 weekly category checks", age_h=2),
        commit("c" * 40, "alerts push when the whole sync fails", age_h=3),
    ]
    rows = group(run([], commits=commits), "merged")
    assert [(r["kind"], r["label"], r["commits"], r["title"]) for r in rows] == [
        ("push", "QUA-320", 2, "QUA-320 teach the categorizer"),
        ("push", "c" * 7, 1, "alerts push when the whole sync fails"),
    ]
    # The fold speaks as its newest commit: its time, its link.
    assert rows[0]["mergedAt"] == iso(1)
    assert rows[0]["url"].endswith("a" * 40)


def test_ship_tags_fold_their_commits_into_one_row_per_tag():
    commits = [
        commit("a" * 40, "fix(review): the receipt and the cap", age_h=1),
        commit("b" * 40, "feat(review): reviews in the session dialogs", age_h=2),
        commit("c" * 40, "docs: the neon reviewer is renamed", age_h=3),
    ]
    # GitHub gives the name bare under the asked prefix; an unannotated tag has no Tag shell.
    ships = [ship("2027-01-01-2", "a" * 40), ship("ship/2027-01-01-1", "c" * 40, annotated=False)]
    rows = group(run([], commits=commits, ships=ships), "merged")
    assert [(r["label"], r["commits"], r["title"]) for r in rows] == [
        ("ship/2027-01-01-2", 2, "fix(review): the receipt and the cap"),
        ("ship/2027-01-01-1", 1, "docs: the neon reviewer is renamed"),
    ]


def test_a_merged_prs_commits_show_only_inside_its_row():
    merged_mine = pr(31, merged_h=3, reviews=[(ME, "APPROVED", 5, "")])
    merged_other = pr(33, merged_h=2)
    commits = [
        commit("a" * 40, "QUA-9 straight to main", age_h=1),
        commit("b" * 40, "the squash of PR 33", age_h=2, prs=[33]),
        commit("c" * 40, "came in with a PR the tab does not show", age_h=2.5, prs=[99]),
    ]
    rows = group(run([], [merged_mine, merged_other], commits=commits), "merged")
    # The one you were involved in still leads; pushes and the rest follow newest first;
    # PR 33's own commit makes no row, and one of an unshown PR still shows.
    assert [(r["kind"], r["label"] if r["kind"] == "push" else r["number"]) for r in rows] == [
        ("pr", 31),
        ("push", "QUA-9"),
        ("pr", 33),
        ("push", "c" * 7),
    ]


def test_an_open_prs_commits_make_no_push_row():
    # The primary checkout may sit on a feature branch: its commits belong to the open
    # PR, not to "what did we just ship" - hidden drafts included.
    commits = [
        commit("a" * 40, "work on the open PR", age_h=1, prs=[7]),
        commit("d" * 40, "draft work", age_h=1.5, prs=[8]),
        commit("b" * 40, "a real push", age_h=2),
    ]
    rows = group(run([pr(7), pr(8, draft=True)], commits=commits), "merged")
    assert [(r["kind"], r["label"]) for r in rows] == [("push", "b" * 7)]


def test_pushed_commits_outside_the_window_drop_off():
    commits = [commit("a" * 40, "fresh", age_h=1), commit("b" * 40, "stale", age_h=13)]
    rows = group(run([], commits=commits), "merged")
    assert [r["title"] for r in rows] == ["fresh"]


def test_standards_that_read_like_keys_are_not_tickets():
    commits = [
        commit("a" * 40, "parse UTF-8 names in SHA-256 digests", age_h=1),
        commit("b" * 40, "more UTF-8 work", age_h=2),
        commit("c" * 40, "teach non-UTF-8 QUA-7 paths", age_h=3),
    ]
    rows = group(run([], commits=commits), "merged")
    # UTF-8 and SHA-256 fold nothing together; a real key later in the headline still counts.
    assert [(r["label"], r["commits"]) for r in rows] == [
        ("a" * 7, 1),
        ("b" * 7, 1),
        ("QUA-7", 1),
    ]


def test_two_ship_tags_on_one_commit_keep_the_newest():
    commits = [commit("a" * 40, "the bundle", age_h=1)]
    # Newest first, as TAG_COMMIT_DATE DESC returns them.
    ships = [ship("2027-01-01-2", "a" * 40), ship("2027-01-01-1", "a" * 40)]
    rows = group(run([], commits=commits, ships=ships), "merged")
    assert [r["label"] for r in rows] == ["ship/2027-01-01-2"]


def test_a_ship_tag_on_a_merged_prs_commit_still_opens_its_segment():
    merged = pr(33, merged_h=2)
    commits = [
        commit("a" * 40, "the squash of PR 33", age_h=2, prs=[33]),
        commit("b" * 40, "an older push under the same ship", age_h=3),
    ]
    ships = [ship("2027-01-01-1", "a" * 40)]
    rows = group(run([], [merged], commits=commits, ships=ships), "merged")
    # The tagged commit shows only inside PR 33's row, but its tag still folds the rest.
    assert [(r["kind"], r["label"] if r["kind"] == "push" else r["number"]) for r in rows] == [
        ("pr", 33),
        ("push", "ship/2027-01-01-1"),
    ]
    assert rows[1]["commits"] == 1
    assert rows[1]["title"] == "an older push under the same ship"


def test_a_push_row_never_counts_as_a_move_or_a_reviewable_pr():
    rows = group(run([], commits=[commit("a" * 40)]), "merged")
    assert rows[0]["number"] is None
    assert rows[0]["move"] is False
    assert rows[0]["mergedAt"] is not None
    res = run([], commits=[commit("a" * 40)])
    assert res["needs"] == 0
