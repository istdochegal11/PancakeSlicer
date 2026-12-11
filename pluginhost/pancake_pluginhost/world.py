from collections import ChainMap
import re

from orca.host._presets import Preset, PresetBundle, PresetCollection, PresetType

QUOTE_CHARS = set(' ;\t\\"\r\n')


def escape_strings(values):
    out = []
    for v in values:
        v = str(v)
        if (len(values) == 1 and v == "") or any(c in QUOTE_CHARS for c in v):
            out.append('"' + v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r") + '"')
        else:
            out.append(v)
    return ";".join(out)


def unescape_strings(text):
    text = "" if text is None else str(text)
    if text == "":
        return []
    out, i, n = [], 0, len(text)
    while i <= n:
        if i < n and text[i] == '"':
            i += 1
            buf = []
            while i < n and text[i] != '"':
                if text[i] == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    buf.append({"n": "\n", "r": "\r"}.get(nxt, nxt))
                    i += 2
                else:
                    buf.append(text[i])
                    i += 1
            out.append("".join(buf))
            i += 1
            j = text.find(";", i)
            i = n + 1 if j < 0 else j + 1
        else:
            j = text.find(";", i)
            if j < 0:
                out.append(text[i:])
                break
            out.append(text[i:j])
            i = j + 1
    return out


PROFILE_KINDS = {"process": "process", "filament": "filament", "machine": "printer"}


class Options:
    def __init__(self, types):
        types = types or {}
        self.types = {k: v.get("type", "") if isinstance(v, dict) else v for k, v in types.items()}
        self._raw = {k: v for k, v in types.items() if isinstance(v, dict)}
        self._defaults = None

    def defaults(self, kind):
        """Orca-serialised defaults of every option of one preset kind (process, filament or printer)."""
        if self._defaults is None:
            out = {kind: {} for kind in PROFILE_KINDS.values()}
            for k, v in self._raw.items():
                bucket = out.get(PROFILE_KINDS.get(v.get("profile", "")))
                if bucket is not None and "default" in v:
                    bucket[k] = self.value(k, v["default"])
            self._defaults = out
        return self._defaults.get(kind, {})

    def is_vector(self, key):
        t = self.types.get(key, "")
        return t.endswith("s") and t not in ("String",)

    def is_strings(self, key):
        return self.types.get(key) == "Strings"

    def split(self, key, value):
        if value is None:
            return []
        if self.is_strings(key):
            return unescape_strings(value)
        if self.is_vector(key):
            return [p for p in str(value).split(",")] if str(value) != "" else []
        return [str(value)]

    def join(self, key, values):
        values = ["" if v is None else str(v) for v in values]
        if self.is_strings(key):
            return escape_strings(values)
        if self.is_vector(key):
            return ",".join(values)
        return values[0] if values else ""

    def value(self, key, raw):
        if isinstance(raw, bool):
            return "1" if raw else "0"
        if isinstance(raw, (list, tuple)):
            return self.join(key, [("1" if x else "0") if isinstance(x, bool) else x for x in raw])
        if raw is None:
            return ""
        if isinstance(raw, float) and raw.is_integer():
            return str(int(raw))
        return str(raw)


CONNECTION_KEYS = ("print_host", "host_type", "printhost_apikey", "print_host_webui", "printhost_port")


class WorldView:
    def __init__(self, data, catalog, options, user_files=None):
        self.data = data or {}
        self.catalog = catalog
        self.options = options
        self.user_files = user_files or {}
        lib = self.data.get("library") or {}
        self.lib_printers = [p for p in lib.get("printers") or [] if not p.get("archived")]
        self.lib_filaments = [f for f in lib.get("filaments") or [] if not f.get("archived")]
        self.lib_processes = [p for p in lib.get("processes") or [] if not p.get("archived")]
        self.connections = self.data.get("connections") or {}
        self.bundles = self.data.get("bundles") or {}
        self.colours = self.data.get("colours") or {}
        self.bundle_of = {}
        for bundle, names in self.bundles.items():
            for name, fid in names.items():
                self.bundle_of[fid] = (bundle, name)
        current = self.data.get("current") or {}
        self.printer = next((p for p in self.lib_printers if p.get("id") == current.get("printer")), None) or (self.lib_printers[0] if self.lib_printers else None)
        self.process_ref = current.get("process") or ""
        self._build()

    def _layer(self, kind, config):
        """Like Orca, a preset answers every option of its kind; keys it never sets read as the default."""
        defaults = self.options.defaults(kind)
        return ChainMap(config, defaults) if defaults else config

    def variant_name(self, printer):
        for nozzle in printer.get("nozzles") or []:
            name = self.catalog.variant_by_id.get(nozzle.get("variant", ""))
            if name:
                return name
        return ""

    def filament_name(self, record):
        if record.get("id") in self.bundle_of:
            bundle, name = self.bundle_of[record["id"]]
            if bundle.startswith("user-"):
                return name
            return f"_local/{bundle}/{name}"
        return record.get("name") or record.get("id", "")

    def _values(self, values):
        return {k: self.options.value(k, v) for k, v in (values or {}).items()}

    def _build(self):
        cat = self.catalog
        self.variant = self.variant_name(self.printer) if self.printer else (cat.printer_order[0] if cat.printer_order else "")
        used = {self.variant_name(p) for p in self.lib_printers}
        printers = [Preset(PresetType.Printer, n, self._layer("printer", e["config"]), file=e["file"], is_system=True, is_visible=n in used) for n, e in ((n, cat.printers[n]) for n in cat.printer_order)]
        self.printer_ids = {}
        self.printer_names = {}
        for p in self.lib_printers:
            vname = self.variant_name(p)
            base = cat.printers.get(vname, {}).get("config", {})
            config = {**base, **self._values(p.get("machine"))}
            config["inherits"] = vname
            config["printer_settings_id"] = p.get("name", "")
            conn = self.connections.get(p.get("id"), {})
            for key in CONNECTION_KEYS:
                if conn.get(key):
                    config[key] = str(conn[key])
            printers.append(Preset(PresetType.Printer, p.get("name", ""), self._layer("printer", config), is_user=True, is_visible=True))
            self.printer_ids[p.get("name", "")] = p.get("id")
            self.printer_names[p.get("id")] = p.get("name", "")
        selected_printer = self.printer.get("name", "") if self.printer else self.variant
        self.filament_ids = {}
        self.filament_names = {}
        fil = [Preset(PresetType.Filament, n, self._layer("filament", e["config"]), file=e["file"], is_system=True, is_compatible=cat.compatible(cat.filament_fits, n, self.variant)) for n, e in cat.filaments.items()]
        for f in self.lib_filaments:
            tuning = cat.tuning_for(f.get("product", ""), self.variant)
            base = cat.filaments.get(tuning, {}).get("config", {})
            name = self.filament_name(f)
            config = {**base, **self._values(f.get("settings"))}
            config["inherits"] = tuning
            config["filament_settings_id"] = name
            bundle, source = self.bundle_of.get(f.get("id"), ("", ""))
            path = self.user_files.get((bundle, source), "") if bundle.startswith("user-") else ""
            fil.append(Preset(PresetType.Filament, name, self._layer("filament", config), file=path, is_user=True, bundle_id="" if bundle.startswith("user-") else bundle))
            self.filament_ids[name] = f.get("id")
            self.filament_names[f.get("id")] = name
        slots = (self.printer or {}).get("slots") or []
        self.slot_names = [self.filament_names.get(s.get("filament"), "") for s in slots]
        self.slot_colours = [s.get("colour") or "" for s in slots]
        proc = [Preset(PresetType.Print, n, self._layer("process", e["config"]), file=e["file"], is_system=True, is_compatible=cat.compatible(cat.print_fits, n, self.variant)) for n, e in cat.prints.items()]
        self.process_names = {}
        for p in self.lib_processes:
            tuning = cat.tuning_for(p.get("product", ""), self.variant, "prints") if p.get("product") else ""
            base = cat.prints.get(tuning, {}).get("config", {})
            config = {**base, **self._values(p.get("values"))}
            config["inherits"] = tuning
            config["print_settings_id"] = p.get("name", "")
            proc.append(Preset(PresetType.Print, p.get("name", ""), self._layer("process", config), is_user=True))
            self.process_names[p.get("id")] = p.get("name", "")
        process = self.process_names.get(self.process_ref) or (self.process_ref if self.process_ref in cat.prints else "")
        if not process:
            pconf = cat.printers.get(self.variant, {}).get("config", {})
            wanted = str(pconf.get("default_print_profile", "")).strip('"')
            process = next((n for n in cat.prints if n == wanted or n.startswith(wanted + " @")), "") if wanted else ""
        self.printers = printers
        self.filaments = fil
        self.processes = proc
        self.selected_printer = selected_printer
        self.selected_process = process

    def bundle(self, edits, process_extra=None):
        def edited(presets, name, edit):
            base = next((p for p in reversed(presets) if p.name == name), None)
            if base is None or not edit:
                return None
            return Preset(base.type, base.name, {**base._config, **edit}, file=base.file, is_system=base.is_system, is_user=base.is_user(), is_dirty=True, bundle_id=base.bundle_id, is_visible=base.is_visible, is_compatible=base.is_compatible)

        printers = PresetCollection(self.printers, self.selected_printer, edited(self.printers, self.selected_printer, edits.get("printer")))
        process_edits = {**(process_extra or {}), **(edits.get("process") or {})}
        processes = [Preset(p.type, p.name, {**p._config, **(process_extra or {})}, file=p.file, is_system=p.is_system, is_user=p.is_user(), bundle_id=p.bundle_id, is_visible=p.is_visible, is_compatible=p.is_compatible) if p.name == self.selected_process else p for p in self.processes]
        prints = PresetCollection(processes, self.selected_process, edited(processes, self.selected_process, process_edits))
        first = next((n for n in self.slot_names if n), "")
        fedits = edits.get("filament") or {}
        filaments = PresetCollection(self.filaments, first, edited(self.filaments, first, fedits.get(first)))
        by_name = {}
        for p in self.filaments:
            by_name[p.name] = p
        full = {}
        if prints.get_edited_preset():
            full.update(prints.get_edited_preset()._config)
        slot_configs = [{**(by_name[n]._config if n in by_name else {}), **(fedits.get(n) or {})} for n in self.slot_names]
        keys = set()
        for c in slot_configs:
            keys.update(c)
        for k in keys:
            if self.options.is_vector(k):
                firsts = []
                for c in slot_configs:
                    parts = self.options.split(k, c.get(k))
                    firsts.append(parts[0] if parts else "")
                full[k] = self.options.join(k, firsts)
            elif slot_configs:
                full[k] = str(slot_configs[0].get(k, ""))
        if printers.get_edited_preset():
            full.update(printers.get_edited_preset()._config)
        full["filament_settings_id"] = escape_strings(self.slot_names)
        if any(self.slot_colours):
            full["filament_colour"] = escape_strings([c or "#FFFFFF" for c in self.slot_colours])
        full["printer_settings_id"] = self.selected_printer
        full["print_settings_id"] = self.selected_process
        return PresetBundle(prints, printers, filaments, list(self.slot_names), full)

    def connection_config(self):
        conn = self.connections.get((self.printer or {}).get("id"), {})
        return {k: str(conn[k]) for k in CONNECTION_KEYS if conn.get(k)}

    def default_colour(self, name):
        fid = self.filament_ids.get(name)
        if fid and re.fullmatch(r"#[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?", self.colours.get(fid, "")):
            return self.colours[fid]
        p = next((x for x in reversed(self.filaments) if x.name == name), None)
        if p is None:
            return ""
        own = p._config.maps[0] if isinstance(p._config, ChainMap) else p._config
        raw = own.get("default_filament_colour") or own.get("filament_colour") or ""
        parts = unescape_strings(raw) if raw else []
        value = parts[0] if parts else ""
        return value if re.fullmatch(r"#[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?", value or "") else ""

    def filament_ref(self, name):
        if name in self.filament_ids:
            return {"library": self.filament_ids[name]}
        if name in self.catalog.filaments:
            return {"product": self.catalog.filament_product.get(name, "")}
        return None
