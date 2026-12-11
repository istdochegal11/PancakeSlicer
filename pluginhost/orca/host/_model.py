import enum
import itertools
import math
import sys
import threading
from array import array

from .. import _runtime

_ids = itertools.count(1)
DBL_MAX = sys.float_info.max


def next_id():
    return next(_ids)


def _numpy():
    try:
        import numpy
    except ImportError:
        return None
    return numpy


class ModelVolumeType(enum.IntEnum):
    Invalid = -1
    ModelPart = 0
    NegativeVolume = 1
    ParameterModifier = 2
    SupportBlocker = 3
    SupportEnforcer = 4
    PreciseSeamCenter = 5
    PreciseSeamLeft = 6
    PreciseSeamRight = 7
    PreciseSeamEnforced = 8
    PreciseSeamBlocked = 9
    PreciseSeamNeutral = 10


VOLUME_TYPES = {
    "normal_part": ModelVolumeType.ModelPart, "negative_part": ModelVolumeType.NegativeVolume, "modifier_part": ModelVolumeType.ParameterModifier,
    "support_enforcer": ModelVolumeType.SupportEnforcer, "support_blocker": ModelVolumeType.SupportBlocker,
    "precise_seam_center": ModelVolumeType.PreciseSeamCenter, "precise_seam_left": ModelVolumeType.PreciseSeamLeft,
    "precise_seam_right": ModelVolumeType.PreciseSeamRight, "precise_seam_enforced": ModelVolumeType.PreciseSeamEnforced,
    "precise_seam_blocked": ModelVolumeType.PreciseSeamBlocked, "precise_seam_neutral": ModelVolumeType.PreciseSeamNeutral,
}


def volume_type_from_string(text):
    return VOLUME_TYPES.get(text, ModelVolumeType.ModelPart)


IDENTITY = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)


def mat_mul(a, b):
    return tuple(sum(a[r * 4 + k] * b[k * 4 + c] for k in range(4)) for r in range(4) for c in range(4))


def _lin(m):
    return [[m[0], m[1], m[2]], [m[4], m[5], m[6]], [m[8], m[9], m[10]]]


def _det3(a):
    return (a[0][0] * (a[1][1] * a[2][2] - a[1][2] * a[2][1]) - a[0][1] * (a[1][0] * a[2][2] - a[1][2] * a[2][0])
            + a[0][2] * (a[1][0] * a[2][1] - a[1][1] * a[2][0]))


def _inv3(a):
    d = _det3(a)
    c = [[a[1][1] * a[2][2] - a[1][2] * a[2][1], a[0][2] * a[2][1] - a[0][1] * a[2][2], a[0][1] * a[1][2] - a[0][2] * a[1][1]],
         [a[1][2] * a[2][0] - a[1][0] * a[2][2], a[0][0] * a[2][2] - a[0][2] * a[2][0], a[0][2] * a[1][0] - a[0][0] * a[1][2]],
         [a[1][0] * a[2][1] - a[1][1] * a[2][0], a[0][1] * a[2][0] - a[0][0] * a[2][1], a[0][0] * a[1][1] - a[0][1] * a[1][0]]]
    return [[c[r][k] / d for k in range(3)] for r in range(3)]


def _mm3(a, b):
    return [[sum(a[r][k] * b[k][c] for k in range(3)) for c in range(3)] for r in range(3)]


def _t3(a):
    return [[a[c][r] for c in range(3)] for r in range(3)]


def _polar(a):
    if abs(_det3(a)) < 1e-300:
        return [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]], [row[:] for row in a]
    x = [row[:] for row in a]
    for _ in range(100):
        it = _t3(_inv3(x))
        nxt = [[0.5 * (x[r][c] + it[r][c]) for c in range(3)] for r in range(3)]
        diff = max(abs(nxt[r][c] - x[r][c]) for r in range(3) for c in range(3))
        x = nxt
        if diff < 1e-15:
            break
    return x, _mm3(_t3(x), a)


def rotation_scale(m):
    a = _lin(m)
    if _det3(a) >= 0.0:
        return _polar(a)
    best = None
    for axis in range(3):
        flipped = [row[:] for row in a]
        for r in range(3):
            flipped[r][axis] = -flipped[r][axis]
        rot, scale = _polar(flipped)
        trace = rot[0][0] + rot[1][1] + rot[2][2]
        if best is None or trace > best[0] + 1e-4:
            for r in range(3):
                scale[r][axis] = -scale[r][axis]
            best = (trace, rot, scale)
    return best[1], best[2]


