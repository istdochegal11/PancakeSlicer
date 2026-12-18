import math
import os
import tempfile

import numpy as np


def load_mesh(path):
    import trimesh

    ext = path.lower().rsplit(".", 1)[-1]
    if ext in ("step", "stp"):
        from build123d import export_stl, import_step

        shape = import_step(path)
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "shape.stl")
            export_stl(shape, out, tolerance=0.02, angular_tolerance=0.15)
            mesh = trimesh.load(out, force="mesh")
    else:
        mesh = trimesh.load(path, force="mesh")
    if not isinstance(mesh, trimesh.Trimesh) or len(mesh.faces) == 0:
        raise ValueError(f"{path}: no triangles found")
    return mesh


def bodies(mesh):
    import trimesh

    if len(mesh.faces) == 0:
        return 0
    groups = trimesh.graph.connected_components(mesh.face_adjacency, nodes=np.arange(len(mesh.faces)))
    return len(groups)


def overhang(mesh, angle=45.0, base_tol=0.3):
    normals = mesh.face_normals
    centroids = mesh.triangles_center
    zmin = mesh.bounds[0][2]
    limit = -math.cos(math.radians(angle))
    down = normals[:, 2] < limit
    lifted = centroids[:, 2] > zmin + base_tol
    areas = mesh.area_faces
    over = float(areas[down & lifted].sum())
    base = float(areas[(normals[:, 2] < -0.985) & (centroids[:, 2] <= zmin + 0.05)].sum())
    return over, base


def analyse(mesh, bed=None):
    ext = mesh.extents
    over, base = overhang(mesh)
    info = {
        "triangles": int(len(mesh.faces)),
        "size_mm": [round(float(v), 3) for v in ext],
        "min_mm": [round(float(v), 3) for v in mesh.bounds[0]],
        "max_mm": [round(float(v), 3) for v in mesh.bounds[1]],
        "watertight": bool(mesh.is_watertight),
        "winding_consistent": bool(mesh.is_winding_consistent),
        "bodies": bodies(mesh),
        "surface_mm2": round(float(mesh.area), 1),
        "volume_cm3": round(float(mesh.volume) / 1000.0, 3) if mesh.is_watertight else None,
        "overhang_mm2_over_45deg": round(over, 1),
        "bed_contact_mm2": round(base, 1),
    }
    if info["volume_cm3"] is not None:
        info["pla_grams_at_100pct"] = round(info["volume_cm3"] * 1.24, 1)
    if bed:
        bx, by, bz = bed
        fits_xy = (ext[0] <= bx and ext[1] <= by) or (ext[1] <= bx and ext[0] <= by)
        info["fits_bed"] = bool(fits_xy and ext[2] <= bz)
        info["bed_mm"] = list(bed)
    return info


def stable_poses(mesh, top=6):
    import trimesh

    transforms, probs = trimesh.poses.compute_stable_poses(mesh, n_samples=1, threshold=0.0)
    out = []
    for tf, prob in list(zip(transforms, probs))[: max(top * 3, 12)]:
        m = mesh.copy()
        m.apply_transform(tf)
        over, base = overhang(m)
        out.append({"transform": tf, "probability": float(prob), "overhang": over, "contact": base, "height": float(m.extents[2])})
    out.sort(key=lambda p: (round(p["overhang"], -1), -p["contact"], p["height"]))
    return out[:top]
