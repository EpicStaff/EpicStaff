"""What the github search tool returns from a cloned repo, and how a failed clone ends.

A script named `git`, first on PATH, stands in for git: it fills the clone folder from
a local one, so the tool runs a real subprocess with its real environment and timeout.
"""

import os
import subprocess
import tempfile

import pytest

from conftest import load_tool

# A public address literal: the tool's address checks pass without a DNS lookup.
REPO_URL = "https://93.184.216.34/org/repo"


@pytest.fixture
def clones_dir(tmp_path, monkeypatch):
    """Where the tool makes its temp folders."""
    folder = tmp_path / "clones"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


@pytest.fixture
def install_git(tmp_path, monkeypatch):
    def install(script: str) -> None:
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        git = bin_dir / "git"
        # The clone folder is git clone's last argument.
        git.write_text(f'#!/bin/bash\nclone_dir="${{@: -1}}"\n{script}\n')
        git.chmod(0o755)
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

    return install


@pytest.fixture
def repo(tmp_path, install_git):
    """The folder the fake git clones."""
    folder = tmp_path / "repo"
    folder.mkdir()
    install_git(f'cp -a "{folder}/." "$clone_dir"')
    return folder


def _search(**arguments) -> str:
    return load_tool("crewai_github_search_tool").main(
        search_query="needle", repo_path_or_url=REPO_URL, **arguments
    )


def test_matches_are_the_repos_own_files_with_paths_inside_the_repo(repo, tmp_path, clones_dir):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("needle outside the repo\n")
    (repo / ".git").mkdir()
    (repo / ".git" / "config").write_text("needle in git metadata\n")
    (repo / "linked.txt").symlink_to(outside / "secret.txt")
    (repo / "linked_folder").symlink_to(outside)
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("first\n  a Needle here  \n")

    assert _search() == "src/app.py (line 2): a Needle here"
    assert list(clones_dir.iterdir()) == []


@pytest.mark.parametrize(("line_count", "has_note"), [(100, False), (101, True)])
def test_at_most_100_matches_are_returned_and_the_cut_is_announced(repo, clones_dir, line_count, has_note):
    (repo / "many.txt").write_text("needle\n" * line_count)

    lines = _search().split("\n")

    assert lines[:100] == [f"many.txt (line {number}): needle" for number in range(1, 101)]
    assert len(lines) == 100 + has_note
    if has_note:
        assert "first 100 matches" in lines[100]


def test_a_long_line_is_cut_at_300_characters(repo, clones_dir):
    (repo / "long.txt").write_text("needle" + "x" * 400)

    assert _search() == "long.txt (line 1): needle" + "x" * 294


def test_git_is_told_not_to_ask_for_credentials(install_git, clones_dir):
    install_git('echo "needle prompt=$GIT_TERMINAL_PROMPT" > "$clone_dir/out.txt"')

    assert _search() == "out.txt (line 1): needle prompt=0"


def test_a_clone_that_hangs_is_stopped_and_reported(install_git, clones_dir, monkeypatch):
    install_git("exec sleep 30")
    tool = load_tool("crewai_github_search_tool")
    monkeypatch.setattr(tool, "CLONE_TIMEOUT_SECONDS", 0.2)

    result = tool.main(search_query="needle", repo_path_or_url=REPO_URL)

    assert result.startswith("Error cloning repo") and "longer than" in result
    assert list(clones_dir.iterdir()) == []


def test_a_failed_clone_is_reported_without_the_temp_folder(install_git, clones_dir):
    # git names the clone folder on stderr before the reason.
    install_git("""echo "Cloning into '$clone_dir'..." >&2; echo "fatal: repository not found" >&2; exit 128""")

    result = _search()

    assert result.startswith("Error cloning repo") and "repository not found" in result
    assert str(clones_dir) not in result
    assert list(clones_dir.iterdir()) == []


def test_a_missing_git_is_reported(clones_dir, monkeypatch):
    def no_git(command, **kwargs):
        raise FileNotFoundError(2, "No such file or directory", "git")

    monkeypatch.setattr(subprocess, "run", no_git)

    assert "could not run git" in _search()
    assert list(clones_dir.iterdir()) == []
