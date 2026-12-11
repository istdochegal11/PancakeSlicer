import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

MARKER = "pancake-spike-seed:"

VENDORS = [
    {"name": "Snapmaker", "empty_spool_weight": 140},
    {"name": "Polymaker", "empty_spool_weight": 140},
    {"name": "Prusament", "empty_spool_weight": 201},
    {"name": "Bambu Lab", "empty_spool_weight": 250},
    {"name": "eSUN", "empty_spool_weight": 224},
]

FILAMENTS = {
    "snapspeed-yellow": {"vendor": "Snapmaker", "name": "SnapSpeed PLA Yellow", "material": "PLA",
                         "color_hex": "F4C032", "density": 1.24, "weight": 1000, "spool_weight": 140,
                         "price": 22.99, "settings_extruder_temp": 220, "settings_bed_temp": 60},
    "snapspeed-red": {"vendor": "Snapmaker", "name": "SnapSpeed PLA Red", "material": "PLA",
                      "color_hex": "E72F1D", "density": 1.24, "weight": 1000, "spool_weight": 140,
                      "price": 22.99, "settings_extruder_temp": 220, "settings_bed_temp": 60},
    "polyterra-white": {"vendor": "Polymaker", "name": "PolyTerra PLA Cotton White", "material": "PLA",
                        "color_hex": "E2DEDB", "density": 1.31, "weight": 1000, "spool_weight": 140,
                        "price": 19.99, "settings_extruder_temp": 210, "settings_bed_temp": 55},
    "prusament-petg-black": {"vendor": "Prusament", "name": "PETG Jet Black", "material": "PETG",
                             "color_hex": "16181B", "density": 1.27, "weight": 1000, "spool_weight": 201,
                             "price": 29.99, "settings_extruder_temp": 250, "settings_bed_temp": 85},
    "bambu-matte-ice-blue": {"vendor": "Bambu Lab", "name": "PLA Matte Ice Blue", "material": "PLA",
                             "color_hex": "A3D8E1", "density": 1.32, "weight": 1000, "spool_weight": 250,
                             "price": 24.99, "settings_extruder_temp": 220, "settings_bed_temp": 65},
    "esun-petg-orange": {"vendor": "eSUN", "name": "PETG Solid Orange", "material": "PETG",
                         "color_hex": "F26B1D", "density": 1.27, "weight": 1000, "spool_weight": 224,
                         "price": 21.49, "settings_extruder_temp": 240, "settings_bed_temp": 80},
}

SPOOLS = [
    {"key": "u1-t1", "filament": "snapspeed-yellow", "remaining_weight": 812.0, "location": "Snapmaker U1 T1",
     "lot_nr": "SM2611-0412", "first_used": "2026-11-20T09:14:00Z", "last_used": "2026-12-09T18:22:00Z"},
    {"key": "u1-t2", "filament": "snapspeed-red", "remaining_weight": 455.5, "location": "Snapmaker U1 T2",
     "lot_nr": "SM2610-1187", "first_used": "2026-11-02T15:40:00Z", "last_used": "2026-12-09T18:22:00Z"},
    {"key": "u1-t3", "filament": "polyterra-white", "remaining_weight": 930.0, "location": "Snapmaker U1 T3",
     "lot_nr": "PT-260917", "first_used": "2026-12-01T11:05:00Z", "last_used": "2026-12-08T21:47:00Z"},
    {"key": "u1-t4", "filament": "prusament-petg-black", "remaining_weight": 640.0, "location": "Snapmaker U1 T4",
     "lot_nr": "PETG-2609-03", "first_used": "2026-10-11T08:30:00Z", "last_used": "2026-12-05T13:10:00Z"},
    {"key": "shelf-ice-blue", "filament": "bambu-matte-ice-blue", "remaining_weight": 1000.0, "location": "Shelf A"},
    {"key": "shelf-orange", "filament": "esun-petg-orange", "remaining_weight": 118.0, "location": "Shelf A",
     "first_used": "2026-06-14T10:00:00Z", "last_used": "2026-11-28T16:35:00Z"},
    {"key": "drybox-black", "filament": "prusament-petg-black", "remaining_weight": 1000.0, "location": "Dry box"},
    {"key": "archived-yellow", "filament": "snapspeed-yellow", "remaining_weight": 0.0, "location": "Bin",
     "first_used": "2026-08-01T09:00:00Z", "last_used": "2026-11-19T22:15:00Z", "archived": True},
]