def euler_angles(rot):
    m = [row[:] for row in rot]
    for c in range(3):
        n = math.sqrt(sum(m[r][c] * m[r][c] for r in range(3))) or 1.0
        for r in range(3):
            m[r][c] /= n
    res0 = math.atan2(m[1][0], m[0][0])
    c2 = math.hypot(m[2][2], m[2][1])
    if res0 < 0.0:
        res0 += math.pi
        res1 = math.atan2(-m[2][0], -c2)
    else:
        res1 = math.atan2(-m[2][0], c2)
    s1, c1 = math.sin(res0), math.cos(res0)
    res2 = math.atan2(s1 * m[0][2] - c1 * m[1][2], c1 * m[1][1] - s1 * m[0][1])
    return (res2, res1, res0)


class Transformation:
    __slots__ = ("matrix", "_parts")

    def __init__(self, matrix=IDENTITY):
        self.matrix = tuple(float(v) for v in matrix)
        self._parts = None

    def _decompose(self):
        if self._parts is None:
            rot, scale = rotation_scale(self.matrix)
            self._parts = (euler_angles(rot), tuple(abs(scale[i][i]) for i in range(3)),
                           tuple(scale[i][i] / abs(scale[i][i]) if scale[i][i] else 1.0 for i in range(3)))
        return self._parts

    def offset(self):
        return (self.matrix[3], self.matrix[7], self.matrix[11])

    def rotation(self):
        return self._decompose()[0]

    def scaling_factor(self):
        return self._decompose()[1]

    def mirror(self):
        return self._decompose()[2]

    def is_left_handed(self):
        return _det3(_lin(self.matrix)) < 0


def matrix_out(m):
    np = _numpy()
    rows = [list(m[r * 4:(r + 1) * 4]) for r in range(4)]
    if np is None:
        return rows
    return np.array(rows, dtype=np.float64)


class BoundingBox:
    __slots__ = ("_defined", "_min", "_max")

    def __init__(self, lo=None, hi=None):
        self._defined = lo is not None and hi is not None
        self._min = tuple(float(v) for v in lo) if self._defined else (0.0, 0.0, 0.0)
        self._max = tuple(float(v) for v in hi) if self._defined else (0.0, 0.0, 0.0)

    @property
    def defined(self):
        return self._defined

    @property
    def min(self):
        return self._min

    @property
    def max(self):
        return self._max

    @property
    def size(self):
        return tuple(self._max[i] - self._min[i] for i in range(3))

    @property
    def center(self):
        return tuple(0.5 * (self._min[i] + self._max[i]) for i in range(3))

    @property
    def radius(self):
        return 0.5 * math.sqrt(sum(s * s for s in self.size))

    def __repr__(self):
        if not self._defined:
            return "<orca.host.BoundingBox undefined>"
        return f"<orca.host.BoundingBox min={self._min} max={self._max}>"


def merge_boxes(boxes):
    lo, hi = None, None
    for b in boxes:
        if b is None or not b.defined:
            continue
        if lo is None:
            lo, hi = list(b.min), list(b.max)
        else:
            for i in range(3):
                lo[i] = min(lo[i], b.min[i])
                hi[i] = max(hi[i], b.max[i])
    return BoundingBox(lo, hi) if lo is not None else BoundingBox()


def transform_box(box, m):
    if not box.defined:
        return BoundingBox()
    pts = []
    for x in (box.min[0], box.max[0]):
        for y in (box.min[1], box.max[1]):
            for z in (box.min[2], box.max[2]):
                pts.append(tuple(m[r * 4] * x + m[r * 4 + 1] * y + m[r * 4 + 2] * z + m[r * 4 + 3] for r in range(3)))
    return BoundingBox([min(p[i] for p in pts) for i in range(3)], [max(p[i] for p in pts) for i in range(3)])


