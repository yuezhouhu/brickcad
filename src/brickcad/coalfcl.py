"""coal's collision queries, from whichever library is installed.

brickcad asks `coal` for collisions and distances between triangle meshes (and boxes). coal has wheels for Linux and
macOS but not for Windows; there python-fcl (the FCL bindings, module `fcl`) is installed instead. This module gives
`coal`: the real coal when it imports, otherwise the calls brickcad makes, over fcl. Which triangles meet, and how far
two meshes are apart, the two libraries answer alike. The point of a contact they do not: fcl's can be some LDU from
coal's, and whether a contact is a joint's own is decided by where it is (of 130 models checked, 52 were told
something else with fcl's points, sound ones that they collide). So it is worked out here, as coal does. The adapter's `__version__` names fcl: the disk memos of the two never mix.
"""
from __future__ import annotations

import numpy as np


def _nearest(P: np.ndarray) -> np.ndarray:
    """For n simplices P (n x r x 3, the newest corner last): the weights of their corners at the point nearest the
    origin, 0 for a corner that has no share in it. That point is on a part of the simplex that has the newest corner.
    Written out from the corners' products with each other: this is most of what a contact costs here."""
    n, r = P.shape[:2]
    out = np.zeros((n, r))
    a = r - 1
    if r == 1:
        out[:] = 1.0
        return out
    G = np.einsum("nij,nkj->ikn", P, P)
    g, aa = G[a], G[a, a]
    h = [aa - g[i] for i in range(a)]                                 # (-(corner i - newest) . newest)
    E = [[G[i, k] - g[i] - g[k] + aa for k in range(a)] for i in range(a)]
    # the edges to the newest corner - or that corner, where the edge leads away from the origin
    wi = [np.clip(h[i] / np.where(E[i][i] > 0.0, E[i][i], 1.0), 0.0, 1.0) for i in range(a)]
    if r == 2:
        out[:, 0], out[:, 1] = wi[0], 1.0 - wi[0]
        return out
    d = np.stack([aa - w * h[i] for i, w in enumerate(wi)])           # (squared; what is nearest is square to its part)
    k = d.argmin(0)
    q = np.arange(n)
    best = d[k, q]
    x = np.stack(wi)[k, q]
    out[q, k], out[:, a] = x, 1.0 - x
    for i, l in ((0, 1), (0, 2), (1, 2)) if r == 4 else ((0, 1),):    # the faces that have it
        det = E[i][i] * E[l][l] - E[i][l] * E[i][l]
        flat = det <= 1e-14
        det = np.where(flat, 1.0, det)
        x = (E[l][l] * h[i] - E[i][l] * h[l]) / det
        y = (E[i][i] * h[l] - E[i][l] * h[i]) / det
        d = aa - x * h[i] - y * h[l]
        hit = np.nonzero(~flat & (x > 0.0) & (y > 0.0) & (x + y < 1.0) & (d < best - 1e-12 * best - 1e-18))[0]
        if len(hit):
            best[hit] = d[hit]
            out[hit] = 0.0
            out[hit, i], out[hit, l], out[hit, a] = x[hit], y[hit], 1.0 - x[hit] - y[hit]
    if r == 4:                                                        # the origin in it
        ax, ay, az = P[:, 3].T
        e = [(P[:, i, 0] - ax, P[:, i, 1] - ay, P[:, i, 2] - az) for i in range(3)]
        X = []
        for i, l in ((1, 2), (2, 0), (0, 1)):
            (ux, uy, uz), (vx, vy, vz) = e[i], e[l]
            X.append((uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx))
        det = e[0][0] * X[0][0] + e[0][1] * X[0][1] + e[0][2] * X[0][2]
        flat = np.abs(det) < 1e-14
        det = np.where(flat, 1.0, det)
        x, y, z = (-(ax * c[0] + ay * c[1] + az * c[2]) / det for c in X)
        hit = np.nonzero(~flat & (x > 0.0) & (y > 0.0) & (z > 0.0) & (x + y + z < 1.0))[0]
        if len(hit):
            out[hit] = np.stack([x[hit], y[hit], z[hit], 1.0 - x[hit] - y[hit] - z[hit]], 1)
    return out


def meeting_points(A: np.ndarray, B: np.ndarray, tol: float = 1e-6) -> np.ndarray:
    """For pairs of triangles that meet, A[k] with B[k] (n x 3 x 3): the point coal gives each contact. It is a point
    of both, on the line they cross in; which one, comes of the way its GJK takes from the triangles' middles to
    where they meet - the same steps are taken here, all pairs at once."""
    n = len(A)
    kk = np.arange(n)
    ray = (A.sum(1) - B.sum(1)) / 3.0
    ray[np.linalg.norm(ray, axis=1) < tol] = (-1.0, 0.0, 0.0)
    ia, ib = np.zeros((n, 4), int), np.zeros((n, 4), int)
    rank, wt = np.zeros(n, int), np.zeros((n, 4))
    live = np.ones(n, bool)
    alpha = np.zeros(n)
    for it in range(128):
        k = kk[live]
        if not len(k):
            break
        d = ray[k]
        rl = np.linalg.norm(d, axis=1)
        a = np.einsum("nj,nkj->nk", d, A[k]).argmin(1)
        b = np.einsum("nj,nkj->nk", d, B[k]).argmax(1)
        w = A[k, a] - B[k, b]
        alpha[k] = np.maximum(alpha[k], (d * w).sum(1) / rl)
        stop = (rl - alpha[k] <= tol * np.maximum(rl, 1.0)) if it else np.zeros(len(k), bool)
        live[k[stop]] = False
        k, a, b = k[~stop], a[~stop], b[~stop]
        ia[k, rank[k]], ib[k, rank[k]] = a, b
        rank[k] += 1
        for r in (1, 2, 3, 4):
            q = k[rank[k] == r]
            if not len(q):
                continue
            P = A[q[:, None], ia[q, :r]] - B[q[:, None], ib[q, :r]]
            x = _nearest(P)
            ray[q] = (x[..., None] * P).sum(1)
            keep = np.argsort(x <= 0.0, axis=1, kind="stable")        # (the corners with a share, in their order)
            wt[q] = 0.0
            wt[q[:, None], np.arange(r)] = np.take_along_axis(x, keep, 1)
            ia[q[:, None], np.arange(r)] = np.take_along_axis(ia[q, :r], keep, 1)
            ib[q[:, None], np.arange(r)] = np.take_along_axis(ib[q, :r], keep, 1)
            rank[q] = (x > 0.0).sum(1)
            live[q[(rank[q] == 4) | (np.linalg.norm(ray[q], axis=1) < tol)]] = False
    return ((A[kk[:, None], ia] + B[kk[:, None], ib]) * wt[..., None]).sum(1) / 2.0


