"""The Windows-friendly bootstrap script, exercised on small local folders and zips (no network)."""
import importlib.util
import os
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("bootstrap", ROOT / "scripts" / "bootstrap.py")
bootstrap = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bootstrap)


def _zip(path, members):
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return path


class FakeResponse:
    def __init__(self, data=b"", fail=False, length=None):
        self.data = data
        self.fail = fail
        self.headers = {} if length is None else {"Content-Length": str(length)}
        self.pos = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, n=-1):
        if self.fail:
            raise OSError("connection dropped")
        if n is None or n < 0:
            chunk = self.data[self.pos:]
            self.pos = len(self.data)
            return chunk
        chunk = self.data[self.pos:self.pos + n]
        self.pos += len(chunk)
        return chunk


def test_local_bootstrap_creates_folders_and_prints_the_summary(tmp_path, capsys):
    ldraw_zip = _zip(tmp_path / "ldraw.zip", {
        "ldraw/parts/3001.dat": b"brick",
        "ldraw/parts/3002.dat": b"brick 2",
        "ldraw/p/stud.dat": b"stud",
    })
    shadow_src = tmp_path / "shadow_src"
    (shadow_src / "parts").mkdir(parents=True)
    (shadow_src / "parts" / "s.dat").write_text("shadow", encoding="utf-8")
    (shadow_src / "readme.txt").write_text("readme", encoding="utf-8")
    tables = tmp_path / "tables"
    tables.mkdir()
    for table in bootstrap.TABLES:
        (tables / f"rebrickable_{table}.csv.gz").write_bytes(f"new {table}".encode())
    data = tmp_path / "data"
    data.mkdir()
    (data / "rebrickable_colors.csv.gz").write_bytes(b"old colours")
    (data / "rebrickable_elements.csv.gz").write_bytes(b"")     # empty: not -s, so fetched again

    env = {"LOCAL_LDRAW_ZIP": str(ldraw_zip), "LOCAL_SHADOW": str(shadow_src), "LOCAL_REBRICKABLE": str(tables)}
    bootstrap.bootstrap(tmp_path, env)

    assert (data / "ldraw" / "parts" / "3001.dat").read_bytes() == b"brick"
    assert (data / "ldraw" / "p" / "stud.dat").read_bytes() == b"stud"
    assert (data / "shadow" / "parts" / "s.dat").read_text(encoding="utf-8") == "shadow"
    assert (data / "shadow" / "readme.txt").read_text(encoding="utf-8") == "readme"
    assert (data / "rebrickable_colors.csv.gz").read_bytes() == b"old colours"
    assert (data / "rebrickable_elements.csv.gz").read_bytes() == b"new elements"
    assert (data / "rebrickable_themes.csv.gz").read_bytes() == b"new themes"
    assert not [p for p in data.iterdir() if p.name.startswith(".")]
    lines = capsys.readouterr().out.splitlines()
    assert lines[-1] == "LDraw: 2 part files; shadow: 1 files; Rebrickable tables: 8 of 8"


def test_complete_data_and_no_rebrickable_are_skipped(tmp_path, capsys):
    data = tmp_path / "data"
    (data / "ldraw" / "parts").mkdir(parents=True)
    (data / "ldraw" / "parts" / "keep.dat").write_text("keep", encoding="utf-8")
    (data / "shadow" / "parts").mkdir(parents=True)
    (data / "shadow" / "parts" / "keep.dat").write_text("keep", encoding="utf-8")
    (data / "rebrickable_themes.csv.gz").write_bytes(b"keep table")
    env = {
        "LOCAL_LDRAW_ZIP": str(tmp_path / "does-not-exist.zip"),
        "LOCAL_SHADOW": str(tmp_path / "does-not-exist"),
        "LOCAL_REBRICKABLE": str(tmp_path / "does-not-exist"),
        "NO_REBRICKABLE": "1",
    }
    bootstrap.bootstrap(tmp_path, env)
    assert (data / "ldraw" / "parts" / "keep.dat").read_text(encoding="utf-8") == "keep"
    assert (data / "shadow" / "parts" / "keep.dat").read_text(encoding="utf-8") == "keep"
    assert (data / "rebrickable_themes.csv.gz").read_bytes() == b"keep table"
    lines = capsys.readouterr().out.splitlines()
    assert lines[-1] == "LDraw: 1 part files; shadow: 1 files; Rebrickable tables: 1 of 8"


