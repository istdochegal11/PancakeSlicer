package main

import (
	"bufio"
	"bytes"
	"encoding/base64"
	"encoding/json"
	"errors"
	"flag"
	"io"
	"math"
	"net/url"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"time"
)

type mcpRequest struct {
	JSONRPC string          `json:"jsonrpc"`
	ID      json.RawMessage `json:"id,omitempty"`
	Method  string          `json:"method"`
	Params  json.RawMessage `json:"params,omitempty"`
}

type mcpResponse struct {
	JSONRPC string          `json:"jsonrpc"`
	ID      json.RawMessage `json:"id"`
	Result  any             `json:"result,omitempty"`
	Error   *mcpError       `json:"error,omitempty"`
}

type mcpError struct {
	Code    int    `json:"code"`
	Message string `json:"message"`
}

type mcpTool struct {
	Name        string         `json:"name"`
	Description string         `json:"description"`
	InputSchema map[string]any `json:"inputSchema"`
}

type mcpContent struct {
	Type     string `json:"type"`
	Text     string `json:"text,omitempty"`
	Data     string `json:"data,omitempty"`
	MimeType string `json:"mimeType,omitempty"`
}

type mcpCallResult struct {
	Content []mcpContent `json:"content"`
	IsError bool         `json:"isError,omitempty"`
}

type mcpServer struct {
	explicitURL   string
	explicitToken string
	localClient   *client
}

func cliMCP(args []string) error {
	flags := flag.NewFlagSet("mcp", flag.ContinueOnError)
	serverURL := flags.String("url", "", "PancakeSlicer server URL")
	token := flags.String("token", "", "bearer token")
	local := flags.Bool("local", false, "run an embedded local server for this MCP session")
	data := flags.String("data-dir", env("ORCA_WEB_DATA_DIR", "data"), "data directory for --local")
	tool := flags.String("tool", env("ORCA_WEB_TOOL", "build-nogui/tests/fff_print/nonplanar_slice_tool"), "engine binary for --local")
	resources := flags.String("resources", env("ORCA_WEB_RESOURCES", "resources"), "resource directory for --local")
	if err := flags.Parse(args); err != nil {
		return err
	}
	if flags.NArg() > 0 {
		return usage("mcp doesn't take positional arguments")
	}
	srv := &mcpServer{explicitURL: *serverURL, explicitToken: *token}
	if *local {
		c := newClientWith("", "", true)
		stop, err := c.startLocal(*data, *tool, *resources)
		if err != nil {
			return err
		}
		defer stop()
		srv.localClient = c
	}
	return srv.serve(os.Stdin, os.Stdout)
}

func (m *mcpServer) client() *client {
	if m.localClient != nil {
		c := *m.localClient
		return &c
	}
	return newClientWith(m.explicitURL, m.explicitToken, true)
}

func (m *mcpServer) serve(in io.Reader, out io.Writer) error {
	scanner := bufio.NewScanner(in)
	scanner.Buffer(make([]byte, 64<<10), 8<<20)
	enc := json.NewEncoder(out)
	for scanner.Scan() {
		line := bytes.TrimSpace(scanner.Bytes())
		if len(line) == 0 {
			continue
		}
		var req mcpRequest
		if err := json.Unmarshal(line, &req); err != nil {
			_ = enc.Encode(mcpResponse{JSONRPC: "2.0", ID: json.RawMessage("null"), Error: &mcpError{Code: -32700, Message: "parse error"}})
			continue
		}
		if len(req.ID) == 0 || string(req.ID) == "null" {
			continue
		}
		resp := m.dispatch(req)
		if err := enc.Encode(resp); err != nil {
			return err
		}
	}
	return scanner.Err()
}

func (m *mcpServer) dispatch(req mcpRequest) mcpResponse {
	resp := mcpResponse{JSONRPC: "2.0", ID: req.ID}
	switch req.Method {
	case "initialize":
		var p struct {
			ProtocolVersion string `json:"protocolVersion"`
		}
		_ = json.Unmarshal(req.Params, &p)
		proto := "2025-03-26"
		if p.ProtocolVersion == "2024-11-05" || p.ProtocolVersion == "2025-03-26" {
			proto = p.ProtocolVersion
		}
		_, ver := buildVersion()
		resp.Result = map[string]any{
			"protocolVersion": proto,
			"capabilities":    map[string]any{"tools": map[string]any{}},
			"serverInfo":      map[string]any{"name": "pancakeslicer", "version": ver},
			"instructions":    "PancakeSlicer non-planar 3D slicer. Call list_printers and list_profiles to discover exact profile names before slice_model. For send_job, printer_control, and the spool and slot changes, confirm with the user first and pass confirm=true.",
		}
	case "ping":
		resp.Result = map[string]any{}
	case "tools/list":
		resp.Result = map[string]any{"tools": mcpTools()}
	case "resources/list":
		resp.Result = map[string]any{"resources": []any{}}
	case "prompts/list":
		resp.Result = map[string]any{"prompts": []any{}}
	case "tools/call":
		var p struct {
			Name      string          `json:"name"`
			Arguments json.RawMessage `json:"arguments"`
		}
		if err := json.Unmarshal(req.Params, &p); err != nil || p.Name == "" {
			resp.Error = &mcpError{Code: -32602, Message: "invalid tools/call params"}
			return resp
		}
		resp.Result = m.callTool(p.Name, p.Arguments)
	default:
		resp.Error = &mcpError{Code: -32601, Message: "method not found: " + req.Method}
	}
	return resp
}

