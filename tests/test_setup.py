"""Project-local MCP and skill registration through the brickcad CLI."""
import json
import os
import tomllib
from pathlib import Path

import pytest

from brickcad import cli


def _is_link(path):
    return path.is_symlink() or path.is_junction()


def _make_link(link, target):
    """Make a directory link: a symlink, or on Windows a junction when symlinks need extra rights."""
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        import _winapi
        _winapi.CreateJunction(str(target), str(link))


def _link_target(path):
    target = str(path.readlink())
    if target.startswith("\\\\?\\"):
        target = target[4:]          # a junction's readlink has the Windows extended-path prefix
    return Path(target)


def test_codex_setup_previews_and_registers_every_skill(tmp_path, capsys):
    # Quotes are legal in a POSIX folder name but not on Windows; keep a non-ASCII folder name on both.
    project = tmp_path / ('模型 "test"' if os.name != "nt" else "模型 test")
    args = ["setup", "--client", "codex", "--target", str(project)]
    cli.main(args)
    preview = capsys.readouterr().out.replace("\\", "/")
    assert "[mcp_servers.brickcad]" in preview and ".agents/skills/brickcad" in preview
    assert not project.exists()

    cli.main([*args, "--apply"])
    config = project / ".codex" / "config.toml"
    server = tomllib.loads(config.read_text(encoding="utf-8"))["mcp_servers"]["brickcad"]
    exe = cli._script()
    assert exe.is_file()
    assert server == {
        "command": str(exe),
        "args": ["mcp"],
        "cwd": str(project.resolve()),
        "env": {"BRICKCAD_OUT": str(project.resolve() / "brickcad_out")},
    }
    skills = Path(cli.__file__).resolve().parents[2] / "skills"
    for skill in skills.glob("*/SKILL.md"):
        link = project / ".agents" / "skills" / skill.parent.name
        assert _is_link(link) and link.resolve() == skill.parent
    assert not (project / ".mcp.json").exists()
    assert not (project / ".claude").exists()


def test_codex_setup_preserves_project_settings_and_skills(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    cli.main(["setup", "--apply"])
    claude = Path(".mcp.json").read_bytes()
    assert json.loads(claude)["mcpServers"]["brickcad"]["args"] == ["mcp"]
    config = Path(".codex/config.toml")
    config.parent.mkdir()
    config.write_text(
        '# project settings\nmodel = "custom"\n'
        '[mcp_servers.other]\ncommand = "other"\nenv = { TOKEN = "example-token-value" }\n'
        '[mcp_servers.brickcad]\ncommand = "old"\nargs = []\ntool_timeout_sec = 180\n'
        '[mcp_servers.brickcad.env]\nBRICKCAD_OUT = "old"\nBRICKCAD_CACHE = "cache"\n',
        encoding="utf-8",
    )
    skills = Path(".agents/skills")
    (skills / "brickcad").mkdir(parents=True)
    missing = tmp_path / "missing"
    missing.mkdir()                                      # Windows junctions cannot point at a missing path
    _make_link(skills / "lego-city", missing)
    missing.rmdir()

    args = ["setup", "--client", "codex", "--apply"]
    cli.main(args)
    first = config.read_text(encoding="utf-8")
    cli.main(args)
    assert config.read_text(encoding="utf-8") == first
    assert "example-token-value" not in capsys.readouterr().out
    cfg = tomllib.loads(first)
    assert "# project settings" in first and cfg["model"] == "custom"
    assert cfg["mcp_servers"]["other"]["env"]["TOKEN"] == "example-token-value"
    server = cfg["mcp_servers"]["brickcad"]
    assert server["command"] != "old" and server["args"] == ["mcp"]
    assert server["tool_timeout_sec"] == 180
    assert server["env"] == {"BRICKCAD_OUT": str(tmp_path.resolve() / "brickcad_out"), "BRICKCAD_CACHE": "cache"}
    assert not _is_link(skills / "brickcad")
    assert _is_link(skills / "lego-city") and _link_target(skills / "lego-city") == missing
    assert Path(".mcp.json").read_bytes() == claude


@pytest.mark.parametrize("existing", [
    '[mcp_servers.a]\ncommand="a"\n[features]\nx=true\n[mcp_servers.b]\ncommand="b"\n',
    'mcp_servers = { a = { command = "a" } }\n',
    '[mcp_servers]\na.command="a"\nbrickcad.command="old"\n',
])
def test_codex_setup_handles_separated_inline_and_dotted_tables(tmp_path, existing):
    config = tmp_path / ".codex" / "config.toml"
    config.parent.mkdir()
    config.write_text(existing, encoding="utf-8")
    cli.main(["setup", "--client", "codex", "--target", str(tmp_path), "--apply"])
    servers = tomllib.loads(config.read_text(encoding="utf-8"))["mcp_servers"]
    assert servers["a"]["command"] == "a"
    assert servers["brickcad"]["args"] == ["mcp"]
    assert servers["brickcad"]["env"]["BRICKCAD_OUT"] == str(tmp_path.resolve() / "brickcad_out")


@pytest.mark.parametrize("existing", [
    "[broken", "mcp_servers = 1", '[mcp_servers.brickcad]\nurl = "https://example.org"',
])
def test_codex_setup_leaves_invalid_or_conflicting_config_untouched(tmp_path, existing):
    config = tmp_path / ".codex" / "config.toml"
    config.parent.mkdir()
    config.write_text(existing, encoding="utf-8")
    with pytest.raises(SystemExit, match="config.toml"):
        cli.main(["setup", "--client", "codex", "--target", str(tmp_path), "--apply"])
    assert config.read_text(encoding="utf-8") == existing
    assert not (tmp_path / ".agents").exists()


@pytest.mark.skipif(os.name != "nt", reason="junctions are the Windows fallback for symlinks")
def test_setup_links_skills_with_junctions_when_symlinks_are_not_allowed(tmp_path, monkeypatch):
    def refuse_symlink(self, target, target_is_directory=False):
        raise OSError("symlink privilege missing")

    monkeypatch.setattr(Path, "symlink_to", refuse_symlink)
    project = tmp_path / "project"
    cli.main(["setup", "--target", str(project), "--apply"])
    skills = project / ".claude" / "skills"
    for skill in (Path(cli.__file__).resolve().parents[2] / "skills").glob("*/SKILL.md"):
        link = skills / skill.parent.name
        assert link.is_junction() and not link.is_symlink()
        assert link.resolve() == skill.parent.resolve()


@pytest.mark.skipif(os.name != "nt", reason="the copy is the last resort on Windows only")
def test_setup_copies_skills_when_neither_symlinks_nor_junctions_work(tmp_path, monkeypatch, capsys):
    def refuse_symlink(self, target, target_is_directory=False):
        raise OSError("symlinks not permitted")

    def refuse_junction(src, dst):
        raise OSError("junctions not supported here")

    monkeypatch.setattr(Path, "symlink_to", refuse_symlink)
    monkeypatch.setattr(cli, "_create_junction", refuse_junction)
    project = tmp_path / "project"
    cli.main(["setup", "--target", str(project), "--apply"])
    out = capsys.readouterr().out
    assert "copy" in out and "must be refreshed" in out
    skills = project / ".claude" / "skills"
    for skill in (Path(cli.__file__).resolve().parents[2] / "skills").glob("*/SKILL.md"):
        copied = skills / skill.parent.name
        assert not _is_link(copied) and (copied / "SKILL.md").is_file()
