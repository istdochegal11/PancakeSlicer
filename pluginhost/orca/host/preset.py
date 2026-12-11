from .. import _runtime
from ._presets import PresetType

_TYPES = {"process": PresetType.Print, "filament": PresetType.Filament, "printer": PresetType.Printer}


class PresetUpdateResult:
    def __init__(self, category, target_name, slot_number, keys, selection_changed, slot_assignment_changed, shared_slots, dirty):
        self.type = _TYPES[category]
        self.target_name = target_name
        self.slot_number = slot_number
        self.keys = list(keys)
        self.selection_changed = selection_changed
        self.slot_assignment_changed = slot_assignment_changed
        self.shared_slots = list(shared_slots)
        self.dirty = dirty
        self._category = category

    @property
    def category(self):
        return self._category

    def __repr__(self):
        return f'<PresetUpdateResult {self._category} "{self.target_name}" keys={len(self.keys)}>'


class PresetTransaction:
    def __init__(self, category, slot_number, info):
        self.type = _TYPES[category]
        self._category = category
        self._slot_number = slot_number
        self.target_name = info.get("target_name", "")
        self.selection_changed = bool(info.get("selection_changed"))
        self.slot_assignment_changed = bool(info.get("slot_assignment_changed"))
        self._staged = []
        self._keys = set()
        self._committed = False

    @property
    def category(self):
        return self._category

    @property
    def slot_number(self):
        return self._slot_number if self._category == "filament" else -1

    @property
    def staged_keys(self):
        return [k for k, _ in self._staged]

    def set(self, key, value):
        if self._committed:
            raise RuntimeError("This preset transaction has already been committed; start a new begin_update()")
        key = str(key)
        if not key:
            raise ValueError("A setting key is required")
        if key in self._keys:
            raise ValueError(f'Setting "{key}" is already staged in this transaction; conflicting duplicate writes to one setting are rejected')
        self._keys.add(key)
        self._staged.append((key, str(value)))

    def commit(self):
        if self._committed:
            raise RuntimeError("This preset transaction has already been committed; start a new begin_update()")
        res = _runtime.require_backend().preset_commit(self._category, self._slot_number, self.target_name, list(self._staged))
        self._committed = True
        return PresetUpdateResult(self._category, self.target_name, self.slot_number, [k for k, _ in self._staged], self.selection_changed, self.slot_assignment_changed, res.get("shared_slots", []), res.get("dirty", bool(self._staged)))

    def __repr__(self):
        return f'<PresetTransaction {self._category} "{self.target_name}" staged={len(self._staged)}>'


class PresetEditor:
    def __init__(self, category):
        self._category = category
        self.type = _TYPES[category]

    def begin_update(self, *args, **kwargs):
        if self._category == "filament":
            if not args and "slot_number" not in kwargs:
                raise ValueError('begin_update on the filament editor takes (slot_number, preset_name=""); use orca.host.preset.filament.begin_update(slot_number, ...)')
            slot = int(kwargs.pop("slot_number", args[0] if args else 0))
            name = str(kwargs.pop("preset_name", args[1] if len(args) > 1 else ""))
        else:
            if args and isinstance(args[0], int) and not isinstance(args[0], bool) or "slot_number" in kwargs:
                raise ValueError('The slot_number form of begin_update() is only available on orca.host.preset.filament; call begin_update(preset_name="") on this editor')
            slot = -1
            name = str(kwargs.pop("preset_name", args[0] if args else ""))
        if kwargs:
            raise TypeError(f"begin_update() got unexpected keyword arguments: {', '.join(kwargs)}")
        info = _runtime.require_backend().preset_begin(self._category, slot, name)
        return PresetTransaction(self._category, slot, info)

    def update(self, *args, **kwargs):
        if self._category == "filament" and len(args) + len(kwargs) == 2 and "slot_number" not in kwargs:
            args = (1, *args)
        if self._category == "filament":
            slot = kwargs.pop("slot_number", args[0] if args else None)
            rest = args[1:]
            key = kwargs.pop("key", rest[0] if rest else None)
            value = kwargs.pop("value", rest[1] if len(rest) > 1 else None)
            tx = self.begin_update(slot)
        else:
            key = kwargs.pop("key", args[0] if args else None)
            value = kwargs.pop("value", args[1] if len(args) > 1 else None)
            tx = self.begin_update()
        if key is None or value is None:
            raise TypeError("update() needs key and value")
        tx.set(key, value)
        tx.commit()


class _Bundles:
    def reload_local(self, bundle_id):
        _runtime.require_backend().reload_local_bundle(str(bundle_id))

    def list_ids(self):
        return _runtime.require_backend().list_local_bundles()


process = PresetEditor("process")
filament = PresetEditor("filament")
printer = PresetEditor("printer")
bundles = _Bundles()
