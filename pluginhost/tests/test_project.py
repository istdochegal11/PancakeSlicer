"""3MF reading for orca.host.model(): the numpy fast path must match the expat path or step aside.

Run from pluginhost/: python -m unittest discover -s tests
"""
import io
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pancake_pluginhost import project  # noqa: E402

try:
    import numpy  # noqa: F401
except ImportError:
    numpy = None

V = '<vertex x="0" y="0" z="0"/><vertex x="1e1" y="0" z="0"/><vertex x="0" y="1.5E-1" z="0"/><vertex x="0" y="0" z="-2.5e+00"/>'
V2 = '<vertex x="5" y="5" z="5"/><vertex x="6" y="5" z="5"/><vertex x="5" y="6" z="5"/><vertex x="5" y="5" z="6"/>'
T = '<triangle v1="0" v2="2" v3="1"/>\n<triangle v1="0" v2="1" v3="3"/><triangle v1="1" v2="2" v3="3"/><triangle v1="0" v2="3" v3="2"/>'


def mesh(v, t, p=""):
    return f"<{p}mesh>\n<{p}vertices>{v}</{p}vertices>\n<{p}triangles>{t}</{p}triangles></{p}mesh>"


def model(objects, ns=False):
    p = "m:" if ns else ""
    xmlns = ('xmlns:m' if ns else 'xmlns') + '="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"'
    body = "".join(f'<{p}object id="{i}" type="model">{o}</{p}object>' for i, o in enumerate(objects, 1))
    items = "".join(f'<{p}item objectid="{i}"/>' for i in range(1, len(objects) + 1))
    return (f'<?xml version="1.0"?><{p}model unit="millimeter" {xmlns}><{p}resources>{body}</{p}resources>'
            f'<{p}build>{items}</{p}build></{p}model>').encode()


CASES = {
    "plain": (model([mesh(V, T)]), 1),
    "painted": (model([mesh(V, T.replace('v3="1"/>', 'v3="1" paint_color="4"/>'))]), 1),
    "extra triangle attributes": (model([mesh(V, T.replace('v3="1"/>', 'v3="1" pid="1" p1="0"/>'))]), 1),
    "later vertex reordered": (model([mesh(V.replace('<vertex x="0" y="1.5E-1" z="0"/>', '<vertex y="1.5E-1" x="0" z="0"/>'), T)]), 0),
    "triangle attributes reordered": (model([mesh(V, T.replace('v1="0" v2="2" v3="1"', 'v2="2" v1="0" v3="1"'))]), 0),
    "index out of range": (model([mesh(V, T.replace('v3="1"/>', 'v3="9"/>', 1))]), 0),
    "self-closing mesh before a real one": (model(["<mesh />", mesh(V2, T)]), 1),
    "mesh inside a comment": (model([mesh(V, T)]).replace(b"<resources>", b"<resources><!-- <mesh> -->"), 0),
    "comment inside a mesh": (model([mesh(V, T).replace("<triangles>", "<!-- c --><triangles>")]), 0),
    "two objects": (model([mesh(V, T), mesh(V2, T)]), 2),
    "namespace prefix": (model([mesh(V, T, "m:")], ns=True), 0),
}


def read(xml, fast):
    mf = project._ModelFile("3D/3dmodel.model")
    if not fast:
        mf._prefetch = lambda data: data
    mf.parse(xml)
    return {k: (list(o["v"]), list(o["t"]), sorted(o["paint"])) for k, o in mf.objects.items()}, len(mf._meshes)


class FastPathTest(unittest.TestCase):
    def test_matches_expat(self):
        for name, (xml, fast_meshes) in CASES.items():
            with self.subTest(name):
                slow, _ = read(xml, fast=False)
                fast, used = read(xml, fast=True)
                self.assertEqual(fast, slow)
                self.assertEqual(used, fast_meshes if numpy is not None else 0)
                self.assertTrue(all(len(v) for v, _, _ in slow.values() if v) or name.startswith("self-closing"))

    def test_namespace_prefix_reads_geometry(self):
        objects, _ = read(CASES["namespace prefix"][0], fast=False)
        self.assertEqual(len(objects[1][0]), 12)
        self.assertEqual(len(objects[1][1]), 12)

    def test_painting_detected(self):
        objects, _ = read(CASES["painted"][0], fast=True)
        self.assertEqual(objects[1][2], ["color"])


class UnpackBudgetTest(unittest.TestCase):
    def test_refuses_archives_that_unpack_too_far(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("3D/3dmodel.model", model([mesh(V, T)]) + b" " * 4096)
        with tempfile.NamedTemporaryFile(suffix=".3mf", delete=False) as fh:
            fh.write(data.getvalue())
        old = project.MAX_UNPACKED
        try:
            project.MAX_UNPACKED = 1024
            with self.assertRaises(ValueError):
                project.parse_3mf(fh.name)
            project.MAX_UNPACKED = old
            self.assertEqual(project.parse_3mf(fh.name).object_count(), 1)
        finally:
            project.MAX_UNPACKED = old
            os.remove(fh.name)


if __name__ == "__main__":
    unittest.main()