def _crossing(a, b):
    """A point both triangles have - the middle of the line they cross in - or None (in one plane). In plain
    numbers: it is asked for one pair at a time, tens of thousands of times."""
    a, b = a.tolist(), b.tolist()

    def cut(s, t):
        (x0, y0, z0), (x1, y1, z1), (x2, y2, z2) = t
        ux, uy, uz, vx, vy, vz = x1 - x0, y1 - y0, z1 - z0, x2 - x0, y2 - y0, z2 - z0
        n = (uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx)
        h = [(q[0] - x0) * n[0] + (q[1] - y0) * n[1] + (q[2] - z0) * n[2] for q in s]
        out = []
        for i, j in ((0, 1), (1, 2), (2, 0)):
            if (h[i] < 0.0) != (h[j] < 0.0):
                f = h[i] / (h[i] - h[j])
                out.append([s[i][c] + f * (s[j][c] - s[i][c]) for c in range(3)])
        return out
    ends = cut(a, b) + cut(b, a)
    if len(ends) != 4:
        return None
    c = max(range(3), key=lambda i: max(e[i] for e in ends) - min(e[i] for e in ends))
    ends.sort(key=lambda e: e[c])
    return np.array([(p + q) / 2.0 for p, q in zip(ends[1], ends[2])])


try:
    import coal
except ImportError:
    try:
        import fcl as _fcl
    except ImportError as e:
        raise ImportError("brickcad's collisions need the coal library (Linux and macOS: pip install 'coal>=3') or, "
                          "on Windows, python-fcl (pip install 'python-fcl>=0.7.0.8')") from e
    import types

    class BVHModelOBBRSS(_fcl.BVHModel):
        """A triangle mesh, built with coal's four calls (fcl takes the corners and the triangles in one)."""

        def beginModel(self, num_tris=0, num_vertices=0):
            self._verts = self._tris = None

        def addVertices(self, verts):
            self._verts = verts

        def addTriangles(self, tris):
            self._tris = tris

        def endModel(self):
            super().beginModel(len(self._tris), len(self._verts))
            super().addSubModel(self._verts, self._tris)
            return super().endModel()

        def corners(self, which) -> np.ndarray:
            return self._verts[self._tris[which]]

    class CollisionObject(_fcl.CollisionObject):
        def __init__(self, geom, tf=None):
            # (fcl takes both when the object is made, before this)
            self.shape = geom

    class CollisionResult(_fcl.CollisionResult):
        pair, most = None, 1

        def isCollision(self):
            return self.is_collision

        def points(self):
            """The points of the contacts, where coal has them (worked out when asked for: before either object is
            moved again). Of a box and a mesh: none, as coal has none unless asked."""
            got = self.contacts
            if not got:
                return []
            a, b = self.pair
            if not (isinstance(a.shape, BVHModelOBBRSS) and isinstance(b.shape, BVHModelOBBRSS)):
                return [np.full(3, np.nan) for _ in got]
            A = a.shape.corners([c.b1 for c in got]) @ a.getRotation().T + a.getTranslation()
            B = b.shape.corners([c.b2 for c in got]) @ b.getRotation().T + b.getTranslation()
            if len(got) == 1 and self.most == 1:
                # (the first pair found, and that is not the same pair in the two libraries: any point of it will do)
                p = _crossing(A[0], B[0])
                if p is not None:
                    return [p]
            return list(meeting_points(A, B))

        def getContacts(self):
            return [types.SimpleNamespace(pos=p) for p in self.points()]

    def collide(oa, ob, request, result):
        # (never asked for fcl's own points: they are not used, and it would list a pair of triangles once for each)
        request.enable_contact = False
        result.pair, result.most = (oa, ob), request.num_max_contacts
        return _fcl.collide(oa, ob, request, result)

    coal = types.SimpleNamespace(
        BVHModelOBBRSS=BVHModelOBBRSS, Transform3s=_fcl.Transform, CollisionObject=CollisionObject, Box=_fcl.Box,
        CollisionRequest=_fcl.CollisionRequest, CollisionResult=CollisionResult,
        DistanceRequest=_fcl.DistanceRequest, DistanceResult=_fcl.DistanceResult,
        collide=collide, distance=_fcl.distance, __version__=f"fcl-{getattr(_fcl, '__version__', '')}")


def points(result) -> list:
    """The points of a collision's contacts."""
    if hasattr(result, "points"):
        return result.points()
    return [np.array(c.pos) for c in result.getContacts()]
