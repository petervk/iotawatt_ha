"""Ask GitHub what changed in core, for core-watch.yml and beta-watch.yml.

An answer that could not be read is never taken to mean "nothing new" or
"no changes".

    core_watch.py latest BASE     print the newest stable release, at least BASE
    core_watch.py compare OLD NEW print what differs in core's iotawatt folder

``compare`` also writes ``changed=true``, ``false`` or ``unknown`` to
``$GITHUB_OUTPUT``. Uses only the standard library and the ``gh`` tool.
"""

import os
import re
import subprocess
import sys

CORE = "repos/home-assistant/core"
FOLDER = f"{CORE}/contents/homeassistant/components/iotawatt"


def gh_lines(path, jq):
    """Return the lines ``gh api`` prints, failing on an error or no lines."""
    result = subprocess.run(
        ["gh", "api", path, "--jq", jq], capture_output=True, text=True, check=False
    )
    lines = [line for line in result.stdout.splitlines() if line]
    if result.returncode or not lines:
        reason = result.stderr.strip() or result.stdout.strip() or "empty answer"
        raise RuntimeError(f"Could not read {path}: {reason}")
    return lines


def latest(base):
    """Return the highest stable version among BASE and core's releases.

    Not GitHub's "latest" flag, which follows publish order and can lag behind
    patch releases.
    """
    tags = gh_lines(
        f"{CORE}/releases?per_page=50",
        ".[] | select(.prerelease == false and .draft == false) | .tag_name",
    )
    stable = [t for t in [base, *tags] if re.fullmatch(r"\d{4}\.\d+\.\d+", t)]
    return max(stable, key=lambda t: tuple(map(int, t.split("."))))


def compare(old, new):
    """Return ``(changed, message)`` for core's iotawatt files."""
    try:
        before, after = (
            set(gh_lines(f"{FOLDER}?ref={ref}", r'.[] | "\(.path) \(.sha)"'))
            for ref in (old, new)
        )
    except RuntimeError as err:
        print(err, file=sys.stderr)
        return (
            "unknown",
            f"Could not compare core's files between {old} and {new} "
            "(GitHub API error); compare by hand.",
        )
    if before == after:
        return (
            "false",
            f"No files changed in core's iotawatt integration since {old}.",
        )
    names = sorted({line.split()[0] for line in before ^ after})
    return "true", "\n".join(
        [
            "Files in core's iotawatt integration that differ between",
            f"{old} and {new} (added, removed or changed):",
            *(f"- {name}" for name in names),
            "",
            f"Compare: https://github.com/home-assistant/core/compare/{old}...{new}",
        ]
    )


def main(argv):
    """Run one of the two commands."""
    command, *args = argv
    if command == "latest":
        print(latest(*args))
        return
    changed, message = compare(*args)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        output.write(f"changed={changed}\n")
    print(message)


if __name__ == "__main__":
    main(sys.argv[1:])