class TriangleMesh:
    def __init__(self, vertices, indices):
        self._v = vertices if isinstance(vertices, array) else array("f", vertices)
        self._t = indices if isinstance(indices, array) else array("i", indices)
        self._lock = threading.Lock()
        self._stats = None
        self._boxes = {}

    def _compute(self):
        with self._lock:
            if self._stats is not None:
                return self._stats
            v, t = self._v, self._t
            np = _numpy()
            if len(t) == 0:
                self._stats = {"volume": 0.0, "open_edges": 0, "min": None, "max": None}
                return self._stats
            if np is not None:
                V = np.frombuffer(v, dtype=np.float32).reshape(-1, 3).astype(np.float64)
                T = np.frombuffer(t, dtype=np.int32).reshape(-1, 3)
                a, b, c = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
                volume = float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6.0)
                edges = np.sort(np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), axis=1)
                _, counts = np.unique(edges[:, 0].astype(np.int64) * (len(v) // 3 + 1) + edges[:, 1], return_counts=True)
                # Orca pairs the faces around an edge two by two; an odd count leaves one side open
                open_edges = int((counts % 2 == 1).sum())
                lo, hi = V.min(axis=0).tolist(), V.max(axis=0).tolist()
            else:
                volume = 0.0
                count = {}
                n = len(v) // 3 + 1
                for i in range(0, len(t), 3):
                    i0, i1, i2 = t[i], t[i + 1], t[i + 2]
                    ax, ay, az = v[3 * i0], v[3 * i0 + 1], v[3 * i0 + 2]
                    bx, by, bz = v[3 * i1], v[3 * i1 + 1], v[3 * i1 + 2]
                    cx, cy, cz = v[3 * i2], v[3 * i2 + 1], v[3 * i2 + 2]
                    volume += ax * (by * cz - bz * cy) - ay * (bx * cz - bz * cx) + az * (bx * cy - by * cx)
                    for p, q in ((i0, i1), (i1, i2), (i2, i0)):
                        key = p * n + q if p < q else q * n + p
                        count[key] = count.get(key, 0) + 1
                volume /= 6.0
                open_edges = sum(1 for c in count.values() if c % 2 == 1)
                lo, hi = [min(v[k::3]) for k in range(3)], [max(v[k::3]) for k in range(3)]
            self._stats = {"volume": volume, "open_edges": open_edges, "min": lo, "max": hi}
            return self._stats

    def flip_if_negative(self):
        if self._compute()["volume"] < 0:
            t = self._t
            for i in range(0, len(t), 3):
                t[i], t[i + 1] = t[i + 1], t[i]
            self._stats["volume"] = -self._stats["volume"]

    def vertex_count(self):
        return len(self._v) // 3

    def triangle_count(self):
        return len(self._t) // 3

    def facets_count(self):
        return len(self._t) // 3

    def is_empty(self):
        return len(self._t) == 0

    def vertices(self):
        np = _numpy()
        if np is None:
            v = self._v
            return [[v[i], v[i + 1], v[i + 2]] for i in range(0, len(v), 3)]
        out = np.frombuffer(self._v, dtype=np.float32).reshape(-1, 3) if len(self._v) else np.zeros((0, 3), dtype=np.float32)
        out.flags.writeable = False
        return out

    def triangles(self):
        np = _numpy()
        if np is None:
            t = self._t
            return [[t[i], t[i + 1], t[i + 2]] for i in range(0, len(t), 3)]
        out = np.frombuffer(self._t, dtype=np.int32).reshape(-1, 3) if len(self._t) else np.zeros((0, 3), dtype=np.int32)
        out.flags.writeable = False
        return out

    def face_normals(self):
        np = _numpy()
        v, t = self._v, self._t
        if np is not None:
            if not len(t):
                return np.zeros((0, 3), dtype=np.float32)
            V = np.frombuffer(v, dtype=np.float32).reshape(-1, 3)
            T = np.frombuffer(t, dtype=np.int32).reshape(-1, 3)
            n = np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]])
            norm = np.linalg.norm(n, axis=1, keepdims=True)
            norm[norm == 0] = 1.0
            return (n / norm).astype(np.float32)
        out = []
        for i in range(0, len(t), 3):
            a, b, c = (v[3 * t[i]:3 * t[i] + 3], v[3 * t[i + 1]:3 * t[i + 1] + 3], v[3 * t[i + 2]:3 * t[i + 2] + 3])
            u = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
            w = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
            n = (u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0])
            length = math.sqrt(n[0] * n[0] + n[1] * n[1] + n[2] * n[2]) or 1.0
            out.append([n[0] / length, n[1] / length, n[2] / length])
        return out

    def vertex(self, index):
        index = int(index)
        if index < 0 or index >= len(self._v) // 3:
            raise IndexError("vertex index out of range")
        v = self._v
        return (v[3 * index], v[3 * index + 1], v[3 * index + 2])

    def triangle(self, index):
        index = int(index)
        if index < 0 or index >= len(self._t) // 3:
            raise IndexError("triangle index out of range")
        t = self._t
        return (t[3 * index], t[3 * index + 1], t[3 * index + 2])

    def volume(self):
        return self._compute()["volume"]

    def bounding_box(self):
        s = self._compute()
        return BoundingBox(s["min"], s["max"]) if s["min"] is not None else BoundingBox()

    def is_manifold(self):
        return self._compute()["open_edges"] == 0

    def transformed_bounding_box(self, m):
        key = tuple(m)
        with self._lock:
            hit = self._boxes.get(key)
        if hit is not None:
            return hit
        v, t = self._v, self._t
        if not len(t):
            box = BoundingBox()
        else:
            np = _numpy()
            if np is not None:
                V = np.frombuffer(v, dtype=np.float32).reshape(-1, 3).astype(np.float64)
                M = np.array(m, dtype=np.float64).reshape(4, 4)
                W = V @ M[:3, :3].T + M[:3, 3]
                box = BoundingBox(W.min(axis=0).tolist(), W.max(axis=0).tolist())
            else:
                lo, hi = [DBL_MAX] * 3, [-DBL_MAX] * 3
                rows = [(m[r * 4], m[r * 4 + 1], m[r * 4 + 2], m[r * 4 + 3]) for r in range(3)]
                for i in range(0, len(v), 3):
                    x, y, z = v[i], v[i + 1], v[i + 2]
                    for r, (a, b, c, d) in enumerate(rows):
                        w = a * x + b * y + c * z + d
                        if w < lo[r]:
                            lo[r] = w
                        if w > hi[r]:
                            hi[r] = w
                box = BoundingBox(lo, hi)
        with self._lock:
            self._boxes[key] = box
        return box

    def __repr__(self):
        return f"<orca.host.TriangleMesh vertices={self.vertex_count()} triangles={self.triangle_count()}>"


