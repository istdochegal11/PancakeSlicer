---
name: print-workflow
description: Slice, check and send a model to a printer with PancakeSlicer (profiles, slice inspection, preflight, sending, Snapmaker U1 toolhead mapping, monitoring). Use whenever a model should be sliced or printed.
---

# Print workflow

## 1. Pick printer, configuration and profiles
- MCP `list_printers` and `printer_status` show live state, loaded filaments, and per-extruder nozzle sizes (`sync_nozzles` keeps the saved profile up to date automatically). `printkit printers --details` is only needed if you want raw `printer.cfg` details.
- What is loaded where and how much is left: MCP `printer_slots` (see the `spools` skill). Pick filaments by colour/material from the loaded spools.
- Choose the configuration that matches the nozzle/toolhead the user wants. Respect the user's own instructions in the system prompt about toolheads and nozzles.
- Use exact profile names: MCP `list_printers`, `list_profiles` (processes, filaments, methods). Look up setting keys with `profile_search` kind=settings before overriding anything; never invent keys.

## 2. Prepare the model
- `printkit check FILE --bed WxDxH`; if needed `printkit orient FILE` (writes `<name>_oriented.stl`) and check again.
- Flat side down, overhangs over 45° only where supports are acceptable, long thin parts lying down.

## 3. Slice
- MCP `slice_model` with printer, process, slot/slots or filaments, optional `settings` overrides (process, filament, and machine keys all work here) and method (non-planar methods only when asked or clearly useful).
- Always run `slice_inspect` afterwards and fix what it reports: floating islands or unsupported overhangs (supports, orientation), too short layer times on small parts (min layer time, cooling), adhesion (brim), temperature mismatches.
- To verify applied slicer values (e.g. `layer_height`, `filament_max_volumetric_speed`, `nozzle_temperature`, `outer_wall_speed`), call MCP `get_job` with `settings=[...]` instead of grepping G-code.
- `slice_render` (sheet, or a single layer) to look at critical layers yourself.
- To show the user the slice, save it with `download_job` (e.g. `slices/<name>.gcode`) and embed it as a G-code preview. Its query parameters can point at what you want to show, such as a critical layer, the supports or an area seen from above.
- Typical overrides: `enable_support`, `support_type`, `brim_type`/`brim_width`, `sparse_infill_density`, `wall_loops`, `layer_height`. Check names with `profile_search`.

## 4. Preflight and send
- MCP `printer_preflight` with the job first: printer online and idle, no errors, loaded material matches, camera picture shows an empty bed. On Snapmaker U1 it also returns the loaded heads and the suggested filament-to-head `map`. Stop and ask if the bed is not clear or the material does not match.
- MCP `filament_check` with the job, printer and the `map` from `printer_preflight`: stop on `short`, ask on `tight`.
- Bambu: the server checks nozzle and AMS mapping itself.
- Snapmaker U1: pass the suggested `map` from `printer_preflight` to `send_job` (or omit when slicing with `slot` on the intended head). Usually only map to heads the user allows for that configuration.
- Other printers: MCP `send_job` with `confirm=true`.
- Tell the user in one or two lines: printer, configuration, nozzle/toolhead, material, estimated time, anything risky.

## 5. Monitor
- `printer_status` and `camera_snapshot` after the first layers. Without `output_path` the picture is only in the tool result, which the user already sees in the tool row; there is no file to link. To show it in your answer, call `camera_snapshot` with `output_path` set to an absolute path inside the working directory (a new name each time, e.g. `camera/benchy_layer2.jpg`), then embed that file with its relative path: `![Kamera](camera/benchy_layer2.jpg)`. Never embed an image you did not save.
- Pause/stop with `printer_control` only when the user asks or there is clear damage risk (spaghetti, detached part), and say why.