func mcpTools() []mcpTool {
	obj := func(props map[string]any, req ...string) map[string]any {
		s := map[string]any{"type": "object", "properties": props}
		if len(req) > 0 {
			s["required"] = req
		}
		return s
	}
	str := func(desc string) map[string]any { return map[string]any{"type": "string", "description": desc} }
	num := func(desc string) map[string]any { return map[string]any{"type": "number", "description": desc} }
	boo := func(desc string) map[string]any { return map[string]any{"type": "boolean", "description": desc} }
	return []mcpTool{
		{Name: "status", Description: "Check PancakeSlicer server health, version, and engine status.", InputSchema: obj(map[string]any{})},
		{Name: "list_printers", Description: "List library printers and saved LAN printer connections. The bundled catalog printers are only counted unless catalog=true; profile_search searches them.", InputSchema: obj(map[string]any{
			"catalog": boo("Also list every bundled catalog printer (hundreds of entries)."),
		})},
		{Name: "list_profiles", Description: "List library processes or filaments, or the non-planar slicing methods. Bundled catalog profiles are only counted unless catalog=true; profile_search searches them.", InputSchema: obj(map[string]any{
			"kind":    map[string]any{"type": "string", "enum": []string{"processes", "filaments", "methods"}, "description": "Profile category to list."},
			"printer": str("Optional printer name or ID to filter methods."),
			"catalog": boo("Also list every bundled catalog profile (hundreds of entries)."),
		}, "kind")},
		{Name: "profile_search", Description: "Search printers, processes, filaments, or slicer setting definitions (returns exact keys, types, defaults, and allowed values).", InputSchema: obj(map[string]any{
			"kind":  map[string]any{"type": "string", "enum": []string{"printers", "processes", "filaments", "settings"}, "description": "Category to search."},
			"query": str("Substring or keyword filter (e.g. 'h2d', 'asa', 'brim', 'overhang')."),
		}, "kind")},
		{Name: "slice_model", Description: "Upload a local STL/OBJ/3MF/STEP/DRC model and slice it. Returns a compact SliceView (or running job ID if slicing exceeds wait_seconds).", InputSchema: obj(map[string]any{
			"file_path":    str("Absolute or relative path to the local model file."),
			"printer":      str("Library printer ID/name/alias (e.g. 'h2d') or bundled printer variant."),
			"slot":         str("Optional 1-based slot number, tray ('ams0.2', 'ext.L'), or slot ID on a saved printer."),
			"slots":        map[string]any{"type": "array", "items": map[string]any{"type": "string"}, "description": "Optional list of slots in extruder order."},
			"process":      str("Optional process profile ID or name."),
			"filaments":    map[string]any{"type": "array", "items": map[string]any{"type": "string"}, "description": "Optional filament IDs/names in slot order."},
			"method":       str("Optional slicing method id from list_profiles kind=methods (e.g. off, nonplanar_top for curved tops, slant, conformal_layers, or the wave mode whole)."),
			"output":       map[string]any{"type": "string", "enum": []string{"gcode", "gcode.3mf"}, "description": "Output format."},
			"settings":     map[string]any{"type": "object", "description": "Optional per-job slicer setting overrides (key -> value)."},
			"plate_index":  num("Optional 1-based 3MF plate index."),
			"wait_seconds": num("Seconds to wait for completion before returning (0..55, default 25). Poll with get_job if still running."),
		}, "file_path", "printer")},
		{Name: "slice_inspect", Description: "Compact diagnostic audit of a finished slice: temps, flow, min layer time, adhesion, spatial hotspots (floating islands, overhangs, bridges), non-planar proof, or metric diff against compare_to.", InputSchema: obj(map[string]any{
			"job_id":     str("Finished slice job ID."),
			"compare_to": str("Optional second slice job ID to return numeric deltas."),
		}, "job_id")},
		{Name: "slice_render", Description: "Render a finished slice as a crisp PNG (default 2x2 diagnostic contact sheet, or single-layer zoom). Returns inline image/png unless output_path is set.", InputSchema: obj(map[string]any{
			"job_id":       str("Finished slice job ID."),
			"mode":         map[string]any{"type": "string", "enum": []string{"sheet", "layer"}, "description": "sheet (2x2 contact sheet, default) or layer (single layer top-down)."},
			"layer":        num("1-based print layer index for mode=layer."),
			"z":            num("Z height in mm for mode=layer."),
			"bbox":         str("Optional crop box 'x0,y0,x1,y1' in mm."),
			"zoom":         str("Optional hotspot zoom target such as 'hotspot:0'."),
			"color_by":     map[string]any{"type": "string", "enum": []string{"feature", "speed", "flow", "extruder", "z_delta"}},
			"show_travels": boo("Draw travel moves."),
			"compare_to":   str("Optional second slice job ID for side-by-side comparison."),
			"output_path":  str("Optional file path to save the PNG instead of returning inline image."),
		}, "job_id")},
		{Name: "printer_preflight", Description: "Hardware preflight before sending a slice: live printer status, HMS alerts, AMS slot or U1 head/material verification, and an inline fresh chamber camera JPEG.", InputSchema: obj(map[string]any{
			"job_id":         str("Finished slice job ID."),
			"printer":        str("Saved printer ID, name, or alias (e.g. 'h2d')."),
			"include_camera": boo("Include a fresh chamber camera JPEG image (default true)."),
		}, "job_id", "printer")},
		{Name: "get_job", Description: "Get status and results for a slice job, optionally waiting up to 55 seconds or reading specific effective slicer settings.", InputSchema: obj(map[string]any{
			"job_id":       str("Slice job ID."),
			"wait_seconds": num("Optional seconds to wait (0..55, default 0)."),
			"settings":     map[string]any{"type": "array", "items": map[string]any{"type": "string"}, "description": "Optional list of slicer setting keys (e.g. ['layer_height', 'filament_max_volumetric_speed', 'nozzle_temperature']) to return in effective_settings."},
		}, "job_id")},
		{Name: "list_jobs", Description: "List recent slice jobs on the server.", InputSchema: obj(map[string]any{})},
		{Name: "cancel_job", Description: "Cancel a running or queued slice job.", InputSchema: obj(map[string]any{"job_id": str("Slice job ID.")}, "job_id")},
		{Name: "download_job", Description: "Download a finished slice's G-code or .gcode.3mf to a local file.", InputSchema: obj(map[string]any{
			"job_id":      str("Finished slice job ID."),
			"output_path": str("Destination file path on disk."),
		}, "job_id", "output_path")},
		{Name: "printer_status", Description: "Read live status, temperatures, AMS trays, and print progress for a saved printer.", InputSchema: obj(map[string]any{"printer": str("Saved printer ID or name.")}, "printer")},
		{Name: "send_job", Description: "Send a finished slice job (job_id) or local .gcode / .gcode.3mf file (file_path) to a saved printer. Requires confirm=true.", InputSchema: obj(map[string]any{
			"job_id":    str("Finished slice job ID (mutually exclusive with file_path)."),
			"file_path": str("Local .gcode or .gcode.3mf file path to upload (mutually exclusive with job_id)."),
			"printer":   str("Saved printer ID or name."),
			"start":     boo("Start printing immediately after upload (default true for job_id, false for file_path)."),
			"map":       str("Optional 0-based filament:head pairs for a Snapmaker U1 job, such as 0:2,1:0 (same format as filament_check). Omit to print filament n on head n."),
			"confirm":   boo("Must be true to send to the printer."),
		}, "printer", "confirm")},
		{Name: "printer_control", Description: "Pause, resume, or stop a print on a saved printer. Requires confirm=true.", InputSchema: obj(map[string]any{
			"printer": str("Saved printer ID or name."),
			"action":  map[string]any{"type": "string", "enum": []string{"pause", "resume", "stop"}},
			"confirm": boo("Must be true to control the printer."),
		}, "printer", "action", "confirm")},
		{Name: "printer_device", Description: "Set a printer's light, nozzle/bed/chamber target temperature (°C), fan speed (percent), or speed mode (1 Silent .. 4 Ludicrous).", InputSchema: obj(map[string]any{
			"printer":  str("Saved printer ID or name."),
			"control":  map[string]any{"type": "string", "enum": []string{"light", "nozzle", "bed", "chamber", "fan", "speed"}},
			"value":    map[string]any{"type": "integer", "description": "Whole number: °C for nozzle/bed/chamber, 0..100 for fan, 1..4 for speed, 1 (on) or 0 (off) for light."},
			"fan":      map[string]any{"type": "string", "enum": []string{"part", "auxiliary", "chamber", "internal", "left auxiliary"}, "description": "Fan to set when control=fan; printer_status lists them under controls.fans."},
			"extruder": map[string]any{"type": "integer", "description": "Extruder index when control=nozzle on printers that report several nozzles."},
		}, "printer", "control", "value")},
		{Name: "camera_snapshot", Description: "Capture a JPEG snapshot from a saved printer camera.", InputSchema: obj(map[string]any{
			"printer":     str("Saved printer ID or name."),
			"camera":      str("Optional camera ID (defaults to first available camera)."),
			"output_path": str("Optional file path to save the JPEG instead of returning inline image."),
		}, "printer")},
		{Name: "spoolman_status", Description: "Show the Spoolman connection, low-stock threshold, safety margin, and usage booking mode.", InputSchema: obj(map[string]any{})},
		{Name: "spools", Description: "List Spoolman spools (remaining grams, location, printer slot, linked library filament), or one spool by id.", InputSchema: obj(map[string]any{
			"id":       num("Optional spool id; returns just that spool."),
			"q":        str("Optional search text."),
			"material": str("Optional material filter, e.g. PLA."),
			"location": str("Optional location filter."),
			"archived": boo("Include archived spools."),
			"low":      boo("Only spools below the low-stock threshold."),
		})},
		{Name: "spool_update", Description: "Change a Spoolman spool: set fields (remaining_g, archived, comment, location, lot_nr, dried), record a gross weighing (measure_g), or book used filament (use_g). Requires confirm=true.", InputSchema: obj(map[string]any{
			"id":          num("Spool id."),
			"remaining_g": num("Remaining filament in grams."),
			"archived":    boo("Archive or restore the spool."),
			"comment":     str("Comment."),
			"location":    str("Location; empty clears it."),
			"lot_nr":      str("Lot number."),
			"dried":       map[string]any{"type": []string{"string", "null"}, "description": "When the spool was dried: an RFC3339 time, now, or null to clear."},
			"measure_g":   num("Gross weight in grams (spool plus filament) read from a scale; sets the remaining weight."),
			"use_g":       num("Grams of filament to book as used."),
			"confirm":     boo("Must be true to change the spool."),
		}, "id", "confirm")},
		{Name: "spool_filament", Description: "List the Spoolman filaments with their slicer values, per-nozzle overrides, and linked library filament, or one by id.", InputSchema: obj(map[string]any{
			"id": num("Optional Spoolman filament id."),
		})},
		{Name: "spool_filament_update", Description: "Change a Spoolman filament's slicer data: values is a partial update (null clears a key); settings and nozzle_overrides replace what is stored. Requires confirm=true.", InputSchema: obj(map[string]any{
			"id":               num("Spoolman filament id."),
			"values":           map[string]any{"type": "object", "description": "Partial slicer values (key -> value; null clears)."},
			"settings":         map[string]any{"type": "object", "description": "Slicer settings that replace the stored ones."},
			"nozzle_overrides": map[string]any{"type": "object", "description": "Per-nozzle overrides that replace the stored ones (nozzle -> key -> value)."},
			"profile":          str("Filament profile it is based on."),
			"confirm":          boo("Must be true to change the filament."),
		}, "id", "confirm")},
		{Name: "printer_slots", Description: "Show what each slot or toolhead of a saved printer holds: reported material and colour, assigned Spoolman spool, remaining grams, and low-stock flag. Without printer, lists every connected printer.", InputSchema: obj(map[string]any{
			"printer": str("Optional saved printer ID or name."),
		})},
		{Name: "assign_spool", Description: "Assign a Spoolman spool to a printer slot (slot ids come from printer_slots, e.g. head0 for T1 on a Snapmaker U1); spool_id 0 empties the slot. By default the library printer slot also takes the spool's filament profile and colour. Requires confirm=true.", InputSchema: obj(map[string]any{
			"printer":       str("Saved printer ID or name."),
			"slot":          str("Slot id from printer_slots."),
			"spool_id":      num("Spoolman spool id, or 0 to unassign."),
			"apply_profile": boo("Also set the library slot's filament and colour from the spool (default true)."),
			"confirm":       boo("Must be true to change the slot."),
		}, "printer", "slot", "spool_id", "confirm")},
		{Name: "apply_printer_filaments", Description: "Set every library printer slot's filament and colour from the spool loaded in the matching printer slot. Requires confirm=true.", InputSchema: obj(map[string]any{
			"printer": str("Saved printer ID or name."),
			"confirm": boo("Must be true to change the library printer."),
		}, "printer", "confirm")},
		{Name: "filament_check", Description: "Check whether the spools on a printer hold enough filament for a finished slice: needed grams per filament against remaining grams, with the safety margin.", InputSchema: obj(map[string]any{
			"job_id":  str("Finished slice job ID."),
			"printer": str("Saved printer ID or name."),
			"map":     str("Optional 0-based filament:slot pairs such as 0:2,1:0 (slot = toolhead index on a Snapmaker U1)."),
		}, "job_id", "printer")},
		{Name: "spoolman_sync", Description: "Build or update the library filament profiles from the Spoolman filaments. Requires confirm=true.", InputSchema: obj(map[string]any{
			"confirm": boo("Must be true to change the library."),
		}, "confirm")},
		{Name: "api", Description: "Call any PancakeSlicer HTTP API endpoint listed in /api/v1/openapi.json.", InputSchema: obj(map[string]any{
			"method": map[string]any{"type": "string", "enum": []string{"GET", "POST", "PUT", "PATCH", "DELETE"}},
			"path":   str("API path starting with / (e.g. /projects or /api/v1/options)."),
			"body":   map[string]any{"description": "Optional JSON request body."},
		}, "method", "path")},
	}
}

