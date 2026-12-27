#!/usr/bin/env python3
"""Fetch the data brickcad needs into data/ on a machine without sh, curl or unzip.

The same job as scripts/bootstrap.sh: the LDraw parts library, the LDCad shadow library, and Rebrickable's public
tables (which colours each part was made in and how many sets used it, part names and relationships; the themes,
sets and inventories that say which sets each theme has - theme() and the skills/lego-* skills).
LOCAL_LDRAW_ZIP / LOCAL_SHADOW / LOCAL_REBRICKABLE (a folder with rebrickable_*.csv.gz) seed from local copies
instead of downloading; NO_REBRICKABLE=1 leaves the tables out (the tools then fall back on the part/colour pairs
of official models shipped in src/brickcad/data, far fewer).

Standard library only. Downloads and unpacked folders are written under temporary names and renamed only when
complete, so an interrupted run is never mistaken for a finished one.
"""
from __future__ import annotations

import contextlib
import os
import shutil
import stat
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

USER_AGENT = "brickcad-bootstrap"
LDRAW_URL = "https://library.ldraw.org/library/updates/complete.zip"
SHADOW_GIT_URL = "https://github.com/RolandMelkert/LDCadShadowLibrary"
# The repository's default branch is main (git ls-remote --symref ... HEAD -> refs/heads/main).
SHADOW_ZIP_URL = "https://github.com/RolandMelkert/LDCadShadowLibrary/archive/refs/heads/main.zip"
REBRICKABLE_URL = "https://cdn.rebrickable.com/media/downloads/{table}.csv.gz"
TABLES = ("colors", "elements", "inventory_parts", "part_relationships", "parts", "themes", "sets", "inventories")


def _local_path(value, data):
    """Resolve a local-copy environment variable the way bootstrap.sh does, relative to the repository root."""
    path = Path(value)
    return path if path.is_absolute() else data.parent / path


def _rename(src, dest):
    """os.replace(), tried for some seconds: on Windows a virus scanner may still hold what was just written."""
    for wait in (0.2, 0.5, 1, 2, 4, None):
        try:
            return os.replace(src, dest)
        except PermissionError:
            if wait is None or os.name != "nt":
                raise
            time.sleep(wait)


def _remove(folder):
    """Remove a folder of ours, if it is there; git's files in it are read-only, which Windows does not delete."""
    def writable(fn, path, _):
        with contextlib.suppress(OSError):
            os.chmod(path, stat.S_IWRITE)
            fn(path)
    if folder.exists():
        shutil.rmtree(folder, onexc=writable)


@contextlib.contextmanager
def _staging(target):
    """Yield a temporary folder beside target; rename it into place only when the work inside it succeeds."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(target):
        raise FileExistsError(f"{target} already exists but is not complete: remove it and run this again")
    # (a plain folder: tempfile's are for their owner alone, and would stay so under the final name)
    temp = target.parent / f".{target.name}-{os.getpid()}"
    temp.mkdir()
    try:
        yield temp
        _rename(temp, target)
    finally:
        _remove(temp)


def download(url, dest):
    """Download url to dest through a temporary file in the same folder, renaming only when complete."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = dest.with_name(f".{dest.name}.{os.getpid()}.tmp")
    try:
        with open(temp, "wb") as out:
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request) as response:
                shutil.copyfileobj(response, out, length=1024 * 1024)
                # (a connection that closes early ends the reading like the end of the file does)
                said = response.headers.get("Content-Length")
                if said is not None and out.tell() != int(said):
                    raise OSError(f"{url}: {out.tell()} bytes came of {said}")
        _rename(temp, dest)
    except BaseException:
        try:
            temp.unlink()
        except OSError:
            pass
        raise
    return dest