def test_no_rebrickable_leaves_tables_absent(tmp_path):
    data = tmp_path / "data"
    (data / "ldraw" / "parts").mkdir(parents=True)
    (data / "shadow" / "parts").mkdir(parents=True)
    bootstrap.bootstrap(tmp_path, {"NO_REBRICKABLE": "1"})
    assert list(data.glob("rebrickable_*.csv.gz")) == []


@pytest.mark.parametrize("member", ["../evil.txt", "..\\evil.txt", "/abs.txt", "C:/evil.txt", "ldraw/../../evil.txt"])
def test_extract_zip_refuses_members_outside_the_target(tmp_path, member):
    archive = _zip(tmp_path / "bad.zip", {"ldraw/parts/good.dat": b"good", member: b"evil"})
    target = tmp_path / "out"
    with pytest.raises(ValueError, match="outside the target"):
        bootstrap.extract_zip(archive, target, strip="ldraw")
    assert not target.exists()
    assert not (tmp_path / "evil.txt").exists()
    assert list(tmp_path.glob(".out-*")) == []


def test_extract_zip_refuses_a_member_outside_the_stripped_folder(tmp_path):
    archive = _zip(tmp_path / "bad.zip", {"ldraw/parts/good.dat": b"good", "other/evil.txt": b"evil"})
    with pytest.raises(ValueError, match="is not under ldraw"):
        bootstrap.extract_zip(archive, tmp_path / "out", strip="ldraw")
    assert not (tmp_path / "out").exists()


def test_extract_zip_unwraps_one_folder_and_leaves_existing_target_alone(tmp_path):
    archive = _zip(tmp_path / "shadow.zip", {
        "LDCadShadowLibrary-main/": b"",
        "LDCadShadowLibrary-main/parts/s.dat": b"shadow",
    })
    target = tmp_path / "shadow"
    bootstrap.extract_zip(archive, target, strip=True)
    assert (target / "parts" / "s.dat").read_bytes() == b"shadow"
    assert not (target / "LDCadShadowLibrary-main").exists()
    assert not list(tmp_path.glob(".shadow-*"))

    with pytest.raises(FileExistsError):
        bootstrap.extract_zip(archive, target, strip=True)
    assert (target / "parts" / "s.dat").read_bytes() == b"shadow"
    assert not list(tmp_path.glob(".shadow-*"))


def test_download_uses_a_temporary_name_and_a_generic_user_agent(tmp_path, monkeypatch):
    requests = []

    def fake_urlopen(request):
        requests.append(request)
        return FakeResponse(b"zip bytes")

    monkeypatch.setattr(bootstrap.urllib.request, "urlopen", fake_urlopen)
    dest = tmp_path / "complete.zip"
    bootstrap.download("https://example.test/complete.zip", dest)
    assert dest.read_bytes() == b"zip bytes"
    assert [p.name for p in tmp_path.iterdir()] == ["complete.zip"]
    assert requests[0].full_url == "https://example.test/complete.zip"
    assert requests[0].get_header("User-agent") == "brickcad-bootstrap"

    dest.write_bytes(b"old complete zip")

    def failing_urlopen(request):
        return FakeResponse(b"partial", fail=True)

    monkeypatch.setattr(bootstrap.urllib.request, "urlopen", failing_urlopen)
    with pytest.raises(OSError):
        bootstrap.download("https://example.test/complete.zip", dest)
    assert dest.read_bytes() == b"old complete zip"     # an interrupted download is not taken for the new one
    assert [p.name for p in tmp_path.iterdir()] == ["complete.zip"]