func mcpText(v any) mcpCallResult {
	var text string
	switch x := v.(type) {
	case string:
		text = x
	case json.RawMessage:
		var buf bytes.Buffer
		if json.Indent(&buf, x, "", "  ") == nil {
			text = buf.String()
		} else {
			text = string(x)
		}
	default:
		raw, err := json.MarshalIndent(v, "", "  ")
		if err != nil {
			return mcpErr(err.Error())
		}
		text = string(raw)
	}
	return mcpCallResult{Content: []mcpContent{{Type: "text", Text: text}}}
}

func deviceValue(v any) (int, bool) {
	switch x := v.(type) {
	case float64:
		return int(x), x == float64(int(x))
	case bool:
		return map[bool]int{true: 1}[x], true
	case string:
		switch strings.ToLower(strings.TrimSpace(x)) {
		case "on", "true":
			return 1, true
		case "off", "false":
			return 0, true
		}
		n, err := strconv.Atoi(strings.TrimSpace(x))
		return n, err == nil
	}
	return 0, false
}

func mcpErr(msg string) mcpCallResult {
	return mcpCallResult{Content: []mcpContent{{Type: "text", Text: msg}}, IsError: true}
}

func clampWait(v *int, def int) int {
	n := def
	if v != nil {
		n = *v
	}
	return max(0, min(n, 55))
}

