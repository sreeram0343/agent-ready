"""Reject recognizable credential formats without printing matched bytes."""

import re
import subprocess
from pathlib import Path

SIGNATURE = re.compile(
    rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"
    rb"|AIza[\w-]{35}|gh[pousr]_\w{36}|github_pat_\w{82}"
    rb"|AKIA[A-Z0-9]{16}|sk-(?:proj-)?[\w-]{32,}"
)


def unsafe(path: Path) -> bool:
    """Keep local configuration and high-confidence tokens out of releases."""
    if path.name == ".env" or (
        path.name.startswith(".env.") and path.name != ".env.example"
    ):
        return True
    if path.is_symlink():
        return True
    return bool(SIGNATURE.search(path.read_bytes()))


def main() -> None:
    """Run at repository root after building the public artifact."""
    tracked = subprocess.check_output(["git", "ls-files", "-z"]).decode().split("\0")
    paths = {Path(name) for name in tracked if name}
    paths.update(p for p in Path("web/dist").rglob("*") if p.is_file())
    flagged = sum(unsafe(path) for path in paths)
    if flagged:
        raise SystemExit(
            f"Credential check flagged {flagged} file(s). Inspect privately."
        )
    print(f"Checked {len(paths)} files for credential signatures.")


if __name__ == "__main__":
    main()