def test_shadow_clones_with_git_when_git_is_on_path(tmp_path, monkeypatch):
    data = tmp_path / "data"
    (data / "ldraw" / "parts").mkdir(parents=True)
    calls = []

    def fake_run(cmd, check=False):
        calls.append(cmd)
        destination = Path(cmd[-1])
        (destination / "parts").mkdir()
        (destination / "parts" / "from_git.dat").write_text("git", encoding="utf-8")
        return object()

    monkeypatch.setattr(bootstrap.shutil, "which", lambda name: "C:/git/git.exe" if name == "git" else None)
    monkeypatch.setattr(bootstrap.subprocess, "run", fake_run)
    bootstrap.bootstrap(tmp_path, {"NO_REBRICKABLE": "1"})
    assert len(calls) == 1
    assert calls[0][:5] == ["C:/git/git.exe", "clone", "--depth", "1", bootstrap.SHADOW_GIT_URL]
    assert not Path(calls[0][-1]).exists()        # cloned into a temporary folder, then renamed into data/shadow
    assert (data / "shadow" / "parts" / "from_git.dat").read_text(encoding="utf-8") == "git"


def test_shadow_downloads_and_unpacks_the_main_branch_zip_without_git(tmp_path, monkeypatch, capsys):
    data = tmp_path / "data"
    (data / "ldraw" / "parts").mkdir(parents=True)
    archive_bytes = tmp_path / "shadow_source.zip"
    _zip(archive_bytes, {"LDCadShadowLibrary-main/parts/from_zip.dat": b"zip"})
    downloaded = []

    def fake_download(url, dest):
        downloaded.append(url)
        Path(dest).write_bytes(archive_bytes.read_bytes())
        return Path(dest)

    monkeypatch.setattr(bootstrap.shutil, "which", lambda name: None)
    monkeypatch.setattr(bootstrap, "download", fake_download)
    bootstrap.bootstrap(tmp_path, {"NO_REBRICKABLE": "1"})
    assert downloaded == [bootstrap.SHADOW_ZIP_URL]
    assert bootstrap.SHADOW_ZIP_URL.endswith("/heads/main.zip")
    assert (data / "shadow" / "parts" / "from_zip.dat").read_bytes() == b"zip"


def test_a_failed_rebrickable_table_is_only_a_message(tmp_path, monkeypatch, capsys):
    data = tmp_path / "data"
    (data / "ldraw" / "parts").mkdir(parents=True)
    (data / "shadow" / "parts").mkdir(parents=True)

    def fake_download(url, dest):
        if "/themes.csv.gz" in url:
            raise OSError("offline")
        Path(dest).write_bytes(b"table")
        return Path(dest)

    monkeypatch.setattr(bootstrap, "download", fake_download)
    bootstrap.bootstrap(tmp_path, {})
    out = capsys.readouterr().out
    assert "could not fetch Rebrickable's themes table (the tools work without it)" in out
    assert not (data / "rebrickable_themes.csv.gz").exists()
    assert len(list(data.glob("rebrickable_*.csv.gz"))) == 7
    assert out.splitlines()[-1] == "LDraw: 0 part files; shadow: 0 files; Rebrickable tables: 7 of 8"


def test_a_download_cut_short_is_not_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(bootstrap.urllib.request, "urlopen", lambda request: FakeResponse(b"half", length=8))
    with pytest.raises(OSError, match="4 bytes came of 8"):
        bootstrap.download("https://example.org/t.csv.gz", tmp_path / "t.csv.gz")
    assert not list(tmp_path.iterdir())


def test_what_a_killed_run_left_is_removed(tmp_path):
    data = tmp_path / "data"
    for d in ("ldraw/parts", "shadow/parts", ".ldraw-1", ".shadow-2"):
        (data / d).mkdir(parents=True)
    read_only = data / ".shadow-2" / "pack"
    read_only.write_bytes(b"x")
    read_only.chmod(0o444)
    for d in (".ldraw-1", ".shadow-2"):
        os.utime(data / d, (0, 0))
    (data / ".ldraw-3").mkdir()                       # (a run going on now)
    bootstrap.bootstrap(tmp_path, {"NO_REBRICKABLE": "1"})
    assert sorted(p.name for p in data.iterdir()) == [".ldraw-3", "ldraw", "shadow"]
