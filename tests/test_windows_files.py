"""What Windows' files and windows do differently: names, folders one cannot write, files in use."""
import json
import os
import subprocess
import sys
import threading

import pytest

from brickcad import catalog
from brickcad import mcp_server as m
from brickcad.filenames import writable_name

windows = pytest.mark.skipif(os.name != "nt", reason="Windows only")


@windows
@pytest.mark.parametrize("path,name", [
    ("Block A: ground.mpd", "Block A- ground.mpd"), ("a:b.mpd", "a-b.mpd"), ("C:\\x\\what?.png", "C:\\x\\what-.png"),
    ("C:/x/a|b.png", "C:/x/a-b.png"), ("con.mpd", "_con.mpd"), ("AUX", "_AUX"), ("console.mpd", "console.mpd"),
    ("name. ", "name"), ("..", ".."), ("C:\\", "C:\\"), ("C:/x/", "C:/x/"), ("模型 1.mpd", "模型 1.mpd")])
def test_a_name_windows_takes(path, name):
    assert writable_name(path) == name


@pytest.mark.skipif(os.name == "nt", reason="these names are good elsewhere")
def test_names_are_left_alone_elsewhere():
    assert writable_name("a: b?.mpd") == "a: b?.mpd"


def test_a_model_with_a_colon_in_its_name_is_saved_whole(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from brickcad.studio import edits
    monkeypatch.chdir(tmp_path)
    m.new_model("Block A: ground")
    m.add_part("3001", color="Red")
    saved = json.loads(m.save_model("Block A: ground.mpd"))["saved"]
    assert [p.name for p in tmp_path.iterdir()] == [os.path.basename(saved)]
    assert os.path.getsize(saved) > 50
    m.new_model("Block B: ground")
    suggest = edits._save(SimpleNamespace(m=m), m._sess(), {}, None)["suggest"]
    assert os.path.dirname(suggest) == str(tmp_path.resolve())
    if os.name == "nt":
        assert ":" not in os.path.basename(suggest)


def test_the_parts_list_has_no_empty_rows(tmp_path, monkeypatch):
    monkeypatch.setenv("BRICKCAD_OUT", str(tmp_path))
    m.new_model("list")
    m.add_part("3001", color="Red")
    raw = open(json.loads(m.bom(export="csv"))["file"], "rb").read()
    assert b"\r\r" not in raw and raw.count(b"\n") >= 2


@windows
def test_a_folder_one_cannot_write_is_not_worked_in(tmp_path, monkeypatch):
    def refuse(*a, **k):
        raise PermissionError("no")
    assert m._can_write(tmp_path) and not list(tmp_path.iterdir())
    d = tmp_path / "locked"
    d.mkdir()
    with monkeypatch.context() as mp:
        mp.setattr(m.os, "open", refuse)
        assert not m._can_write(d)
    assert m._can_write(d)                            # (a no is not remembered)


@windows
def test_many_may_ask_at_once_whether_a_folder_can_be_written(tmp_path):
    """Two that asked at the same moment got in each other's way, and the folder was taken for one that cannot be
    written: models saved by name went to the output folder from then on."""
    from concurrent.futures import ThreadPoolExecutor
    start = threading.Barrier(6)

    def ask(d):
        start.wait()
        return m._can_write(d)
    with ThreadPoolExecutor(6) as pool:
        for k in range(200):
            d = tmp_path / str(k)
            d.mkdir()
            assert all(pool.map(ask, [d] * 6)) and m._can_write(d), k


@windows
def test_a_cache_file_in_use_leaves_nothing_behind(tmp_path):
    f = tmp_path / "titles.json"
    f.write_text("old", encoding="utf-8")
    with open(f, encoding="utf-8"):
        catalog._write(f, "new")
    assert [p.name for p in tmp_path.iterdir()] == ["titles.json"]
    catalog._write(f, "new")
    assert f.read_text(encoding="utf-8") == "new"


@windows
def test_the_window_pictures_are_drawn_with_answers():
    """Windows calls a program hung whose window reads no messages; the one behind the OpenGL context is never seen."""
    code = """
import ctypes
from ctypes import wintypes
from brickcad.render import _standalone_context
ctx = _standalone_context()
u = ctypes.WinDLL("user32")
u.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM, wintypes.UINT,
                                  wintypes.UINT, ctypes.c_void_p]
me, seen = ctypes.windll.kernel32.GetCurrentProcessId(), []
@ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
def each(h, _):
    pid = wintypes.DWORD()
    u.GetWindowThreadProcessId(wintypes.HWND(h), ctypes.byref(pid))
    if pid.value == me:
        seen.append(bool(u.SendMessageTimeoutW(h, 0, 0, 0, 2, 2000, None)))
    return True
u.EnumWindows(each, 0)
print(len(seen) > 0, all(seen))
"""
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert r.stdout.split() == ["True", "True"], r.stdout + r.stderr
