# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.
"""Exercise a non-kernel update with real Git and stubbed upstream and azldev."""

from __future__ import annotations

import hashlib
import json
import runpy
from pathlib import Path

import pytest

helper = runpy.run_path(str(Path(__file__).resolve().parents[1] / "prepare_local_update.py"))
prepare = helper["prepare"]
run = helper["run"]


@pytest.mark.parametrize("moving_tag", [False, True])
def test_local_recipe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, moving_tag: bool) -> None:
    """Emit a scoped build candidate only when the upstream tag stays fixed."""
    component = "demo"
    directory = tmp_path / "base/comps/demo"
    directory.mkdir(parents=True)
    spec = directory / "demo.spec"
    old_digest = "a" * 64
    spec.write_text("Version: 1.2\nSource0: demo-1.2.tar.gz\nRelease: %autorelease\n")
    (directory / "demo.comp.toml").write_text(
        '[components.demo]\nspec = {type = "local", path = "demo.spec"}\n'
        '[[components.demo.source-files]]\nfilename = "demo-1.2.tar.gz"\n'
        f'hash = "{old_digest}"\nhash-type = "SHA256"\n'
        'origin = {type = "download", uri = "https://github.com/org/demo/archive/refs/tags/v1.2.tar.gz"}\n'
    )
    (directory / "sources").write_text(f"SHA256 (demo-1.2.tar.gz) = {old_digest}\n")
    (directory / "update.toml").write_text(
        '[upstream]\nrepository = "org/demo"\n[build]\nbinary = "demo"\narches = ["x86_64", "aarch64"]\n'
    )
    run("git", "init", "-q", cwd=tmp_path)
    run("git", "add", ".", cwd=tmp_path)
    run(*helper["BOT"], "commit", "-qm", "seed", cwd=tmp_path)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    output = scratch / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))

    def stub_run(*args: str, cwd: Path, capture: bool = True) -> str:
        if args[:2] == ("git", "ls-remote"):
            if args[-1].endswith("*"):
                return (
                    f"{'b' * 40}\trefs/tags/v1.9\n{'c' * 40}\trefs/tags/v1.10\n"
                    f"{'d' * 40}\trefs/tags/v1.11-rc1\n{'e' * 40}\trefs/tags/v2.0\n"
                )
            return f"{('e' if moving_tag else 'c') * 40}\trefs/tags/v1.10\n"
        if args[0] == "curl":
            Path(args[args.index("-o") + 1]).write_bytes(b"fixture archive")
            return ""
        return run(*args, cwd=cwd, capture=capture)

    def stub_azldev(checkout: Path, _component: str, command: str, *args: str, capture: bool = False) -> str:
        if command == "update":
            lock = checkout / "locks/demo.lock"
            lock.parent.mkdir(exist_ok=True)
            lock.write_text("fixture lock\n")
        elif command == "render":
            rendered = checkout / "specs/d/demo/demo.spec"
            rendered.parent.mkdir(parents=True, exist_ok=True)
            rendered.write_text((checkout / spec.relative_to(tmp_path)).read_text())
        elif command == "query":
            assert capture
            assert "--arch" in args
            return json.dumps([{"Name": "demo", "Version": {"Version": "1.10"}, "Subpackages": ["demo"]}])
        return ""

    monkeypatch.setitem(prepare.__globals__, "run", stub_run)
    monkeypatch.setitem(prepare.__globals__, "azldev", stub_azldev)
    if moving_tag:
        with pytest.raises(ValueError, match="tag moved"):
            prepare(tmp_path, component, scratch)
        assert not output.exists()
        return

    prepare(tmp_path, component, scratch)
    values = dict(line.split("=", 1) for line in output.read_text().splitlines())
    jobs = json.loads(values["build_matrix"])
    assert [(job["arch"], job["binary"], job["kconfig_retry"]) for job in jobs] == [
        ("x86_64", "demo", False), ("aarch64", "demo", False),
    ]
    run("git", "apply", "--index", str(scratch / "kernel.patch"), cwd=tmp_path)
    assert run("git", "write-tree", cwd=tmp_path).strip() == values["candidate_tree"]
    assert "Version: 1.10\nSource0: demo-1.10.tar.gz\n" in spec.read_text()
    assert hashlib.sha256(b"fixture archive").hexdigest() in (directory / "sources").read_text()