class _Painted:
    def is_fdm_support_painted(self):
        return any(v.is_fdm_support_painted() for v in self._volumes)

    def is_seam_painted(self):
        return any(v.is_seam_painted() for v in self._volumes)

    def is_mm_painted(self):
        return any(v.is_mm_painted() for v in self._volumes)

    def is_fuzzy_skin_painted(self):
        return any(v.is_fuzzy_skin_painted() for v in self._volumes)


class ModelVolume:
    def __init__(self, name, vtype, mesh, matrix, config, painted, errors):
        self._id = next_id()
        self._name = name
        self._type = vtype
        self._mesh = mesh
        self._trafo = Transformation(matrix)
        self._config = dict(config)
        self._painted = frozenset(painted)
        self._errors = int(errors)
        self._object = None

    @property
    def name(self):
        return self._name

    def id(self):
        return self._id

    def type(self):
        return self._type

    def is_model_part(self):
        return self._type == ModelVolumeType.ModelPart

    def is_modifier(self):
        return self._type == ModelVolumeType.ParameterModifier

    def is_negative_volume(self):
        return self._type == ModelVolumeType.NegativeVolume

    def is_support_enforcer(self):
        return self._type == ModelVolumeType.SupportEnforcer

    def is_support_blocker(self):
        return self._type == ModelVolumeType.SupportBlocker

    def is_support_modifier(self):
        return self._type in (ModelVolumeType.SupportEnforcer, ModelVolumeType.SupportBlocker)

    def is_precise_seam(self):
        return ModelVolumeType.PreciseSeamCenter <= self._type <= ModelVolumeType.PreciseSeamNeutral

    def is_precise_seam_strong(self):
        return ModelVolumeType.PreciseSeamCenter <= self._type <= ModelVolumeType.PreciseSeamRight

    def is_precise_seam_weak(self):
        return ModelVolumeType.PreciseSeamEnforced <= self._type <= ModelVolumeType.PreciseSeamNeutral

    def extruder_id(self):
        for config in (self._config, self._object._config if self._object else {}):
            value = config.get("extruder")
            try:
                number = int(float(value)) if value not in (None, "") else 0
            except ValueError:
                number = 0
            if number:
                return number
        return 1

    def offset(self):
        return self._trafo.offset()

    def rotation(self):
        return self._trafo.rotation()

    def scaling_factor(self):
        return self._trafo.scaling_factor()

    def mirror(self):
        return self._trafo.mirror()

    def matrix(self):
        return matrix_out(self._trafo.matrix)

    def is_left_handed(self):
        return self._trafo.is_left_handed()

    def facets_count(self):
        return self._mesh.facets_count()

    def volume(self):
        return self._mesh.volume()

    def bounding_box(self):
        return self._mesh.bounding_box()

    def is_manifold(self):
        return self._mesh.is_manifold()

    def mesh(self):
        return self._mesh

    def mesh_errors_count(self):
        return self._errors

    def is_fdm_support_painted(self):
        return "supports" in self._painted

    def is_seam_painted(self):
        return "seam" in self._painted

    def is_mm_painted(self):
        return "color" in self._painted

    def is_fuzzy_skin_painted(self):
        return "fuzzy_skin" in self._painted

    def config_keys(self):
        return list(self._config)

    def config_value(self, key):
        return self._config.get(key)

    def __repr__(self):
        return f"<orca.host.ModelVolume {self._name!r}>"


