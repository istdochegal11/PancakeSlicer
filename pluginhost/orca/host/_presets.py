import enum


class PresetType(enum.IntEnum):
    Invalid = 0
    Print = 1
    SlaPrint = 2
    Filament = 3
    SlaMaterial = 4
    Printer = 5
    PhysicalPrinter = 7
    Plate = 8
    Model = 9


class Preset:
    __slots__ = ("type", "name", "alias", "file", "is_default", "is_system", "is_visible", "is_compatible", "is_dirty", "is_external", "is_project_embedded", "bundle_id", "_config", "_user")

    def __init__(self, type, name, config, file="", is_default=False, is_system=False, is_visible=True, is_compatible=True, is_dirty=False, is_user=False, bundle_id="", alias=""):
        self.type = type
        self.name = name
        self.alias = alias
        self.file = file
        self.is_default = is_default
        self.is_system = is_system
        self.is_visible = is_visible
        self.is_compatible = is_compatible
        self.is_dirty = is_dirty
        self.is_external = False
        self.is_project_embedded = False
        self.bundle_id = bundle_id
        self._config = config
        self._user = is_user

    def is_user(self):
        return self._user

    def is_from_bundle(self):
        return bool(self.bundle_id)

    def label(self, no_alias=False):
        if not no_alias and self.alias:
            return self.alias
        return self.name

    def config_keys(self):
        return list(self._config.keys())

    def config_value(self, key):
        return self._config.get(key)

    def __repr__(self):
        return f"<Preset {self.name!r}>"


class PresetCollection:
    def __init__(self, presets, selected="", edited=None):
        self._presets = list(presets)
        self._by_name = {p.name: p for p in self._presets}
        self._selected = selected if selected in self._by_name else (self._presets[0].name if self._presets else "")
        self._edited = edited

    def size(self):
        return len(self._presets)

    def preset(self, index):
        if index < 0 or index >= len(self._presets):
            raise IndexError("preset index out of range")
        return self._presets[index]

    def find_preset(self, name):
        return self._by_name.get(name)

    def preset_names(self):
        return [p.name for p in self._presets]

    def get_selected_preset_name(self):
        return self._selected

    selected_preset_name = get_selected_preset_name

    def get_selected_preset(self):
        return self._by_name.get(self._selected)

    selected_preset = get_selected_preset

    def get_edited_preset(self):
        return self._edited or self.get_selected_preset()

    edited_preset = get_edited_preset


class PresetBundle:
    def __init__(self, prints, printers, filaments, filament_selection, full_config):
        self._prints = prints
        self._printers = printers
        self._filaments = filaments
        self._filament_selection = list(filament_selection)
        self._full_config = full_config
        self._empty = PresetCollection([])

    @property
    def prints(self):
        return self._prints

    @property
    def printers(self):
        return self._printers

    @property
    def filaments(self):
        return self._filaments

    @property
    def sla_prints(self):
        return self._empty

    @property
    def sla_materials(self):
        return self._empty

    def current_process_preset(self):
        return self._prints.get_edited_preset()

    current_print_preset = current_process_preset

    def current_printer_preset(self):
        return self._printers.get_edited_preset()

    def current_filament_preset_names(self):
        return list(self._filament_selection)

    def current_filament_presets(self):
        return [self._filaments.find_preset(n) for n in self._filament_selection]

    def full_config_keys(self):
        return list(self._full_config.keys())

    def full_config_value(self, key):
        return self._full_config.get(key)
