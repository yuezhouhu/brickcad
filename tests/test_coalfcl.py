"""The collision library behind brickcad.coalfcl: coal, or python-fcl under coal's names (Windows)."""
import builtins
import importlib.util
from pathlib import Path

import numpy as np
import pytest

from brickcad import coalfcl

BOX = np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)], float)
FACES = np.array([[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1],
                  [2, 3, 7], [2, 7, 6], [0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]])


def _over_fcl(monkeypatch):
    """coalfcl as it is where coal is not installed."""
    pytest.importorskip("fcl")
    real = builtins.__import__

    def no_coal(name, *a, **k):
        if name == "coal":
            raise ImportError("no coal here")
        return real(name, *a, **k)
    spec = importlib.util.spec_from_file_location("coalfcl_over_fcl", Path(coalfcl.__file__))
    mod = importlib.util.module_from_spec(spec)
    with monkeypatch.context() as mp:
        mp.setattr(builtins, "__import__", no_coal)
        spec.loader.exec_module(mod)
    assert mod.coal.__version__.startswith("fcl-")
    return mod.coal


@pytest.fixture(params=["installed", "fcl"])
def lib(request, monkeypatch):
    return coalfcl.coal if request.param == "installed" else _over_fcl(monkeypatch)


def _mesh(lib, tris):
    v = np.ascontiguousarray(tris, float).reshape(-1, 3)
    m = lib.BVHModelOBBRSS()
    m.beginModel(len(v) // 3, len(v))
    m.addVertices(v)
    m.addTriangles(np.arange(len(v), dtype=np.int64).reshape(-1, 3))
    m.endModel()
    return m


def _at(lib, geom, *t, R=None):
    return lib.CollisionObject(geom, lib.Transform3s(np.eye(3) if R is None else R, np.array(t, float)))


def _contacts(lib, a, b, most=1):
    req, res = lib.CollisionRequest(), lib.CollisionResult()
    req.num_max_contacts, req.enable_contact = most, most > 1
    lib.collide(a, b, req, res)
    return res.isCollision(), [np.array(c.pos) for c in res.getContacts()]


def test_meshes_hit_miss_and_move(lib):
    cube = _mesh(lib, BOX[FACES])
    a, b = lib.CollisionObject(cube, lib.Transform3s()), _at(lib, cube, 1.5, 0.3, 0.2)
    hit, pts = _contacts(lib, a, b)
    assert hit and len(pts) == 1 and np.all(np.abs(pts[0]) <= 2.6)
    assert 1 < len(_contacts(lib, a, b, 5)[1]) <= 5
    b.setTransform(lib.Transform3s(np.eye(3), np.array([5.0, 0, 0])))
    assert _contacts(lib, a, b) == (False, [])
    assert lib.distance(a, b, lib.DistanceRequest(), lib.DistanceResult()) == pytest.approx(3.0)


def test_a_box_against_a_mesh(lib):
    cube = _at(lib, _mesh(lib, BOX[FACES]), 0, 0, 0)
    assert _contacts(lib, _at(lib, lib.Box(2.0, 2.0, 2.0), 1.9, 0, 0), cube)[0]
    assert not _contacts(lib, _at(lib, lib.Box(2.0, 2.0, 2.0), 2.1, 0, 0), cube)[0]


def test_both_libraries_give_the_same_answers(monkeypatch):
    coal, fcl = pytest.importorskip("coal"), _over_fcl(monkeypatch)
    rng = np.random.default_rng(3)
    soups = [rng.uniform(-20, 20, (n, 1, 3)) + rng.uniform(-3, 3, (n, 3, 3)) for n in (12, 80, 400)]
    ma, mb = [_mesh(coal, s) for s in soups], [_mesh(fcl, s) for s in soups]
    hits = same = points = 0
    for _ in range(400):
        i, j = rng.integers(3, size=2)
        R, _r = np.linalg.qr(rng.normal(size=(3, 3)))
        R *= np.sign(np.linalg.det(R))
        t = rng.uniform(-45, 45, 3)
        ans = []
        for lib, m in ((coal, ma), (fcl, mb)):
            a, b = _at(lib, m[i], 0, 0, 0), _at(lib, m[j], *t, R=R)
            ans.append((_contacts(lib, a, b), _contacts(lib, a, b, 200),
                        lib.distance(a, b, lib.DistanceRequest(), lib.DistanceResult())))
        (h1, p1), (h2, p2) = ans[0][0], ans[1][0]
        # (which of several meeting triangles is found first is each library's own affair)
        assert h1 == h2 and len(p1) == len(p2)
        a1, a2 = (np.array(p).reshape(-1, 3) for p in (ans[0][1][1], ans[1][1][1]))
        assert len(a1) == len(a2)
        if 0 < len(a1) < 200:                         # (all of them listed: the same points, in any order)
            near = np.linalg.norm(a1[:, None] - a2[None], axis=2).min(1)
            same += int((near < 1e-3).sum())
            points += len(a1)
        assert ans[0][2] == pytest.approx(ans[1][2], abs=1e-9)
        hits += h1
    assert 20 < hits < 380
    assert points > 300 and same / points > 0.98      # (a few are ties, settled by rounding)