func (m *mcpServer) resolvePrinterID(c *client, name string) (string, error) {
	conn, err := c.connection(name)
	if err != nil {
		return "", err
	}
	if conn != nil {
		return conn.Printer, nil
	}
	var printers struct {
		Library map[string]struct {
			Name string `json:"name"`
		} `json:"library"`
	}
	if _, err := c.do("GET", "/api/v1/printers", nil, nil, &printers); err == nil {
		if _, ok := printers.Library[name]; !ok {
			for id, p := range printers.Library {
				if strings.EqualFold(strings.TrimSpace(p.Name), strings.TrimSpace(name)) {
					return id, nil
				}
			}
		}
	}
	return name, nil
}

func (m *mcpServer) callTool(name string, rawArgs json.RawMessage) mcpCallResult {
	if len(rawArgs) == 0 {
		rawArgs = json.RawMessage("{}")
	}
	c := m.client()
	defer c.withTimeout(90 * time.Second)()

	switch name {
	case "status":
		var health, about json.RawMessage
		if _, err := c.do("GET", "/api/healthz", nil, nil, &health); err != nil {
			return mcpErr(err.Error())
		}
		_, _ = c.do("GET", "/api/about", nil, nil, &about)
		return mcpText(map[string]any{"url": c.base, "health": health, "about": about})

	case "list_printers":
		var in struct {
			Catalog bool `json:"catalog"`
		}
		_ = json.Unmarshal(rawArgs, &in)
		var printers, conns json.RawMessage
		if _, err := c.do("GET", "/api/v1/printers", nil, nil, &printers); err != nil {
			return mcpErr(err.Error())
		}
		_, _ = c.do("GET", "/api/v1/printer-connections", nil, nil, &conns)
		return mcpText(map[string]any{"printers": mcpCatalog(printers, "printers", in.Catalog), "connections": conns})

	case "list_profiles":
		var in struct {
			Kind    string `json:"kind"`
			Printer string `json:"printer"`
			Catalog bool   `json:"catalog"`
		}
		if err := json.Unmarshal(rawArgs, &in); err != nil {
			return mcpErr(err.Error())
		}
		var path string
		switch in.Kind {
		case "processes":
			path = "/api/v1/processes"
		case "filaments":
			path = "/api/v1/filaments"
		case "methods":
			path = "/api/v1/methods"
			if in.Printer != "" {
				path += "?printer=" + url.QueryEscape(in.Printer)
			}
		default:
			return mcpErr("kind must be processes, filaments, or methods")
		}
		var out json.RawMessage
		if _, err := c.do("GET", path, nil, nil, &out); err != nil {
			return mcpErr(err.Error())
		}
		if in.Kind == "methods" {
			return mcpText(out)
		}
		return mcpText(mcpCatalog(out, in.Kind, in.Catalog))

	case "profile_search":
		var in struct {
			Kind  string `json:"kind"`
			Query string `json:"query"`
		}
		if err := json.Unmarshal(rawArgs, &in); err != nil {
			return mcpErr(err.Error())
		}
		q := strings.ToLower(strings.TrimSpace(in.Query))
		words := strings.Fields(q)
		matches := func(haystack string) bool {
			if len(words) == 0 {
				return true
			}
			low := strings.ToLower(haystack)
			for _, w := range words {
				if !strings.Contains(low, w) {
					return false
				}
			}
			return true
		}
		switch in.Kind {
		case "settings":
			var wire struct {
				Options map[string]struct {
					Type       string   `json:"type"`
					Label      string   `json:"label"`
					Default    any      `json:"default"`
					EnumValues []string `json:"enum_values"`
					Category   string   `json:"category"`
				} `json:"options"`
			}
			if _, err := c.do("GET", "/api/v1/options", nil, nil, &wire); err != nil {
				return mcpErr(err.Error())
			}
			type optHit struct {
				Key        string   `json:"key"`
				Label      string   `json:"label,omitempty"`
				Type       string   `json:"type,omitempty"`
				Default    any      `json:"default,omitempty"`
				EnumValues []string `json:"enum_values,omitempty"`
			}
			var hits []optHit
			for k, v := range wire.Options {
				if matches(k + " " + v.Label + " " + v.Category) {
					hits = append(hits, optHit{Key: k, Label: v.Label, Type: v.Type, Default: v.Default, EnumValues: v.EnumValues})
					if len(hits) >= 25 {
						break
					}
				}
			}
			return mcpText(map[string]any{"count": len(hits), "matches": hits})
		case "printers", "processes", "filaments":
			var rawBuckets map[string]json.RawMessage
			if _, err := c.do("GET", "/api/v1/"+in.Kind, nil, nil, &rawBuckets); err != nil {
				return mcpErr(err.Error())
			}
			out := map[string][]map[string]any{}
			for bucket, raw := range rawBuckets {
				var items []map[string]any
				if json.Unmarshal(raw, &items) != nil {
					var objMap map[string]map[string]any
					if json.Unmarshal(raw, &objMap) == nil {
						for id, item := range objMap {
							if _, has := item["id"]; !has {
								item["id"] = id
							}
							items = append(items, item)
						}
					}
				}
				var filtered []map[string]any
				for _, item := range items {
					b, _ := json.Marshal(item)
					if matches(string(b)) {
						filtered = append(filtered, item)
						if len(filtered) >= 25 {
							break
						}
					}
				}
				if len(filtered) > 0 {
					out[bucket] = filtered
				}
			}
			return mcpText(out)
		default:
			return mcpErr("kind must be printers, processes, filaments, or settings")
		}

	case "slice_model":
		var in struct {
			FilePath    string                     `json:"file_path"`
			Printer     string                     `json:"printer"`
			Slot        string                     `json:"slot"`
			Slots       []string                   `json:"slots"`
			Process     string                     `json:"process"`
			Filaments   []string                   `json:"filaments"`
			Method      string                     `json:"method"`
			Output      string                     `json:"output"`
			Settings    map[string]json.RawMessage `json:"settings"`
			PlateIndex  *int                       `json:"plate_index"`
			WaitSeconds *int                       `json:"wait_seconds"`
		}
		if err := json.Unmarshal(rawArgs, &in); err != nil {
			return mcpErr(err.Error())
		}
		if in.FilePath == "" || in.Printer == "" {
			return mcpErr("file_path and printer are required")
		}
		file, err := c.upload(in.FilePath)
		if err != nil {
			return mcpErr(err.Error())
		}
		spec := SliceSpec{
			Files:      []SpecFile{file},
			Printer:    &ProfileRef{Name: in.Printer},
			Slot:       in.Slot,
			Slots:      in.Slots,
			Method:     in.Method,
			Output:     in.Output,
			Settings:   in.Settings,
			PlateIndex: in.PlateIndex,
		}
		if in.Process != "" {
			spec.Process = &ProfileRef{Name: in.Process}
		}
		if len(in.Filaments) > 0 {
			spec.Filaments = &FilamentRefs{}
			for _, f := range in.Filaments {
				spec.Filaments.List = append(spec.Filaments.List, ProfileRef{Name: f})
			}
		}
		waitS := clampWait(in.WaitSeconds, 25)
		headers := map[string]string{"Idempotency-Key": "mcp-" + randomText(12)}
		if waitS > 0 {
			headers["Prefer"] = "wait=" + strconv.Itoa(waitS)
		}
		var view SliceView
		if _, err := c.do("POST", "/api/v1/slices", spec, headers, &view); err != nil {
			return mcpErr(err.Error())
		}
		return mcpText(view)

	case "slice_inspect":
		var in struct {
			JobID     string `json:"job_id"`
			CompareTo string `json:"compare_to"`
		}
		if err := json.Unmarshal(rawArgs, &in); err != nil || in.JobID == "" {
			return mcpErr("job_id is required")
		}
		path := "/api/v1/slices/" + url.PathEscape(in.JobID) + "/inspect"
		if in.CompareTo != "" {
			path = "/api/v1/slices/" + url.PathEscape(in.JobID) + "/compare?to=" + url.QueryEscape(in.CompareTo)
		}
		var out json.RawMessage
		if _, err := c.do("GET", path, nil, nil, &out); err != nil {
			return mcpErr(err.Error())
		}
		return mcpText(out)

	case "slice_render":
		var in struct {
			JobID       string   `json:"job_id"`
			Mode        string   `json:"mode"`
			Layer       *int     `json:"layer"`
			Z           *float64 `json:"z"`
			BBox        string   `json:"bbox"`
			Zoom        string   `json:"zoom"`
			ColorBy     string   `json:"color_by"`
			ShowTravels bool     `json:"show_travels"`
			CompareTo   string   `json:"compare_to"`
			OutputPath  string   `json:"output_path"`
		}
		if err := json.Unmarshal(rawArgs, &in); err != nil || in.JobID == "" {
			return mcpErr("job_id is required")
		}
		q := url.Values{}
		if in.Mode != "" {
			q.Set("mode", in.Mode)
		}
		if in.Layer != nil && *in.Layer > 0 {
			q.Set("layer", strconv.Itoa(*in.Layer))
		}
		if in.Z != nil {
			q.Set("z", strconv.FormatFloat(*in.Z, 'f', -1, 64))
		}
		if in.BBox != "" {
			q.Set("bbox", in.BBox)
		}
		if in.Zoom != "" {
			q.Set("zoom", in.Zoom)
		}
		if in.ColorBy != "" {
			q.Set("color_by", in.ColorBy)
		}
		if in.ShowTravels {
			q.Set("show_travels", "1")
		}
		if in.CompareTo != "" {
			q.Set("compare_to", in.CompareTo)
		}
		path := "/api/v1/slices/" + url.PathEscape(in.JobID) + "/render"
		if enc := q.Encode(); enc != "" {
			path += "?" + enc
		}
		var buf bytes.Buffer
		if _, err := c.do("GET", path, nil, nil, &buf); err != nil {
			return mcpErr(err.Error())
		}
		if in.OutputPath != "" {
			if err := os.MkdirAll(filepath.Dir(in.OutputPath), 0o755); err != nil {
				return mcpErr(err.Error())
			}
			if err := os.WriteFile(in.OutputPath, buf.Bytes(), 0o644); err != nil {
				return mcpErr(err.Error())
			}
			return mcpText(map[string]any{"path": in.OutputPath, "bytes": buf.Len()})
		}
		return mcpCallResult{Content: []mcpContent{{Type: "image", Data: base64.StdEncoding.EncodeToString(buf.Bytes()), MimeType: "image/png"}}}

	case "printer_preflight":
		var in struct {
			JobID         string `json:"job_id"`
			Printer       string `json:"printer"`
			IncludeCamera *bool  `json:"include_camera"`
		}
		if err := json.Unmarshal(rawArgs, &in); err != nil || in.JobID == "" || in.Printer == "" {
			return mcpErr("job_id and printer are required")
		}
		id, err := m.resolvePrinterID(c, in.Printer)
		if err != nil {
			return mcpErr(err.Error())
		}
		var status, plan json.RawMessage
		if _, err := c.do("GET", "/api/v1/printers/"+url.PathEscape(id)+"/status", nil, nil, &status); err != nil {
			return mcpErr(err.Error())
		}
		planPath := "/send/plan"
		if conn, _ := c.connection(in.Printer); conn != nil && conn.Kind == "moonraker" {
			planPath = "/send/u1"
		}
		var planErr string
		if _, err := c.do("GET", "/api/v1/slices/"+url.PathEscape(in.JobID)+planPath+"?printer="+url.QueryEscape(id), nil, nil, &plan); err != nil {
			planErr = err.Error()
		}
		payload := map[string]any{"printer": id, "status": status}
		if len(plan) > 0 {
			payload["send_plan"] = plan
		}
		if planErr != "" {
			payload["send_plan_error"] = planErr
		}
		raw, _ := json.MarshalIndent(payload, "", "  ")
		content := []mcpContent{{Type: "text", Text: string(raw)}}
		wantCam := in.IncludeCamera == nil || *in.IncludeCamera
		if wantCam {
			if img, err := c.cameraSnapshot(id, ""); err == nil {
				content = append(content, mcpContent{Type: "image", Data: base64.StdEncoding.EncodeToString(img), MimeType: "image/jpeg"})
			} else {
				content = append(content, mcpContent{Type: "text", Text: "camera: " + err.Error()})
			}
		}
		return mcpCallResult{Content: content}

	case "get_job":
		var in struct {
			JobID       string   `json:"job_id"`
			WaitSeconds *int     `json:"wait_seconds"`
			Settings    []string `json:"settings"`
		}
		if err := json.Unmarshal(rawArgs, &in); err != nil || in.JobID == "" {
			return mcpErr("job_id is required")
		}
		headers := map[string]string{}
		if waitS := clampWait(in.WaitSeconds, 0); waitS > 0 {
			headers["Prefer"] = "wait=" + strconv.Itoa(waitS)
		}
		path := "/api/v1/slices/" + url.PathEscape(in.JobID)
		if len(in.Settings) > 0 {
			q := url.Values{"settings": {strings.Join(in.Settings, ",")}}
			path += "?" + q.Encode()
		}
		var view SliceView
		if _, err := c.do("GET", path, nil, headers, &view); err != nil {
			return mcpErr(err.Error())
		}
		return mcpText(view)

	case "list_jobs":
		var out json.RawMessage
		if _, err := c.do("GET", "/api/v1/slices", nil, nil, &out); err != nil {
			return mcpErr(err.Error())
		}
		return mcpText(out)

	case "cancel_job":
		var in struct {
			JobID string `json:"job_id"`
		}
		if err := json.Unmarshal(rawArgs, &in); err != nil || in.JobID == "" {
			return mcpErr("job_id is required")
		}
		var buf bytes.Buffer
		if _, err := c.do("DELETE", "/api/v1/slices/"+url.PathEscape(in.JobID), nil, nil, &buf); err != nil {
			return mcpErr(err.Error())
		}
		if buf.Len() == 0 {
			return mcpText(`{"cancelled":true}`)
		}
		return mcpText(json.RawMessage(buf.Bytes()))

	case "download_job":
		var in struct {
			JobID      string `json:"job_id"`
			OutputPath string `json:"output_path"`
		}
		if err := json.Unmarshal(rawArgs, &in); err != nil || in.JobID == "" || in.OutputPath == "" {
			return mcpErr("job_id and output_path are required")
		}
		if err := os.MkdirAll(filepath.Dir(in.OutputPath), 0o755); err != nil {
			return mcpErr(err.Error())
		}
		tmp, err := os.CreateTemp(filepath.Dir(in.OutputPath), ".pancake-mcp-*")
		if err != nil {
			return mcpErr(err.Error())
		}
		defer os.Remove(tmp.Name())
		_, err = c.do("GET", "/api/v1/slices/"+url.PathEscape(in.JobID)+"/gcode", nil, nil, tmp)
		info, statErr := tmp.Stat()
		if err = errors.Join(err, tmp.Close()); err != nil {
			return mcpErr(err.Error())
		}
		if err := os.Rename(tmp.Name(), in.OutputPath); err != nil {
			return mcpErr(err.Error())
		}
		var size int64
		if statErr == nil {
			size = info.Size()
		}
		return mcpText(map[string]any{"path": in.OutputPath, "bytes": size})

	case "printer_status":
		var in struct {
			Printer string `json:"printer"`
		}
		if err := json.Unmarshal(rawArgs, &in); err != nil || in.Printer == "" {
			return mcpErr("printer is required")
		}
		id, err := m.resolvePrinterID(c, in.Printer)
		if err != nil {
			return mcpErr(err.Error())
		}
		var out json.RawMessage
		if _, err := c.do("GET", "/api/v1/printers/"+url.PathEscape(id)+"/status", nil, nil, &out); err != nil {
			return mcpErr(err.Error())
		}
		return mcpText(out)

	case "send_job":
		var in struct {
			JobID    string `json:"job_id"`
			FilePath string `json:"file_path"`
			Printer  string `json:"printer"`
			Start    *bool  `json:"start"`
			Map      string `json:"map"`
			Confirm  bool   `json:"confirm"`
		}
		if err := json.Unmarshal(rawArgs, &in); err != nil || in.Printer == "" || (in.JobID == "") == (in.FilePath == "") {
			return mcpErr("printer, confirm=true, and exactly one of job_id or file_path are required")
		}
		if !in.Confirm {
			return mcpErr("refused: ask the user to confirm before sending a print, then pass confirm=true")
		}
		id, err := m.resolvePrinterID(c, in.Printer)
		if err != nil {
			return mcpErr(err.Error())
		}
		headMap, ok := parseFilamentMap(in.Map)
		if !ok {
			return mcpErr("map must be 0-based filament:head pairs such as 0:2,1:0")
		}
		if in.FilePath != "" && len(headMap) > 0 {
			return mcpErr("map only works with job_id")
		}
		if in.FilePath != "" {
			f, err := os.Open(in.FilePath)
			if err != nil {
				return mcpErr(err.Error())
			}
			defer f.Close()
			start := false
			if in.Start != nil {
				start = *in.Start
			}
			query := url.Values{"name": {filepath.Base(in.FilePath)}, "start": {strconv.FormatBool(start)}}
			var out json.RawMessage
			if _, err := c.do("POST", "/api/v1/printer-connections/"+url.PathEscape(id)+"/files?"+query.Encode(), f, nil, &out); err != nil {
				return mcpErr(err.Error())
			}
			return mcpText(out)
		}
		start := true
		if in.Start != nil {
			start = *in.Start
		}
		var out json.RawMessage
		body := map[string]any{"printer": id, "start": start}
		if len(headMap) > 0 {
			body["head_map"] = headMap
		}
		if _, err := c.do("POST", "/api/v1/slices/"+url.PathEscape(in.JobID)+"/send", body, nil, &out); err != nil {
			return mcpErr(err.Error())
		}
		return mcpText(out)

	case "printer_control":
		var in struct {
			Printer string `json:"printer"`
			Action  string `json:"action"`
			Confirm bool   `json:"confirm"`
		}
		if err := json.Unmarshal(rawArgs, &in); err != nil || in.Printer == "" || in.Action == "" {
			return mcpErr("printer, action, and confirm=true are required")
		}
		if !in.Confirm {
			return mcpErr("refused: ask the user to confirm before controlling the printer, then pass confirm=true")
		}
		id, err := m.resolvePrinterID(c, in.Printer)
		if err != nil {
			return mcpErr(err.Error())
		}
		var buf bytes.Buffer
		if _, err := c.do("POST", "/api/v1/printer-connections/"+url.PathEscape(id)+"/control", map[string]any{"action": in.Action}, nil, &buf); err != nil {
			return mcpErr(err.Error())
		}
		if buf.Len() == 0 {
			return mcpText(`{"ok":true}`)
		}
		return mcpText(json.RawMessage(buf.Bytes()))

	case "printer_device":
		var in struct {
			Printer  string          `json:"printer"`
			Control  string          `json:"control"`
			Target   string          `json:"target"`
			Value    json.RawMessage `json:"value"`
			Fan      string          `json:"fan"`
			Extruder *int            `json:"extruder"`
		}
		if err := json.Unmarshal(rawArgs, &in); err != nil || in.Printer == "" || in.Control == "" && in.Target == "" {
			return mcpErr("printer, control, and value are required")
		}
		if in.Control == "" {
			in.Control = in.Target
		}
		value, ok := mcpWholeValue(in.Value)
		if !ok {
			return mcpErr("value must be a whole number (light: 1 on, 0 off)")
		}
		id, err := m.resolvePrinterID(c, in.Printer)
		if err != nil {
			return mcpErr(err.Error())
		}
		body := map[string]any{"control": in.Control, "value": value}
		if in.Fan != "" {
			body["fan"] = in.Fan
		}
		if in.Extruder != nil {
			body["extruder"] = *in.Extruder
		}
		var buf bytes.Buffer
		if _, err := c.do("POST", "/api/v1/printer-connections/"+url.PathEscape(id)+"/device", body, nil, &buf); err != nil {
			return mcpErr(err.Error())
		}
		if buf.Len() == 0 {
			return mcpText(`{"ok":true}`)
		}
		return mcpText(json.RawMessage(buf.Bytes()))

	case "camera_snapshot":
		var in struct {
			Printer    string `json:"printer"`
			Camera     string `json:"camera"`
			OutputPath string `json:"output_path"`
		}
		if err := json.Unmarshal(rawArgs, &in); err != nil || in.Printer == "" {
			return mcpErr("printer is required")
		}
		id, err := m.resolvePrinterID(c, in.Printer)
		if err != nil {
			return mcpErr(err.Error())
		}
		img, err := c.cameraSnapshot(id, in.Camera)
		if err != nil {
			return mcpErr(err.Error())
		}
		if in.OutputPath != "" {
			if err := os.MkdirAll(filepath.Dir(in.OutputPath), 0o755); err != nil {
				return mcpErr(err.Error())
			}
			if err := os.WriteFile(in.OutputPath, img, 0o644); err != nil {
				return mcpErr(err.Error())
			}
			return mcpText(map[string]any{"path": in.OutputPath, "bytes": len(img)})
		}
		return mcpCallResult{Content: []mcpContent{{Type: "image", Data: base64.StdEncoding.EncodeToString(img), MimeType: "image/jpeg"}}}

	case "spoolman_status":
		return mcpCall(c, "GET", "/api/v1/spoolman", nil)

	case "spools":
		var in struct {
			ID       json.RawMessage `json:"id"`
			Q        string          `json:"q"`
			Material string          `json:"material"`
			Location string          `json:"location"`
			Archived bool            `json:"archived"`
			Low      bool            `json:"low"`
		}
		if err := json.Unmarshal(rawArgs, &in); err != nil {
			return mcpErr(err.Error())
		}
		if len(in.ID) > 0 && string(in.ID) != "null" {
			id, ok := mcpWholeValue(in.ID)
			if !ok || id <= 0 {
				return mcpErr("id must be a spool id")
			}
			return mcpCall(c, "GET", "/api/v1/spools/"+strconv.Itoa(id), nil)
		}
		q := url.Values{}
		for k, v := range map[string]string{"q": in.Q, "material": in.Material, "location": in.Location} {
			if v != "" {
				q.Set(k, v)
			}
		}
		if in.Archived {
			q.Set("archived", "1")
		}
		if in.Low {
			q.Set("low", "1")
		}
		path := "/api/v1/spools"
		if enc := q.Encode(); enc != "" {
			path += "?" + enc
		}
		return mcpCall(c, "GET", path, nil)

	case "spool_update", "spool_filament_update":
		var in map[string]json.RawMessage
		if err := json.Unmarshal(rawArgs, &in); err != nil {
			return mcpErr(err.Error())
		}
		raw := in["id"]
		if raw == nil {
			raw = in[map[bool]string{true: "spool_id", false: "filament_id"}[name == "spool_update"]]
		}
		id, ok := mcpWholeValue(raw)
		if !ok || id <= 0 {
			return mcpErr("id is required")
		}
		var confirm bool
		if json.Unmarshal(in["confirm"], &confirm) != nil || !confirm {
			return mcpErr("refused: ask the user to confirm the change, then pass confirm=true")
		}
		fields := []string{"values", "settings", "nozzle_overrides", "profile"}
		base := "/api/v1/spool-filaments/" + strconv.Itoa(id)
		if name == "spool_update" {
			fields, base = []string{"remaining_g", "archived", "comment", "location", "lot_nr", "dried"}, "/api/v1/spools/"+strconv.Itoa(id)
		}
		patch := map[string]json.RawMessage{}
		for _, k := range fields {
			if v, ok := in[k]; ok {
				patch[k] = v
			}
		}
		measure, measured := in["measure_g"]
		use, used := in["use_g"]
		switch {
		case name == "spool_filament_update" && len(patch) == 0:
			return mcpErr("pass values, settings, nozzle_overrides, or profile")
		case name == "spool_filament_update":
			return mcpCall(c, "PATCH", base, patch)
		case measured && !used && len(patch) == 0:
			return mcpCall(c, "POST", base+"/measure", map[string]json.RawMessage{"weight_g": measure})
		case used && !measured && len(patch) == 0:
			return mcpCall(c, "POST", base+"/use", map[string]json.RawMessage{"grams": use})
		case measured || used:
			return mcpErr("pass measure_g, use_g, or field changes, one at a time")
		case len(patch) == 0:
			return mcpErr("nothing to change: pass remaining_g, archived, comment, location, lot_nr, dried, measure_g, or use_g")
		}
		return mcpCall(c, "PATCH", base, patch)

	case "spool_filament":
		var in struct {
			ID json.RawMessage `json:"id"`
		}
		if err := json.Unmarshal(rawArgs, &in); err != nil {
			return mcpErr(err.Error())
		}
		if len(in.ID) > 0 && string(in.ID) != "null" {
			id, ok := mcpWholeValue(in.ID)
			if !ok || id <= 0 {
				return mcpErr("id must be a Spoolman filament id")
			}
			return mcpCall(c, "GET", "/api/v1/spool-filaments/"+strconv.Itoa(id), nil)
		}
		return mcpCall(c, "GET", "/api/v1/spool-filaments", nil)

	case "printer_slots":
		var in struct {
			Printer string `json:"printer"`
		}
		if err := json.Unmarshal(rawArgs, &in); err != nil {
			return mcpErr(err.Error())
		}
		if in.Printer == "" {
			return mcpCall(c, "GET", "/api/v1/printer-slots", nil)
		}
		id, err := m.resolvePrinterID(c, in.Printer)
		if err != nil {
			return mcpErr(err.Error())
		}
		_, _ = c.do("GET", "/api/v1/printers/"+url.PathEscape(id)+"/status", nil, nil, nil)
		return mcpCall(c, "GET", "/api/v1/printer-slots/"+url.PathEscape(id), nil)

	case "assign_spool":
		var in struct {
			Printer      string          `json:"printer"`
			Slot         string          `json:"slot"`
			SpoolID      json.RawMessage `json:"spool_id"`
			ApplyProfile *bool           `json:"apply_profile"`
			Confirm      bool            `json:"confirm"`
		}
		if err := json.Unmarshal(rawArgs, &in); err != nil || in.Printer == "" || in.Slot == "" {
			return mcpErr("printer, slot, spool_id, and confirm=true are required")
		}
		spool, ok := mcpWholeValue(in.SpoolID)
		if !ok || spool < 0 {
			return mcpErr("spool_id must be a Spoolman spool id, or 0 to unassign")
		}
		if !in.Confirm {
			return mcpErr("refused: ask the user to confirm the spool change, then pass confirm=true")
		}
		id, err := m.resolvePrinterID(c, in.Printer)
		if err != nil {
			return mcpErr(err.Error())
		}
		body := map[string]any{"spool_id": spool}
		if in.ApplyProfile != nil {
			body["apply_profile"] = *in.ApplyProfile
		}
		return mcpCall(c, "PUT", "/api/v1/printer-slots/"+url.PathEscape(id)+"/"+url.PathEscape(in.Slot)+"/spool", body)

	case "apply_printer_filaments":
		var in struct {
			Printer string `json:"printer"`
			Confirm bool   `json:"confirm"`
		}
		if err := json.Unmarshal(rawArgs, &in); err != nil || in.Printer == "" {
			return mcpErr("printer and confirm=true are required")
		}
		if !in.Confirm {
			return mcpErr("refused: ask the user to confirm changing the library printer, then pass confirm=true")
		}
		id, err := m.resolvePrinterID(c, in.Printer)
		if err != nil {
			return mcpErr(err.Error())
		}
		return mcpCall(c, "POST", "/api/v1/printer-slots/"+url.PathEscape(id)+"/apply", map[string]any{})

	case "filament_check":
		var in struct {
			JobID   string `json:"job_id"`
			Printer string `json:"printer"`
			Map     string `json:"map"`
		}
		if err := json.Unmarshal(rawArgs, &in); err != nil || in.JobID == "" || in.Printer == "" {
			return mcpErr("job_id and printer are required")
		}
		id, err := m.resolvePrinterID(c, in.Printer)
		if err != nil {
			return mcpErr(err.Error())
		}
		q := url.Values{"printer": {id}}
		if in.Map != "" {
			q.Set("map", in.Map)
		}
		return mcpCall(c, "GET", "/api/v1/slices/"+url.PathEscape(in.JobID)+"/filament-check?"+q.Encode(), nil)

	case "spoolman_sync":
		var in struct {
			Confirm bool `json:"confirm"`
		}
		if err := json.Unmarshal(rawArgs, &in); err != nil || !in.Confirm {
			return mcpErr("refused: ask the user to confirm updating the library from Spoolman, then pass confirm=true")
		}
		return mcpCall(c, "POST", "/api/v1/spoolman/sync", map[string]any{})

	case "api":
		var in struct {
			Method string          `json:"method"`
			Path   string          `json:"path"`
			Body   json.RawMessage `json:"body"`
		}
		if err := json.Unmarshal(rawArgs, &in); err != nil || in.Method == "" || !strings.HasPrefix(in.Path, "/") || strings.HasPrefix(in.Path, "//") {
			return mcpErr("method and path starting with / are required")
		}
		var body any
		if len(bytes.TrimSpace(in.Body)) > 0 && string(bytes.TrimSpace(in.Body)) != "null" {
			body = rawBody{Reader: bytes.NewReader(in.Body), contentType: "application/json"}
		}
		var buf bytes.Buffer
		if _, err := c.do(strings.ToUpper(in.Method), apiCLIPath(in.Path), body, nil, &buf); err != nil {
			return mcpErr(err.Error())
		}
		if buf.Len() == 0 {
			return mcpText(`{"ok":true}`)
		}
		return mcpText(json.RawMessage(buf.Bytes()))

	default:
		return mcpErr("unknown tool: " + name)
	}
}