def _copy_file(src, dest):
    """Copy one file through a temporary file in the destination folder, renaming only when complete."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = dest.with_name(f".{dest.name}.{os.getpid()}.tmp")
    try:
        shutil.copyfile(src, temp)
        _rename(temp, dest)
    except BaseException:
        try:
            temp.unlink()
        except OSError:
            pass
        raise
    return dest


def _member_parts(name):
    """Split a zip member name into safe components, refusing anything that could land outside the target."""
    # Zip names use '/', but Windows also treats '\\' as a separator, so normalise both before checking.
    if name.startswith(("/", "\\")) or (len(name) >= 2 and name[1] == ":"):
        raise ValueError(f"refusing archive member outside the target: {name!r}")
    parts = [part for part in name.replace("\\", "/").split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise ValueError(f"refusing archive member outside the target: {name!r}")
    if any(":" in part for part in parts):
        raise ValueError(f"refusing archive member outside the target: {name!r}")
    return parts


def _inside(root, path):
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def extract_zip(zip_path, target, strip=None):
    """Unpack zip_path into a temporary folder beside target, then rename it to target.

    strip can name a top-level folder to remove from every member, or be True to remove a single wrapping folder
    (as GitHub's source archives have). Members that would escape the temporary folder are refused.
    """
    target = Path(target)
    with zipfile.ZipFile(zip_path) as zf:
        members = [(info, _member_parts(info.filename)) for info in zf.infolist()]
        if strip is True:
            tops = {parts[0] for _, parts in members if parts}
            top = next(iter(tops)) if len(tops) == 1 else None
            nested = any(len(parts) > 1 for _, parts in members)
            top_dir = any(len(parts) == 1 and info.is_dir() for info, parts in members)
            strip = top if top is not None and (nested or top_dir) else None
        elif strip is False:
            strip = None
        if strip is not None:
            for info, parts in members:
                if parts and parts[0] != strip:
                    raise ValueError(f"archive member {info.filename!r} is not under {strip}/")
        with _staging(target) as temp:
            for info, parts in members:
                if strip is not None:
                    parts = parts[1:]
                if not parts:
                    continue
                dest = temp.joinpath(*parts)
                if not _inside(temp, dest):
                    raise ValueError(f"refusing archive member outside the target: {info.filename!r}")
                if info.is_dir():
                    dest.mkdir(parents=True, exist_ok=True)
                else:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info) as src, open(dest, "wb") as out:
                        shutil.copyfileobj(src, out)
    return target


def copy_tree(src, target):
    """Copy folder src to a temporary folder beside target, then rename it to target."""
    src = Path(src)
    if not src.is_dir():
        raise FileNotFoundError(f"{src} is not a folder")
    with _staging(target) as temp:
        shutil.copytree(src, temp, dirs_exist_ok=True)
    return target


def clone_repo(url, target, git="git"):
    """Run git clone --depth 1 into a temporary folder beside target, then rename it to target."""
    with _staging(target) as temp:
        subprocess.run([git, "clone", "--depth", "1", url, str(temp)], check=True)
    return target


def _nonempty(path):
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def ensure_ldraw(data, env):
    if (data / "ldraw" / "parts").is_dir():
        return
    local = env.get("LOCAL_LDRAW_ZIP")
    if local:
        zip_path = _local_path(local, data)
    else:
        zip_path = data / "complete.zip"
        print(f"Downloading the LDraw parts library from {LDRAW_URL}...")
        download(LDRAW_URL, zip_path)
    print(f"Unpacking the LDraw parts library from {zip_path}...")
    extract_zip(zip_path, data / "ldraw", strip="ldraw")


def ensure_shadow(data, env):
    target = data / "shadow"
    if (target / "parts").is_dir():
        return
    local = env.get("LOCAL_SHADOW")
    if local:
        src = _local_path(local, data)
        print(f"Copying the shadow library from {src}...")
        copy_tree(src, target)
        return
    git = shutil.which("git")
    if git:
        print("Cloning the LDCad shadow library...")
        clone_repo(SHADOW_GIT_URL, target, git=git)
        return
    zip_path = data / "shadow.zip"
    print(f"Downloading the LDCad shadow library from {SHADOW_ZIP_URL}...")
    download(SHADOW_ZIP_URL, zip_path)
    extract_zip(zip_path, target, strip=True)


def ensure_rebrickable(data, env):
    if env.get("NO_REBRICKABLE"):
        return
    local = env.get("LOCAL_REBRICKABLE")
    if local:
        folder = _local_path(local, data)
        for table in TABLES:
            dest = data / f"rebrickable_{table}.csv.gz"
            if _nonempty(dest):
                continue
            _copy_file(folder / dest.name, dest)
        return
    todo = [table for table in TABLES if not _nonempty(data / f"rebrickable_{table}.csv.gz")]
    if todo:
        print(f"Fetching {len(todo)} missing Rebrickable tables...")
    for table in todo:
        dest = data / f"rebrickable_{table}.csv.gz"
        try:
            download(REBRICKABLE_URL.format(table=table), dest)
        except Exception:
            print(f"could not fetch Rebrickable's {table} table (the tools work without it)")


def summary(data):
    def count(directory):
        try:
            return sum(1 for _ in directory.iterdir())
        except OSError:
            return 0
    return (f"LDraw: {count(data / 'ldraw' / 'parts')} part files; "
            f"shadow: {count(data / 'shadow' / 'parts')} files; "
            f"Rebrickable tables: {len(list(data.glob('rebrickable_*.csv.gz')))} of 8")


def bootstrap(root=None, env=None):
    """Fetch into root/data whatever is missing. root defaults to the repository checkout containing this script."""
    root = Path(root) if root is not None else Path(__file__).resolve().parents[1]
    env = os.environ if env is None else env
    data = root / "data"
    data.mkdir(parents=True, exist_ok=True)
    for left in [*data.glob(".ldraw-*"), *data.glob(".shadow-*")]:
        if time.time() - left.stat().st_mtime > 3600:              # (of a run that was killed, not one going on now)
            _remove(left)
    ensure_ldraw(data, env)
    ensure_shadow(data, env)
    ensure_rebrickable(data, env)
    print(summary(data))
    return data


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")                   # (a folder's name the console cannot write)
    bootstrap()


if __name__ == "__main__":
    main()
