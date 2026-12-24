"""Set `metadata.version` in app/config.yaml, keeping comments and layout.

Usage: python -m scripts.set_version <X.Y.Z>
"""

import re
import sys
from pathlib import Path

CONFIG_PATH = Path("app/config.yaml")

NUMBER = r"(?:0|[1-9][0-9]*)"
VERSION_PATTERN = re.compile(rf"{NUMBER}\.{NUMBER}\.{NUMBER}")
# The first indented `version` after `metadata:`, before the next section.
CONFIG_PATTERN = re.compile(
    r"(^metadata:[^\n]*\n(?:(?:[ \t#][^\n]*)?\n)*?[ \t]+version:[ \t]*)"
    r"(['\"]?)([^'\"\s#]+)\2",
    re.MULTILINE,
)


def parse(version: str) -> tuple[int, ...]:
    if not VERSION_PATTERN.fullmatch(version):
        raise ValueError(f"Not a version of the form X.Y.Z: {version!r}")
    return tuple(int(part) for part in version.split("."))


def set_version(text: str, version: str) -> str:
    new = parse(version)
    match = CONFIG_PATTERN.search(text)
    if match is None:
        raise ValueError("metadata.version was not found")
    current = match[3]
    if new < parse(current):
        raise ValueError(f"{version} is lower than the current {current}")
    return f"{text[:match.start()]}{match[1]}'{version}'{text[match.end():]}"


def main():
    if len(sys.argv) != 2:
        sys.exit("Usage: python -m scripts.set_version <X.Y.Z>")
    try:
        text = set_version(CONFIG_PATH.read_text(encoding="utf-8"), sys.argv[1])
    except ValueError as error:
        sys.exit(f"Error: {error}")
    CONFIG_PATH.write_text(text, encoding="utf-8")
    print(f"Set the version to {sys.argv[1]}")


if __name__ == "__main__":
    main()
