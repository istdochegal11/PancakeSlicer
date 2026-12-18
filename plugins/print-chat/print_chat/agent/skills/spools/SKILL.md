---
name: spools
description: Spool inventory and filament values via Spoolman in PancakeSlicer (what is loaded in which slot, remaining grams, picking a slot by colour/material, enough-filament check before printing, assigning spools to slots, editing filament values and per-nozzle overrides, storing calibration results). Use whenever filament, colour, material, spools, stock or calibration values matter.
---

# Spools and filament values

Spoolman is the single source of truth for filament values. PancakeSlicer keeps one library filament profile per Spoolman filament (named "<Vendor> <Name>") and syncs it both ways. Never edit those library profiles directly; change the Spoolman filament instead.

## Tools (MCP server `pancakeslicer`)
- `spoolman_status`: connection, low-stock threshold, safety margin, booking mode.
- `spools`: stock with remaining grams, colour, material, location and slot. Filter by text, material, location, low stock.
- `printer_slots`: what is loaded in each slot/toolhead of a printer (Snapmaker U1: T1-T4 = head0-head3), spool, remaining grams, low flag, linked profile.
- `filament_check`: a finished slice against the spools in a printer: needed vs remaining grams per used filament, status ok / tight / short / unknown / empty.
- `apply_printer_filaments`: set the printer's slot profiles and colours from the loaded spools.
- `assign_spool` (confirm): tell PancakeSlicer/the printer which spool is in a slot. On the U1 this runs SET_SPOOL_ID; only do it when the user changed a spool or asks.
- `spool_update` (confirm): remaining weight, weighed gross weight, used grams, dried date, archive, comment. Only on request.
- `spool_filament`, `spool_filament_update` (confirm): filament values, see "Filament fields" below.
- `spoolman_sync`: force a profile sync after bigger changes.

## Filament fields
`spool_filament` reads them, `spool_filament_update` (confirm) writes them.

Rule: a value with a fixed field goes into that field through `values`, never into `settings` or `nozzle_overrides`. `settings` is applied after the fixed fields and silently wins, so a fixed value stored there hides the real field. Example: first-layer nozzle 230 °C is `values: {"nozzle_temp_initial": 230}`, not `settings: {"nozzle_temperature_initial_layer": "230"}`.

### Spoolman standard fields
Read only for you; the user changes them in Spoolman.

| Spoolman field | Profile value |
|---|---|
| `name` | profile name "<Vendor> <Name>" |
| `vendor` | `filament_vendor` |
| `material` | `filament_type`, only if it is an Orca type (PLA, PETG, ABS, ...) |
| `density` | `filament_density` (g/cm³) |
| `diameter` | `filament_diameter` (mm) |
| `price` + `weight` | `filament_cost` = price / net weight × 1000 (per kg) |
| `color_hex` | filament colour |

`spool_weight`, `comment`, `article_number`, `external_id` and `multi_color_hexes` don't affect the profile.

### Fixed values (`values`)
Numbers only, ranges as `[min, max]`, `null` clears.

| `values` key | Spoolman field (shown as) | Unit | Orca key(s) |
|---|---|---|---|
| `nozzle_temp` | `settings_extruder_temp` (standard field) | °C | `nozzle_temperature`; also the first layer unless `nozzle_temp_initial` is set |
| `nozzle_temp_initial` | `pancake_nozzle_temp_initial` (Düse erste Schicht) | °C | `nozzle_temperature_initial_layer` |
| `nozzle_temp_range` | `pancake_nozzle_temp_range` (Düse min/max) | °C | `nozzle_temperature_range_low` / `_high` |
| `bed_temp` | `settings_bed_temp` (standard field) | °C | every plate type, all layers |
| `bed_temp_smooth` | `pancake_bed_temp_smooth` (Bett glatt) | °C | `hot_plate_temp` (+ first layer), wins over `bed_temp` |
| `bed_temp_textured` | `pancake_bed_temp_textured` (Bett texturiert) | °C | `textured_plate_temp` (+ first layer) |
| `bed_temp_cool` | `pancake_bed_temp_cool` (Bett Cool Plate) | °C | `cool_plate_temp` (+ first layer) |
| `fan_range` | `pancake_fan_range` (Lüfter min/max) | % | `fan_min_speed` / `fan_max_speed` |
| `flow_ratio` | `orca_flow_ratio` (Flow ratio) | factor, e.g. 0.98 | `filament_flow_ratio` |
| `pressure_advance` | `orca_pressure_advance` (Pressure advance) | s | `pressure_advance`, enables it |
| `max_volumetric_speed` | `orca_max_volumetric_speed` (Max volumetric speed) | mm³/s | `filament_max_volumetric_speed` |
| `shrinkage_xy` | `pancake_shrinkage_xy` (Schrumpfung XY) | % (100 = none) | `filament_shrink` |
| `shrinkage_z` | `pancake_shrinkage_z` (Schrumpfung Z) | % (100 = none) | `filament_shrinkage_compensation_z` |
| `drying_temp` | `pancake_drying_temp` (Trocknen Temperatur) | °C | none, information only |
| `drying_time` | `pancake_drying_time` (Trocknen Dauer) | h | none, information only |

### Base profile, further settings, per-nozzle values
- `profile` → `pancake_profile` (Basisprofil): catalog filament profile everything else inherits from.
- `settings` → `pancake_settings` (Weitere Profilwerte): further Orca filament keys for all nozzles. Allowed keys, units and meaning: `settings-keys.md` in this skill. Read it before writing `settings`.
- `nozzle_overrides` → `pancake_nozzle_overrides` (Werte pro Düse): nozzle diameter ("0.2", "0.4", ...) → Orca key → value; takes the Orca keys of the fixed values above (they can differ per nozzle) and the keys in `settings-keys.md`, except `idle_temperature`, `activate_chamber_temp_control`, `chamber_minimal_temperature`, `additional_fan_full_speed_layer`, `enable_overhang_bridge_fan`, `initial_layer_fan_speed`, `internal_bridge_fan_speed`, `ironing_fan_speed`, `support_material_interface_fan_speed` and `pellet_flow_coefficient`, which are dropped per nozzle.
- The profile is built as: base profile → standard fields → fixed values → `settings` → `nozzle_overrides` for the nozzle in use.

## Printing with spools
1. "Print it in red / in PETG": `printer_slots`, pick the loaded slot whose material and colour match; if nothing matches, say which spool from `spools` would have to be loaded.
2. Slice with the linked library profile of that spool in the slot that maps to that toolhead (U1: send with an explicit head map, see `print-workflow`).
3. Before sending always run `filament_check` with the same head map. `short`: do not send; suggest another loaded spool or a swap. `tight`: tell the user and ask. `unknown`: mention it once.
4. Never book filament usage yourself. The U1 books it through Moonraker; PancakeSlicer books it for printers that don't.

## Calibration and tuning
- Results of flow, pressure advance or max volumetric speed calibrations go into the Spoolman filament with `spool_filament_update`: values that hold for every nozzle in `values`, nozzle-specific ones in `nozzle_overrides["<diameter>"]` with Orca keys (`pressure_advance`, `filament_flow_ratio`, `filament_max_volumetric_speed`).
- Read the current values first with `spool_filament`, change only what you calibrated, and tell the user old and new value.
