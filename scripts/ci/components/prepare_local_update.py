# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.
"""Prepare a reviewable update for a local spec backed by a tagged source archive."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path

NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*")
VERSION = r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*))*"
RUNNERS = {"x86_64": "ubuntu-24.04", "aarch64": "ubuntu-24.04-arm"}
BOT = (
    "git", "-c", "user.name=Azure Linux Automation",
    "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com", "-c", "core.hooksPath=/dev/null",
)


@dataclass(frozen=True)
class Recipe:
    """Validated inputs for a single-component update."""

    config: Path
    spec: Path
    repository: str
    prefix: str
    binary: str
    arches: list[str]
    version_line: re.Pattern[str]

    @property
    def archive(self) -> str:
        """Return the version-independent archive URL."""
        return f"https://github.com/{self.repository}/archive/refs/tags/{self.prefix}"


def run(*args: str, cwd: Path, capture: bool = True) -> str:
    """Run a trusted tool with argv, without interpolating a shell command."""
    result = subprocess.run(args, cwd=cwd, check=True, text=True, stdout=subprocess.PIPE if capture else None)
    return result.stdout or ""


def local_directory(root: Path, component: str) -> Path:
    """Locate a real component directory with a package-owned recipe."""
    if not NAME.fullmatch(component):
        raise ValueError("Invalid component name")
    directory = root / "base/comps" / component
    recipe = directory / "update.toml"
    if directory.resolve() != directory or recipe.resolve() != recipe or not recipe.is_file():
        raise ValueError("No supported update recipe for that component (expected base/comps/<component>/update.toml)")
    return directory


def exactly_one(text: str, old: str, new: str) -> str:
    """Replace one unambiguous source pin or manifest field."""
    if text.count(old) != 1:
        raise ValueError(f"Expected exactly one occurrence of {old!r}")
    return text.replace(old, new, 1)


def load_recipe(root: Path, component: str) -> Recipe:
    """Read the recipe and require a compatible local spec."""
    directory = local_directory(root, component)
    recipe = tomllib.loads((directory / "update.toml").read_text())
    upstream = recipe["upstream"]
    repository, prefix = upstream["repository"], upstream.get("tag-prefix", "v")
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_-][A-Za-z0-9_.-]*", repository) or not re.fullmatch(
        r"[A-Za-z0-9_.-]*", prefix
    ):
        raise ValueError("Expected a GitHub owner/repository and a literal tag prefix")
    binary, arches = recipe["build"]["binary"], recipe["build"]["arches"]
    if (
        not NAME.fullmatch(binary)
        or not isinstance(arches, list)
        or not arches
        or any(arch not in RUNNERS for arch in arches)
        or len(arches) != len(set(arches))
    ):
        raise ValueError("Specify an expected binary RPM and one or more distinct native architectures")

    config = directory / f"{component}.comp.toml"
    if config.resolve() != config:
        raise ValueError("Expected a regular component config")
    spec_config = tomllib.loads(config.read_text())["components"][component]
    spec = directory / spec_config["spec"]["path"]
    if (
        spec_config["spec"]["type"] != "local"
        or spec.parent != directory
        or spec.resolve() != spec
        or spec.suffix != ".spec"
    ):
        raise ValueError("The recipe must use a local spec alongside the component config")
    if spec_config.get("release", {}).get("calculation") == "manual":
        raise ValueError("Manual release calculations need a maintainer")
    macro = recipe.get("spec", {}).get("version-macro")
    if macro is not None and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", macro):
        raise ValueError("Invalid version macro name")
    field = r"Version:[ \t]*" if macro is None else rf"%(?:define|global)[ \t]+{macro}[ \t]+"
    return Recipe(
        config.relative_to(root), spec.relative_to(root), repository, prefix, binary, arches,
        re.compile(rf"^({field})({VERSION})([ \t]*)$", re.MULTILINE),
    )


def source_pin(root: Path, component: str, recipe: Recipe, old_url: str) -> tuple[str, str, str]:
    """Read the exact archive pin and reject unsupported source layouts."""
    spec_config = tomllib.loads((root / recipe.config).read_text())["components"][component]
    sources = spec_config["source-files"]
    if any(source["origin"].get("type") == "custom" for source in sources):
        raise ValueError("Generated source archives need a maintainer")
    (source,) = (s for s in sources if s["origin"] == {"type": "download", "uri": old_url})
    filename, hash_type, digest = source["filename"], source["hash-type"], source["hash"]
    if hash_type not in {"SHA256", "SHA512"}:
        raise ValueError("Expected a SHA256 or SHA512 source pin")
    if not NAME.fullmatch(filename) or not re.fullmatch(
        rf"[0-9a-f]{{{hashlib.new(hash_type.lower()).digest_size * 2}}}", digest
    ):
        raise ValueError("Invalid source filename or digest")
    return filename, hash_type, digest


def tags(root: Path, repo_url: str, pattern: str) -> dict[str, str]:
    """Return exact Git tag object IDs without peeled duplicates."""
    output = run("git", "ls-remote", "--refs", "--tags", repo_url, pattern, cwd=root)
    return {ref: sha for sha, ref in map(str.split, output.splitlines())}


def newer_tag(root: Path, repo_url: str, prefix: str, old: str) -> tuple[str, str, str] | None:
    """Choose the newest numeric version in the current major series."""
    tag_prefix = f"refs/tags/{prefix}"
    refs = tags(root, repo_url, f"{tag_prefix}*")
    versions = [ref.removeprefix(tag_prefix) for ref in refs if ref.startswith(tag_prefix)]
    def numeric(version: str) -> tuple[int, ...]:
        return tuple(map(int, version.split(".")))

    current = numeric(old)
    newer = [
        version for version in versions
        if re.fullmatch(VERSION, version) and numeric(version)[0] == current[0] and numeric(version) > current
    ]
    if not newer:
        return None
    target = max(newer, key=numeric)
    ref = f"{tag_prefix}{target}"
    sha = refs[ref]
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Invalid upstream tag object ID")
    return target, ref, sha


def azldev(checkout: Path, component: str, *args: str, capture: bool = False) -> str:
    """Run azldev in the same pinned runner used for builds."""
    return run(
        "docker", "run", "--rm", "--cap-add=SYS_ADMIN", "--security-opt", "seccomp=unconfined",
        "--security-opt", "apparmor=unconfined", "-v", f"{checkout}:/workdir",
        "localhost/azldev-runner", "azldev", "comp", *args, "-p", component, cwd=checkout, capture=capture,
    )


def refresh(checkout: Path, component: str, recipe: Recipe, target: str) -> None:
    """Refresh generated state and require a clean render after committing."""
    rendered = Path("specs") / component[0].lower() / component
    allowed = {str(recipe.config), str(recipe.spec), f"locks/{component}.lock", str(recipe.config.parent / "sources")}

    def stage() -> None:
        run("git", "add", "-A", cwd=checkout)
        run("git", "diff", "--cached", "--check", cwd=checkout)
        changed = run("git", "diff", "--cached", "--no-renames", "--name-only", "-z", cwd=checkout).split("\0")
        if any(path and path not in allowed and not path.startswith(f"{rendered}/") for path in changed):
            raise ValueError("Candidate touched files outside the selected component")

    def render() -> None:
        azldev(checkout, component, "render")
        output = checkout / rendered
        if not (output / f"{component}.spec").is_file() or (output / "RENDER_FAILED").exists():
            raise ValueError("Missing or failed rendered spec")

    azldev(checkout, component, "update")
    render()
    stage()
    run(*BOT, "commit", "-qm", f"chore({component}): update to {target}", cwd=checkout)
    render()
    stage()
    if run("git", "diff", "--cached", "--name-only", cwd=checkout):
        run(*BOT, "commit", "--amend", "--no-edit", "--quiet", cwd=checkout)
        render()
    stage()
    run("git", "diff", "--cached", "--exit-code", cwd=checkout)


def build_jobs(checkout: Path, component: str, recipe: Recipe, target: str) -> list[dict[str, str | bool]]:
    """Require the rendered version and expected binary on every requested target."""
    jobs = []
    for arch in recipe.arches:
        rows = json.loads(azldev(checkout, component, "query", "-q", "-O", "json", "--arch", arch, capture=True))
        if (
            len(rows) != 1 or rows[0]["Name"] != component
            or (rows[0].get("Version") or {}).get("Version") != target
            or recipe.binary not in (rows[0].get("Subpackages") or [])
        ):
            raise ValueError(f"{arch}: {component} does not report the expected {recipe.binary} RPM at {target}")
        jobs.append(
            {
                "component": component, "arch": arch, "runner": RUNNERS[arch],
                "binary": recipe.binary, "kconfig_retry": False,
            }
        )
    return jobs


def edit_sources(checkout: Path, component: str, recipe: Recipe, target: str, download: Path) -> str:
    """Update the local spec, source metadata, and optional source manifest."""
    spec_text = (checkout / recipe.spec).read_text()
    (match,) = recipe.version_line.finditer(spec_text)
    old = match[2]
    old_url, url = f"{recipe.archive}{old}.tar.gz", f"{recipe.archive}{target}.tar.gz"
    filename, hash_type, digest = source_pin(checkout, component, recipe, old_url)
    new_filename = exactly_one(filename, old, target)
    with download.open("rb") as stream:
        checksum = hashlib.file_digest(stream, hash_type.lower()).hexdigest()
    updated = (checkout / recipe.config).read_text()
    for before, after in ((old_url, url), (filename, new_filename), (digest, checksum)):
        updated = exactly_one(updated, json.dumps(before), json.dumps(after))
    (checkout / recipe.config).write_text(updated)
    spec_text = spec_text[:match.start(2)] + target + spec_text[match.end(2):]
    source_line = re.compile(rf"^Source[0-9]*:[^\n]*{re.escape(filename)}[ \t]*$", re.MULTILINE | re.IGNORECASE)
    (checkout / recipe.spec).write_text(
        source_line.sub(lambda line: line[0].replace(old_url, url).replace(filename, new_filename), spec_text)
    )
    manifest = checkout / recipe.config.parent / "sources"
    if manifest.is_symlink():
        raise ValueError("Expected a regular sources manifest")
    if manifest.is_file():
        before, after = f"{hash_type} ({filename}) = {digest}", f"{hash_type} ({new_filename}) = {checksum}"
        manifest.write_text(exactly_one(manifest.read_text(), before, after))
    return f"{hash_type}: {checksum}"


def prepare(root: Path, component: str, scratch: Path) -> None:
    """Discover the update, validate its build targets, and emit the candidate patch."""
    recipe = load_recipe(root, component)
    (match,) = recipe.version_line.finditer((root / recipe.spec).read_text())
    old = match[2]
    repo_url = f"https://github.com/{recipe.repository}"
    update = newer_tag(root, repo_url, recipe.prefix, old)
    if update is None:
        print(f"No newer eligible tag for {component} (current: {old}).")
        return
    target, ref, sha = update
    with tempfile.TemporaryDirectory(prefix="local-update-", dir=scratch) as temporary:
        work = Path(temporary)
        checkout, download = work / "repo", work / "source.tar.gz"
        head = run("git", "rev-parse", "HEAD", cwd=root).strip()
        run("git", "init", "--quiet", str(checkout), cwd=root)
        run("git", "fetch", "--quiet", "--no-tags", "--no-recurse-submodules", str(root), head, cwd=checkout)
        run("git", "switch", "--quiet", "--detach", head, cwd=checkout)
        azldev(checkout, component, "list", "-q", "-O", "json")
        url = f"{recipe.archive}{target}.tar.gz"
        run("curl", "-fsSL", "--retry", "2", "--max-time", "240", "-o", str(download), url, cwd=root)
        if tags(root, repo_url, ref) != {ref: sha}:
            raise ValueError("Upstream tag moved during archive download")
        checksum = edit_sources(checkout, component, recipe, target, download)
        refresh(checkout, component, recipe, target)
        jobs = build_jobs(checkout, component, recipe, target)

        run("git", "diff", "--binary", f"--output={scratch / 'kernel.patch'}", head, "HEAD", cwd=checkout)
        (scratch / "kernel-status").write_text(
            f"Component: {component}\nStarting SHA: {head}\nPrevious version: {old}\nCandidate version: {target}\n"
            f"Tag: {ref} ({sha})\n{checksum}\n"
            "Validation: lock refresh, clean re-render, diff check, and expected RPMs in spec query passed.\n"
        )
        tree = run("git", "rev-parse", "HEAD^{tree}", cwd=checkout).strip()
        date = run("git", "show", "-s", "--format=%aI", "HEAD", cwd=checkout).strip()
        with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
            output.write(
                f"candidate_tree={tree}\nbuild_matrix={json.dumps(jobs, separators=(',', ':'))}\n"
                f"candidate_title=chore({component}): update to {target}\ncandidate_date={date}\n"
            )


def main() -> None:
    """Resolve or prepare the requested package recipe."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("component")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    root = Path.cwd()
    try:
        if args.check:
            if args.component == "kernel":
                local_directory(root, args.component)
            else:
                load_recipe(root, args.component)
        else:
            scratch = root / "base/build/work/scratch"
            scratch.mkdir(parents=True, exist_ok=True)
            prepare(root, args.component, scratch)
    except (ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"Update recipe error: {error}\n")


if __name__ == "__main__":
    main()