func mcpCatalog(raw json.RawMessage, kind string, full bool) any {
	var buckets map[string]json.RawMessage
	if full || json.Unmarshal(raw, &buckets) != nil || buckets["catalog"] == nil {
		return raw
	}
	var list []json.RawMessage
	var items map[string]json.RawMessage
	count := 0
	if json.Unmarshal(buckets["catalog"], &list) == nil {
		count = len(list)
	} else if json.Unmarshal(buckets["catalog"], &items) == nil {
		count = len(items)
	}
	delete(buckets, "catalog")
	buckets["catalog_count"], _ = json.Marshal(count)
	buckets["catalog_note"], _ = json.Marshal("The bundled catalog is left out: search it with profile_search kind=" + kind + ", or pass catalog=true for the whole list.")
	return buckets
}

func mcpCall(c *client, method, path string, body any) mcpCallResult {
	var buf bytes.Buffer
	if _, err := c.do(method, path, body, nil, &buf); err != nil {
		return mcpErr(err.Error())
	}
	if buf.Len() == 0 {
		return mcpText(`{"ok":true}`)
	}
	return mcpText(json.RawMessage(buf.Bytes()))
}

func mcpWholeValue(raw json.RawMessage) (int, bool) {
	var n float64
	if json.Unmarshal(raw, &n) == nil {
		return int(n), n == math.Trunc(n) && math.Abs(n) < 1e9
	}
	var b bool
	if json.Unmarshal(raw, &b) == nil {
		return map[bool]int{true: 1}[b], true
	}
	var text string
	if json.Unmarshal(raw, &text) != nil {
		return 0, false
	}
	switch strings.ToLower(strings.TrimSpace(text)) {
	case "on", "true", "yes":
		return 1, true
	case "off", "false", "no":
		return 0, true
	}
	n2, err := strconv.Atoi(strings.TrimSpace(text))
	return n2, err == nil
}