class ModelInstance:
    def __init__(self, matrix, printable=True, assemble=None, offset_to_assembly=(0.0, 0.0, 0.0)):
        self._id = next_id()
        self._trafo = Transformation(matrix)
        self._printable = bool(printable)
        self._assemble = Transformation(assemble) if assemble is not None else None
        self._offset_to_assembly = tuple(float(x) for x in offset_to_assembly)
        self._object = None

    @property
    def printable(self):
        return self._printable

    def id(self):
        return self._id

    def is_printable(self):
        return bool(self._object is not None and self._object._printable and self._printable)

    def offset(self):
        return self._trafo.offset()

    def rotation(self):
        return self._trafo.rotation()

    def scaling_factor(self):
        return self._trafo.scaling_factor()

    def mirror(self):
        return self._trafo.mirror()

    def matrix(self):
        return matrix_out(self._trafo.matrix)

    def is_left_handed(self):
        return self._trafo.is_left_handed()

    def is_assemble_initialized(self):
        return self._assemble is not None

    def _assemble_trafo(self):
        return self._assemble or Transformation()

    def assemble_offset(self):
        return self._assemble_trafo().offset()

    def assemble_rotation(self):
        return self._assemble_trafo().rotation()

    def assemble_matrix(self):
        return matrix_out(self._assemble_trafo().matrix)

    def offset_to_assembly(self):
        return self._offset_to_assembly

    def bounding_box(self):
        if self._object is None:
            return BoundingBox()
        return self._object._instance_box(self)

    def __repr__(self):
        return f"<orca.host.ModelInstance offset={self.offset()}>"


