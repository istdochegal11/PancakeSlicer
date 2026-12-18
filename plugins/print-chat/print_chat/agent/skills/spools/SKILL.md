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
- `spool_filament`, `spool_filament_update` (confirm): filament values (temperatures, bed per plate, fan, flow ratio, pressure advance, max volumetric speed, shrinkage, drying), base profile, extra Orca keys (`settings`) and per-nozzle overrides (`nozzle_overrides`, keyed by nozzle diameter like "0.2").
- `spoolman_sync`: force a profile sync after bigger changes.

## Printing with spools
1. "Print it in red / in PETG": `printer_slots`, pick the loaded slot whose material and colour match; if nothing matches, say which spool from `spools` would have to be loaded.
2. Slice with the linked library profile of that spool in the slot that maps to that toolhead (U1: send with an explicit head map, see `print-workflow`).
3. Before sending always run `filament_check` with the same head map. `short`: do not send; suggest another loaded spool or a swap. `tight`: tell the user and ask. `unknown`: mention it once.
4. Never book filament usage yourself. The U1 books it through Moonraker; PancakeSlicer books it for printers that don't.

## Calibration and tuning
- Results of flow, pressure advance or max volumetric speed calibrations go into the Spoolman filament with `spool_filament_update`: values that hold for every nozzle in `values`, nozzle-specific ones in `nozzle_overrides["<diameter>"]` with Orca keys (`pressure_advance`, `filament_flow_ratio`, `filament_max_volumetric_speed`).
- Read the current values first with `spool_filament`, change only what you calibrated, and tell the user old and new value.