var errCameraFrameDone = errors.New("camera frame captured")

type cameraFrameWriter struct {
	buf   bytes.Buffer
	frame []byte
}

func (f *cameraFrameWriter) Write(p []byte) (int, error) {
	f.buf.Write(p)
	if frame := firstMultipartFrame(f.buf.Bytes()); frame != nil {
		f.frame = frame
		return len(p), errCameraFrameDone
	}
	if f.buf.Len() > 32<<20 {
		return 0, errors.New("camera frame too large")
	}
	return len(p), nil
}

func firstMultipartFrame(b []byte) []byte {
	if !bytes.HasPrefix(b, []byte("--")) {
		return nil
	}
	head, rest, ok := bytes.Cut(b, []byte("\r\n\r\n"))
	if !ok {
		return nil
	}
	size := -1
	for _, line := range strings.Split(string(head), "\r\n")[1:] {
		key, value, _ := strings.Cut(line, ":")
		if strings.EqualFold(strings.TrimSpace(key), "Content-Length") {
			size, _ = strconv.Atoi(strings.TrimSpace(value))
		}
	}
	if size <= 0 || len(rest) < size {
		return nil
	}
	return rest[:size]
}

func (c *client) cameraSnapshot(printer, camera string) ([]byte, error) {
	type cameraEntry struct {
		ID     string `json:"id"`
		Format string `json:"format"`
	}
	var cams struct {
		Cameras []cameraEntry `json:"cameras"`
	}
	base := "/api/v1/printer-connections/" + url.PathEscape(printer) + "/camera"
	if _, err := c.do("GET", base, nil, nil, &cams); err != nil {
		return nil, err
	}
	i := slices.IndexFunc(cams.Cameras, func(cam cameraEntry) bool {
		return camera == "" || cam.ID == camera
	})
	if i < 0 {
		if camera == "" {
			return nil, errors.New("no cameras available on printer " + printer)
		}
		return nil, errors.New("camera " + camera + " not found on printer " + printer)
	}
	if cams.Cameras[i].Format == "mp4" {
		return nil, errors.New("this camera only streams MP4 video, so no JPEG snapshot is available")
	}
	var frame cameraFrameWriter
	if _, err := c.do("GET", base+"/"+url.PathEscape(cams.Cameras[i].ID), nil, nil, &frame); err != nil && !errors.Is(err, errCameraFrameDone) {
		return nil, err
	}
	if frame.frame == nil && bytes.HasPrefix(frame.buf.Bytes(), []byte{0xff, 0xd8}) {
		frame.frame = frame.buf.Bytes()
	}
	if !bytes.HasPrefix(frame.frame, []byte{0xff, 0xd8}) {
		return nil, errors.New("the camera didn't return a JPEG frame")
	}
	return frame.frame, nil
}
