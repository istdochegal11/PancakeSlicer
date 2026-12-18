---
name: moonraker
description: Work with Klipper printers through the Moonraker HTTP API (G-code console, printer.cfg, calibration like PID, bed mesh, input shaper, logs, restarts, history). Use for Klipper/Moonraker specific tasks beyond slicing and sending.
---

# Klipper via Moonraker

Addresses come from the saved PancakeSlicer printers (`printkit printers`). The URL is usually the Mainsail/Fluidd web UI, whose nginx forwards `/printer`, `/server`, `/machine` and `/access` to Moonraker; port 7125 works too. No API key is configured; if you get 401, tell the user.

## Helper
- `printkit moonraker list`
- `printkit moonraker <printer> objects [print_stats toolhead extruder heater_bed ...]`
- `printkit moonraker <printer> gcode "M115"` (prints the console lines the command produced)
- `printkit moonraker <printer> get /printer/info`, `... post /printer/firmware_restart`
- `printkit moonraker <printer> config [printer.cfg]` (raw file), `... upload <local file> [config] [subdir]`
- curl works as well: `curl -s http://<host>/printer/objects/query?extruder`

## Useful endpoints
- State: `/printer/info`, `/printer/objects/list`, `/printer/objects/query?<obj>=<fields>`, `/server/info`
- Parsed config: `/printer/objects/query?configfile=settings` (for example `extruder.nozzle_diameter`, `extruder1...`, kinematics, limits)
- Console: `POST /printer/gcode/script` `{"script": "..."}`, `/server/gcode_store?count=100`
- Files: `/server/files/list?root=gcodes|config`, `GET /server/files/<root>/<path>`, `POST /server/files/upload` (multipart, fields root, path), `DELETE /server/files/<root>/<path>`
- Control: `/printer/print/start?filename=`, `/printer/print/pause|resume|cancel`, `/printer/emergency_stop`, `/printer/restart`, `/printer/firmware_restart`, `/machine/services/restart?service=klipper`
- Logs: `GET /server/files/klippy.log` and `/server/files/moonraker.log` (large: fetch and read the tail)
- History: `/server/history/list?limit=20`, `/server/history/totals`
- Snapmaker U1: `print_task_config` (filament_exist, filament_type, filament_color_rgba per toolhead)

## Procedures
- Never run motion, heating or calibration while a print is running; check `print_stats.state` first. Heating needs the user to know the printer is attended.
- PID: `PID_CALIBRATE HEATER=extruder TARGET=220` (or heater_bed 60), wait, read the result lines, then `SAVE_CONFIG` (restarts Klipper).
- Bed mesh: `G28`, `BED_MESH_CALIBRATE`, then query `bed_mesh` (probed_matrix, mesh_min/max); plot it as a heatmap PNG with matplotlib or pillow in `renders/` and show it inline; `SAVE_CONFIG` to keep it.
- Input shaper (needs an accelerometer): `SHAPER_CALIBRATE`, read recommended shaper and frequency, `SAVE_CONFIG`.
- Changing printer.cfg: download the file into `backups/printer.cfg.<timestamp>`, edit a copy, show the diff in the chat, upload, `FIRMWARE_RESTART`, then check `webhooks.state` and the end of klippy.log. If Klipper does not come back ready, restore the backup and restart again.
- Errors: when `webhooks.state` is `shutdown` or `error`, read `webhooks.state_message` and the last 200 lines of klippy.log and explain the cause in plain words.
