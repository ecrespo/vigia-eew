"""The v1.0.0 cut, as something a gate can read (T-138).

The plan is explicit that the condition for cutting is **not** "every phase
done" but a list of ten statements. A list of ten statements that only a human
compares against reality is a list that drifts, and the drift shows up after
the tag rather than before it.

So the cut is checked here: the version the package declares, the version the
changelog announces, the ten conditions, and every task either done or
explicitly out of scope with a reason.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PLAN = REPO_ROOT / "docs" / "v1" / "06-IMPLEMENTATION-PLAN.md"
TASKS = REPO_ROOT / "docs" / "v1" / "07-TASKS.md"
CHANGELOG = REPO_ROOT / "CHANGELOG.md"

#: The two tasks that are not `[x]`, and the words that have to appear in each
#: one's entry for the deferral to count as a decision rather than an omission.
#:
#: T-132 is out of the cut by decision D-1: GNOME under Wayland advertises no
#: protocol any client could use to keep the always-on-top promise, so
#: REQ-ALE-004 became a `[SHOULD]` and its implementation task went with it.
#:
#: T-138 is the publication itself. Everything the repository controls is done
#: -- version, changelog, the ten conditions, artifacts built and run -- and
#: what is left happens on a tag push, which is somebody's decision to make and
#: not a commit's.
DEFERRED: dict[str, tuple[str, ...]] = {
    "T-132": ("fuera del corte", "D-1"),
    "T-138": ("pendiente", "tag"),
}


def _declared_version() -> str:
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"])


def _released_sections() -> list[str]:
    """The versions the changelog announces, newest first."""
    return re.findall(r"^## \[(\d+\.\d+\.\d+)\]", CHANGELOG.read_text(encoding="utf-8"), re.M)


def test_the_package_and_the_changelog_agree_on_the_version() -> None:
    """A release whose notes describe a different number is a release nobody can cite."""
    assert _released_sections()[0] == _declared_version()


def test_the_release_carries_a_date() -> None:
    version = _declared_version()
    text = CHANGELOG.read_text(encoding="utf-8")

    assert re.search(rf"^## \[{re.escape(version)}\] - \d{{4}}-\d{{2}}-\d{{2}}", text, re.M)


def test_nothing_is_left_sitting_in_the_unreleased_section() -> None:
    """Whatever is in it at the cut ships without being announced.

    The heading stays -- the next change lands under it -- but it has to be
    empty when the tag is made.
    """
    text = CHANGELOG.read_text(encoding="utf-8")
    unreleased = text.split("## [Sin publicar]", 1)[1].split("## [", 1)[0]

    assert unreleased.strip() == "", f"unreleased entries at the cut: {unreleased.strip()[:200]}"


def test_the_ten_cut_conditions_are_met() -> None:
    """The list the plan says is *the* condition, not "every phase done"."""
    rows = [
        line
        for line in PLAN.read_text(encoding="utf-8").splitlines()
        if re.match(r"^\| \d+ \|", line)
    ]

    assert len(rows) == 10, f"the cut list has {len(rows)} conditions, not 10"
    unmet = [row for row in rows if "✅" not in row]
    assert unmet == [], f"{len(unmet)} cut conditions are not met"


def test_every_task_is_done_or_declared_out_of_the_cut() -> None:
    """A task nobody marked is indistinguishable from a task nobody did."""
    text = TASKS.read_text(encoding="utf-8")
    pending = re.findall(r"^### \[([ ~!])\] (T-\d+)", text, re.M)

    unfinished = {task for state, task in pending if state != "~"}
    assert unfinished == set(), f"tasks neither done nor deferred: {sorted(unfinished)}"

    deferred = {task for state, task in pending if state == "~"}
    expected = set(DEFERRED)
    assert deferred == expected, f"unexpected deferrals: {sorted(deferred ^ expected)}"


def test_each_deferral_says_why() -> None:
    """Deferring is a decision, and a decision with no reason is an omission."""
    text = TASKS.read_text(encoding="utf-8")
    for task, words in DEFERRED.items():
        section = text.split(f"### [~] {task}", 1)[1].split("### ", 1)[0]
        for word in words:
            assert word in section, f"{task} does not say {word!r}"


def test_the_task_count_still_matches_what_the_plan_promised() -> None:
    """49 tasks were planned; the register has to account for all of them."""
    text = TASKS.read_text(encoding="utf-8")
    declared = re.search(r"\*\*(\d+) tareas\*\*", text)
    assert declared is not None

    listed = re.findall(r"^### \[[x ~!]\]", text, re.M)
    assert len(listed) == int(declared.group(1))


# --- The v1.1.0 cut (T-182) ---------------------------------------------------------
#
# The same idea, for the next kit: what the cut claims is read by a gate. The
# v1.1 plan's condition is a table rather than a numbered list, so what is
# checked is what a repository can know -- the version, the notes, the options
# a user is told about, and every task accounted for.

V11_TASKS = REPO_ROOT / "docs" / "v1.1" / "07-TASKS.md"

#: The v1.1 tasks that are not `[x]`. None: v1.1.0 was tagged and published on
#: 2026-11-17. What was never looked at on a screen did not stop being owed
#: when the release went out, so T-182 has to keep saying so -- see
#: `test_the_cut_still_says_what_nobody_has_seen`.
V11_OPEN: dict[str, tuple[str, ...]] = {}


def test_the_package_declares_the_v1_1_0_cut() -> None:
    assert _declared_version() == "1.1.1"
    assert _released_sections()[:3] == ["1.1.1", "1.1.0", "1.0.0"]


def test_the_lock_file_agrees_with_the_package() -> None:
    """A lock that still says the old number is a build that ships it."""
    lock = (REPO_ROOT / "uv.lock").read_text(encoding="utf-8")
    block = lock.split('name = "vigia-eew"', 1)[1].split("\n", 2)[1]

    assert block == f'version = "{_declared_version()}"'


def test_the_notes_of_the_release_name_what_it_ships() -> None:
    text = CHANGELOG.read_text(encoding="utf-8")
    notes = text.split("## [1.1.0]", 1)[1].split("## [1.0.0]", 1)[0]

    for word in ("--history", "--backfill", "CSV", "GeoJSON", "drill", "shaking", "--tui"):
        assert word in notes, f"the 1.1.0 notes do not mention {word}"


def test_the_options_the_release_adds_are_offered_and_documented() -> None:
    """`vigia-eew --help` lists them, and so does the README a user reads."""
    from vigia_eew.cli import _build_parser

    offered = _build_parser().format_help()
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    for option in ("--history", "--backfill"):
        assert option in offered
        assert option in readme
    assert "[drill]" in readme


def test_every_v1_1_task_is_done_or_openly_owed() -> None:
    text = V11_TASKS.read_text(encoding="utf-8")
    states = dict(
        (task, state) for state, task in re.findall(r"^### \[([x ~!])\].*?(T-\d+)", text, re.M)
    )

    assert len(states) == 31, f"the kit planned 31 tasks; the register lists {len(states)}"
    assert {task for task, state in states.items() if state != "x"} == set(V11_OPEN)
    for task, words in V11_OPEN.items():
        section = text.split(f"{task} ·", 1)[1].split("\n### ", 1)[0]
        for word in words:
            assert word in section, f"{task} does not say {word!r}"


def test_the_cut_still_says_what_nobody_has_seen() -> None:
    """Published is not the same as observed, and the register keeps the two apart."""
    text = V11_TASKS.read_text(encoding="utf-8")
    section = text.split("T-182 ·", 1)[1].split("\n### ", 1)[0]

    assert "Published" in section
    assert "Still not seen on a screen" in section


def test_every_image_the_readme_shows_is_in_the_repository() -> None:
    """GitHub renders a missing image as a broken icon, on the project's front page."""
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    shown = re.findall(r"!\[[^\]]*\]\(([^)\s]+)", readme)

    assert shown, "the README shows no image"
    for path in shown:
        assert not path.startswith("http"), f"{path} is not served from this repository"
        assert (REPO_ROOT / path).is_file(), f"README.md shows {path}, which is not there"