class ModelObject(_Painted):
    def __init__(self, name, volumes, instances, config=None, module_name="", input_file="", printable=True, cut=False, custom_layering=False):
        self._id = next_id()
        self._name = name
        self._volumes = list(volumes)
        self._instances = list(instances)
        self._config = dict(config or {})
        self._module_name = module_name
        self._input_file = input_file
        self._printable = bool(printable)
        self._cut = bool(cut)
        self._custom_layering = bool(custom_layering)
        self._model = None
        self._boxes = {}
        for v in self._volumes:
            v._object = self
        for i in self._instances:
            i._object = self

    @property
    def name(self):
        return self._name

    @property
    def module_name(self):
        return self._module_name

    @property
    def input_file(self):
        return self._input_file

    @property
    def printable(self):
        return self._printable

    def id(self):
        return self._id

    def instance_count(self):
        return len(self._instances)

    def volume_count(self):
        return len(self._volumes)

    def instances(self):
        return list(self._instances)

    def instance(self, index):
        index = int(index)
        if index < 0 or index >= len(self._instances):
            raise IndexError("instance index out of range")
        return self._instances[index]

    def volumes(self):
        return list(self._volumes)

    def volume(self, index):
        index = int(index)
        if index < 0 or index >= len(self._volumes):
            raise IndexError("volume index out of range")
        return self._volumes[index]

    def _instance_box(self, instance):
        key = id(instance)
        box = self._boxes.get(key)
        if box is None:
            m = instance._trafo.matrix
            box = merge_boxes(v._mesh.transformed_bounding_box(mat_mul(m, v._trafo.matrix)) for v in self._volumes if v.is_model_part())
            self._boxes[key] = box
        return box

    def bounding_box(self):
        return merge_boxes(self._instance_box(i) for i in self._instances)

    def raw_mesh_bounding_box(self):
        box = self._boxes.get("raw")
        if box is None:
            box = merge_boxes(v._mesh.transformed_bounding_box(v._trafo.matrix) for v in self._volumes if v.is_model_part())
            self._boxes["raw"] = box
        return box

    def bounding_box_approx(self):
        raw = self.raw_mesh_bounding_box()
        return merge_boxes(transform_box(raw, i._trafo.matrix) for i in self._instances)

    def min_z(self):
        box = self.bounding_box()
        return box.min[2] if box.defined else (DBL_MAX if self._instances else 0.0)

    def max_z(self):
        box = self.bounding_box()
        return box.max[2] if box.defined else (-DBL_MAX if self._instances else 0.0)

    def facets_count(self):
        return sum(v.facets_count() for v in self._volumes if v.is_model_part())

    def parts_count(self):
        return sum(1 for v in self._volumes if v.is_model_part())

    def materials_count(self):
        return 1 if self._volumes else 0

    def mesh_errors_count(self):
        return sum(v.mesh_errors_count() for v in self._volumes)

    def is_multiparts(self):
        return len(self._volumes) > 1

    def is_cut(self):
        return self._cut

    def has_custom_layering(self):
        return self._custom_layering

    def config_keys(self):
        return list(self._config)

    def config_value(self, key):
        return self._config.get(key)

    def __repr__(self):
        return f"<orca.host.ModelObject {self._name!r}>"


class Model:
    def __init__(self, objects, plate_index=0, designer="", design_id=0):
        self._id = next_id()
        self._objects = list(objects)
        self._plate = int(plate_index)
        self._designer = designer
        self._design_id = int(design_id)
        for o in self._objects:
            o._model = self

    def id(self):
        return self._id

    def object_count(self):
        return len(self._objects)

    def object(self, index):
        index = int(index)
        if index < 0 or index >= len(self._objects):
            raise IndexError("model object index out of range")
        return self._objects[index]

    def objects(self):
        return list(self._objects)

    def bounding_box(self):
        return merge_boxes(o.bounding_box() for o in self._objects)

    def bounding_box_approx(self):
        return merge_boxes(o.bounding_box_approx() for o in self._objects)

    def max_z(self):
        return max([0.0] + [o.max_z() for o in self._objects])

    def material_count(self):
        return 0

    def is_fdm_support_painted(self):
        return any(o.is_fdm_support_painted() for o in self._objects)

    def is_seam_painted(self):
        return any(o.is_seam_painted() for o in self._objects)

    def is_mm_painted(self):
        return any(o.is_mm_painted() for o in self._objects)

    def is_fuzzy_skin_painted(self):
        return any(o.is_fuzzy_skin_painted() for o in self._objects)

    def current_plate_index(self):
        return self._plate

    def designer(self):
        return self._designer

    def design_id(self):
        return self._design_id

    def __repr__(self):
        return f"<orca.host.Model objects={len(self._objects)}>"


class Plater:
    def model(self):
        return _runtime.require_backend().model()

    def is_project_dirty(self):
        return _runtime.require_backend().project_dirty()

    def is_presets_dirty(self):
        return _runtime.require_backend().presets_dirty()

    def inside_snapshot_capture(self):
        return False

    def project_path(self):
        return _runtime.require_backend().project_path()

    def export_3mf_copy(self, path):
        if not isinstance(path, str):
            raise TypeError("export_3mf_copy(): incompatible function arguments; path must be a str")
        return _runtime.require_backend().export_3mf_copy(path)

    def __repr__(self):
        return "<orca.host.Plater>"
