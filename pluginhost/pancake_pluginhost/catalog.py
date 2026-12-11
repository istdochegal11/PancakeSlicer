import json
import os


def _read_jsonl(path):
    if not os.path.isfile(path):
        return []
    out = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            if "schema" in row and "id" not in row:
                continue
            out.append(row)
    return out


class Catalog:
    def __init__(self, directory):
        self.directory = directory
        self.printers = {}
        self.printer_order = []
        self.variant_by_id = {}
        self.variant_info = {}
        self.filaments = {}
        self.filament_fits = {}
        self.filament_product = {}
        self.product_filaments = {}
        self.prints = {}
        self.print_fits = {}
        self.print_product = {}
        self.product_prints = {}
        self._load()

    def _load(self):
        for row in _read_jsonl(os.path.join(self.directory, "printers.jsonl")):
            model = row.get("model") or {}
            for variant in row.get("variants") or []:
                source = variant.get("source") or {}
                name = source.get("name") or variant.get("id")
                config = {**(row.get("base") or {}), **(variant.get("values") or {})}
                if not config.get("printer_model"):
                    config["printer_model"] = model.get("name", "")
                config["printer_settings_id"] = name
                config["inherits"] = ""
                if not config.get("printer_variant"):
                    config["printer_variant"] = variant.get("nozzle", "")
                self.printers[name] = {"config": config, "file": source.get("file", "")}
                self.printer_order.append(name)
                vid = variant.get("id", name)
                self.variant_by_id[vid] = name
                self.variant_info[name] = {"id": vid, "default_print": variant.get("defaultPrint", ""), "extruders": variant.get("extruders", 1)}
        for kind in ("filaments", "prints"):
            target, fits, product_of, by_product = (self.filaments, self.filament_fits, self.filament_product, self.product_filaments) if kind == "filaments" else (self.prints, self.print_fits, self.print_product, self.product_prints)
            for row in _read_jsonl(os.path.join(self.directory, kind + ".jsonl")):
                for tuning in row.get("tunings") or []:
                    source = tuning.get("source") or {}
                    name = source.get("name")
                    if not name or name in target:
                        continue
                    config = {**(row.get("base") or {}), **(tuning.get("values") or {})}
                    config["inherits"] = ""
                    if kind == "filaments":
                        config["filament_settings_id"] = name
                        if source.get("filament_id"):
                            config["filament_id"] = source["filament_id"]
                        if not config.get("filament_vendor") and row.get("brand"):
                            config["filament_vendor"] = row["brand"]
                    else:
                        config["print_settings_id"] = name
                    for key in ("compatible_printers", "compatible_printers_condition", "compatible_prints", "compatible_prints_condition"):
                        if key in source:
                            config[key] = source[key]
                    target[name] = {"config": config, "file": source.get("file", "")}
                    fits[name] = set(tuning.get("fits") or [])
                    product_of[name] = row.get("id", "")
                    by_product.setdefault(row.get("id", ""), []).append(name)

    def compatible(self, fits_map, name, printer):
        fits = fits_map.get(name)
        if not fits:
            return True
        info = self.variant_info.get(printer) or {}
        return printer in fits or info.get("id") in fits

    def tuning_for(self, product, printer, kind="filaments"):
        names = (self.product_filaments if kind == "filaments" else self.product_prints).get(product) or []
        fits = self.filament_fits if kind == "filaments" else self.print_fits
        specific = [n for n in names if fits.get(n) and self.compatible(fits, n, printer)]
        if specific:
            return specific[0]
        generic = [n for n in names if not fits.get(n)]
        if generic:
            return generic[0]
        return names[0] if names else ""

    def find_product(self, vendor, material, name=""):
        vendor_l, material_l, name_l = (vendor or "").strip().lower(), (material or "").strip().lower(), (name or "").strip().lower()
        best, best_score = "", -1
        for product, names in self.product_filaments.items():
            cfg = self.filaments[names[0]]["config"]
            p_vendor = str(cfg.get("filament_vendor", "")).strip('"').lower()
            p_type = str(cfg.get("filament_type", "")).strip('"').lower()
            if material_l and p_type != material_l:
                continue
            score = 0
            if vendor_l and p_vendor == vendor_l:
                score += 4
            elif p_vendor == "generic":
                score += 1
            words = set(product.lower().split())
            score += len(words & set(name_l.split()))
            if score > best_score:
                best, best_score = product, score
        return best
