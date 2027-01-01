"""Use synthetic markers only."""

from pathlib import Path

from scripts.check_secrets import unsafe


def test_release_credentials(tmp_path: Path) -> None:
    assert unsafe(tmp_path / ".env.local")
    asset = tmp_path / "viewer.js"
    for marker in (
        "AIza" + "a" * 35,
        "ghp_" + "x" * 36,
        "-----BEGIN " + "RSA PRIVATE KEY-----",
    ):
        asset.write_text(marker, encoding="utf8")
        assert unsafe(asset)
    asset.write_text("GEMINI_API_KEY", encoding="utf8")
    assert not unsafe(asset)