class Spoolman:
    def __init__(self, url):
        self.base = url.rstrip("/") + "/api/v1"

    def call(self, method, path, body=None, query=None):
        url = self.base + path + ("?" + urllib.parse.urlencode(query) if query else "")
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(url, data=data, method=method,
                                         headers={"Accept": "application/json", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:500]
            raise SystemExit(f"{method} {url} failed with HTTP {exc.code}: {detail}") from None
        return json.loads(raw) if raw else None

    def wait(self, seconds):
        deadline = time.monotonic() + seconds
        while True:
            try:
                return self.call("GET", "/health")
            except (OSError, ValueError) as exc:
                if time.monotonic() >= deadline:
                    raise SystemExit(f"Spoolman at {self.base} did not answer: {exc}") from None
                time.sleep(2)


def ensure_vendors(api):
    known = {v["name"]: v for v in api.call("GET", "/vendor")}
    for vendor in VENDORS:
        if vendor["name"] not in known:
            known[vendor["name"]] = api.call("POST", "/vendor", vendor)
            print(f"vendor   created  {known[vendor['name']]['id']:>3}  {vendor['name']}")
        else:
            print(f"vendor   exists   {known[vendor['name']]['id']:>3}  {vendor['name']}")
    return {name: v["id"] for name, v in known.items()}


def ensure_filaments(api, vendor_ids):
    existing = api.call("GET", "/filament")
    ids = {}
    for key, spec in FILAMENTS.items():
        vendor_id = vendor_ids[spec["vendor"]]
        found = next((f for f in existing if f.get("name") == spec["name"]
                      and (f.get("vendor") or {}).get("id") == vendor_id), None)
        if found is None:
            body = {k: v for k, v in spec.items() if k != "vendor"}
            body.update(vendor_id=vendor_id, diameter=1.75)
            found = api.call("POST", "/filament", body)
            print(f"filament created  {found['id']:>3}  {spec['vendor']} {spec['name']}")
        else:
            print(f"filament exists   {found['id']:>3}  {spec['vendor']} {spec['name']}")
        ids[key] = found["id"]
    return ids


def ensure_spools(api, filament_ids):
    existing = api.call("GET", "/spool", query={"allow_archived": "true"})
    by_marker = {str(s.get("comment") or ""): s for s in existing}
    for spec in SPOOLS:
        marker = MARKER + spec["key"]
        found = by_marker.get(marker)
        if found is not None:
            print(f"spool    exists   {found['id']:>3}  {spec['key']}")
            continue
        body = {k: v for k, v in spec.items() if k not in ("key", "filament")}
        body.update(filament_id=filament_ids[spec["filament"]], comment=marker)
        created = api.call("POST", "/spool", body)
        print(f"spool    created  {created['id']:>3}  {spec['key']}")


def summary(api):
    print()
    print(f"{'id':>3}  {'filament':<38} {'colour':<7} {'left g':>7}  {'location':<16} archived")
    for spool in sorted(api.call("GET", "/spool", query={"allow_archived": "true"}), key=lambda s: s["id"]):
        filament = spool.get("filament") or {}
        name = f"{(filament.get('vendor') or {}).get('name', '')} {filament.get('name', '')}".strip()
        remaining = spool.get("remaining_weight")
        left = f"{remaining:.1f}" if isinstance(remaining, (int, float)) else "-"
        print(f"{spool['id']:>3}  {name:<38} {filament.get('color_hex') or '':<7} {left:>7}  "
              f"{spool.get('location') or '':<16} {spool.get('archived')}")


def main():
    parser = argparse.ArgumentParser(description="Seed a Spoolman instance with a few demo spools.")
    parser.add_argument("--url", default=os.environ.get("SPOOLMAN_URL", "http://localhost:7912"))
    parser.add_argument("--wait", type=float, default=60.0, help="seconds to wait for Spoolman to answer")
    args = parser.parse_args()
    api = Spoolman(args.url)
    api.wait(args.wait)
    vendor_ids = ensure_vendors(api)
    filament_ids = ensure_filaments(api, vendor_ids)
    ensure_spools(api, filament_ids)
    summary(api)
    return 0


if __name__ == "__main__":
    sys.exit(main())
