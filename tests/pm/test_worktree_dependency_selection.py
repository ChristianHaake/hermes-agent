"""Linked worktrees borrow only their main checkout's committed environment."""

from __future__ import annotations

import json
from pathlib import Path

import pytest


def _linked_worktree(repo: Path, name: str) -> Path:
    worktree = repo / ".worktrees" / name
    worktree.mkdir(parents=True)
    gitdir = repo / ".git" / "worktrees" / name
    gitdir.mkdir(parents=True)
    (worktree / ".git").write_text(f"gitdir: {gitdir}\n", encoding="utf-8")
    return worktree


def _commit(runtime_paths, root: Path) -> Path:
    selected = runtime_paths.install_state_dir(root) / "environments" / "selected" / "venv"
    selected.mkdir(parents=True)
    (selected / "pyvenv.cfg").write_text("home = test\n", encoding="utf-8")
    runtime_paths.site_packages(selected).mkdir(parents=True, exist_ok=True)
    facts = runtime_paths.runtime_facts_path(root)
    facts.parent.mkdir(parents=True, exist_ok=True)
    facts.write_text(json.dumps({
        "schema": 1, "packages": {"venv": {"environment": str(selected)}},
    }), encoding="utf-8")
    return selected


def test_linked_worktree_uses_parent_committed_environment(tmp_path, monkeypatch):
    from pm import environments as runtime_paths

    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    worktree = _linked_worktree(repo, "task")
    selected = _commit(runtime_paths, repo)

    assert runtime_paths.linked_worktree_parent(worktree) == repo
    assert runtime_paths.committed_venv(worktree) == selected
    assert runtime_paths.selected_venv(worktree) == selected


def test_worktree_boot_activates_parent_dependencies(tmp_path, monkeypatch):
    import os
    import subprocess
    import sys
    from pm import environments as runtime_paths

    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    worktree = _linked_worktree(repo, "task")
    selected = _commit(runtime_paths, repo)
    site = runtime_paths.site_packages(selected)
    site.mkdir(parents=True, exist_ok=True)
    (site / "worktree_probe_dep.py").write_text("loaded = True\n", encoding="utf-8")

    code = (
        "import sys, os; sys.path.insert(0, sys.argv[2]); from pathlib import Path; from pm.environments import activate_dependencies; "
        "activate_dependencies(Path(sys.argv[1])); import worktree_probe_dep; "
        "print(worktree_probe_dep.loaded); print(Path(sys.argv[1]).resolve() == Path(os.environ['PYTHONPATH'].split(os.pathsep)[0]).resolve())"
    )
    process = subprocess.run(
        [sys.executable, "-c", code, str(worktree), str(Path(__file__).resolve().parent.parent.parent)],
        cwd=tmp_path,
        env={**os.environ, "HERMES_HOME": str(tmp_path / "home")},
        capture_output=True,
        text=True,
        check=False,
    )
    assert process.returncode == 0, f"stdout: {process.stdout}\nstderr: {process.stderr}"
    assert process.stdout.splitlines() == ["True", "True"]


def test_linked_worktree_with_own_broken_receipt_does_not_borrow_parent(tmp_path, monkeypatch):
    from pm import environments as runtime_paths

    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    worktree = _linked_worktree(repo, "task")
    _commit(runtime_paths, repo)
    facts = runtime_paths.runtime_facts_path(worktree)
    facts.parent.mkdir(parents=True, exist_ok=True)
    facts.write_text(json.dumps({
        "schema": 1, "packages": {"venv": {"environment": str(tmp_path / "missing")}},
    }), encoding="utf-8")

    with pytest.raises(RuntimeError, match="dependency environment"):
        runtime_paths.committed_venv(worktree)


def test_linked_worktree_with_relative_gitdir(tmp_path, monkeypatch):
    from pm import environments as runtime_paths

    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    repo = tmp_path / "repo"
    (repo / ".git" / "worktrees" / "task").mkdir(parents=True)
    worktree = repo / ".worktrees" / "task"
    worktree.mkdir(parents=True)
    (worktree / ".git").write_text("gitdir: ../../.git/worktrees/task\n", encoding="utf-8")
    selected = _commit(runtime_paths, repo)

    assert runtime_paths.linked_worktree_parent(worktree) == repo
    assert runtime_paths.committed_venv(worktree) == selected


def test_worktree_spawn_reaches_worker_without_receipt(tmp_path, monkeypatch):
    """A fresh worktree with no receipt is dispatched and activated using parent dependencies."""
    from pm import environments as runtime_paths

    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    worktree = _linked_worktree(repo, "t_test_dispatch")
    selected = _commit(runtime_paths, repo)

    # Worktree has no facts.json, no installs/<key>/
    assert not runtime_paths.runtime_facts_path(worktree).exists()

    # Worker boots in cwd=worktree and imports hermes_bootstrap / calls activate_dependencies(worktree)
    runtime_paths.activate_dependencies(worktree)
    assert runtime_paths.selected_venv(worktree) == selected
    assert runtime_paths.committed_venv(worktree) == selected


def test_worktree_without_parent_state_raises_no_committed_environment(tmp_path, monkeypatch):
    from pm import environments as runtime_paths

    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    worktree = _linked_worktree(repo, "task")
    # Neither repo nor worktree has a committed environment facts.json.
    # Store python check raises NoCommittedEnvironment in _require_own_dependencies.
    monkeypatch.setattr("sys.prefix", "dummy")
    monkeypatch.setattr("sys.base_prefix", "dummy")
    monkeypatch.setattr(runtime_paths, "store_root", lambda _r: Path("dummy"))

    with pytest.raises(runtime_paths.NoCommittedEnvironment, match="no dependency environment is committed"):
        runtime_paths.activate_dependencies(worktree)
