package main

// Snapmaker U1 (Moonraker): after the upload, the filament-to-head map, the used heads and
// the print options (bed leveling, flow calibration, timelapse) go to the firmware's
// print_task_config with its own G-code commands, then a plain print start runs the file,
// as U1 Control does. Snapmaker Orca's server.files.start_local_print is not used: it also
// runs the firmware's nozzle check, which compares every used head with the first entry of
// the file's nozzle_diameter list (Snapmaker/u1-klipper#30, #35), so PancakeSlicer checks
// each head's nozzle itself.

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/url"
	"slices"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/OrcaSlicer/OrcaSlicer/server/resolve"
)

// snapmakerU1 reports whether the Moonraker host runs Snapmaker's U1 firmware, which
// alone exposes the print_task_config object.
func snapmakerU1(ctx context.Context, h *hostSession, base *url.URL) bool {
	ctx, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	target := base.JoinPath("printer/objects/query")
	target.RawQuery = "print_task_config"
	var reply struct {
		Result struct {
			Status map[string]json.RawMessage `json:"status"`
		} `json:"result"`
	}
	if _, err := h.call(ctx, "GET", target.String(), nil, &reply); err != nil {
		return false
	}
	_, ok := reply.Result.Status["print_task_config"]
	return ok
}

// gcodeToolsUsed returns the tools (0-based filament indices) the G-code extrudes with,
// read from OrcaSlicer's "; filament used [mm] = a,b,..." line in the header or footer.
func gcodeToolsUsed(file io.ReaderAt, size int64) []int {
	const window = 512 << 10
	parts := [][2]int64{{0, min(size, window)}}
	if size > window {
		parts = append(parts, [2]int64{max(window, size-window), size})
	}
	for _, part := range parts {
		sc := bufio.NewScanner(io.NewSectionReader(file, part[0], part[1]-part[0]))
		sc.Buffer(make([]byte, 64<<10), 1<<20)
		for sc.Scan() {
			value, ok := strings.CutPrefix(sc.Text(), "; filament used [mm] =")
			if !ok {
				continue
			}
			used := []int{}
			for i, field := range strings.Split(value, ",") {
				if mm, err := strconv.ParseFloat(strings.TrimSpace(field), 64); err == nil && mm > 0 {
					used = append(used, i)
				}
			}
			return used
		}
	}
	return nil
}

// u1HeadPairs returns the valid filament-to-head pairs to print with: the requested map, or
// filament n on head n for every tool the G-code uses.
func u1HeadPairs(headMap [][2]int, used []int) [][2]int {
	out := [][2]int{}
	mapped := map[int]bool{}
	for _, pair := range headMap {
		if pair[0] >= 0 && pair[0] < u1MaxFilaments && pair[1] >= 0 && pair[1] < u1Heads {
			out = append(out, pair)
			mapped[pair[0]] = true
		}
	}
	for _, t := range used {
		if !mapped[t] && t >= 0 && t < u1Heads {
			out = append(out, [2]int{t, t})
		}
	}
	return out
}

// u1StartScript sets the head map, the used heads and the print options the way Snapmaker
// Orca's print dialog does. used nil means the G-code didn't say which tools it extrudes with.
func u1StartScript(options bambuOptions, pairs [][2]int, used []int) string {
	lines := []string{}
	heads := []int{}
	for _, pair := range pairs {
		lines = append(lines, fmt.Sprintf("SET_PRINT_EXTRUDER_MAP CONFIG_EXTRUDER=%d MAP_EXTRUDER=%d", pair[0], pair[1]))
		if (used == nil || slices.Contains(used, pair[0])) && !slices.Contains(heads, pair[1]) {
			heads = append(heads, pair[1])
		}
	}
	if len(heads) > 0 {
		slices.Sort(heads)
		names := make([]string, len(heads))
		for i, h := range heads {
			names[i] = strconv.Itoa(h)
		}
		lines = append(lines, "SET_PRINT_USED_EXTRUDERS EXTRUDERS="+strings.Join(names, ","))
	}
	lines = append(lines, fmt.Sprintf("SET_PRINT_PREFERENCES BED_LEVEL=%d FLOW_CALIBRATE=%d TIME_LAPSE_CAMERA=%d",
		boolInt(options.bedLeveling), boolInt(options.flowCali), boolInt(options.timelapse)))
	return strings.Join(lines, "\n")
}

const (
	u1Heads        = 4
	u1MaxFilaments = 32
)

type u1Head struct {
	Head    int     `json:"head"`
	Loaded  bool    `json:"loaded"`
	Type    string  `json:"type,omitempty"`
	SubType string  `json:"sub_type,omitempty"`
	Color   string  `json:"color,omitempty"`
	Nozzle  float64 `json:"nozzle,omitempty"`
}

type u1Filament struct {
	Filament int     `json:"filament"`
	Type     string  `json:"type,omitempty"`
	Color    string  `json:"color,omitempty"`
	Nozzle   float64 `json:"nozzle,omitempty"`
	Used     bool    `json:"used"`
}

type u1Plan struct {
	Heads     []u1Head     `json:"heads"`
	Filaments []u1Filament `json:"filaments"`
	Map       [][2]int     `json:"map"`
}

func queryU1Heads(ctx context.Context, p *PrinterConfig, secret string) ([]u1Head, error) {
	base, err := url.Parse(p.URL)
	if err != nil {
		return nil, err
	}
	client, err := hostClient(ctx, p, base)
	if err != nil {
		return nil, err
	}
	return readU1Heads(ctx, &hostSession{client: client, printer: p, secret: secret}, base)
}

func u1Extruder(head int) string {
	if head == 0 {
		return "extruder"
	}
	return "extruder" + strconv.Itoa(head)
}

func readU1Heads(ctx context.Context, h *hostSession, base *url.URL) ([]u1Head, error) {
	target := base.JoinPath("printer/objects/query")
	query := []string{"print_task_config=filament_exist,filament_type,filament_sub_type,filament_color_rgba"}
	for i := range u1Heads {
		query = append(query, u1Extruder(i)+"=nozzle_diameter")
	}
	target.RawQuery = strings.Join(query, "&")
	var reply struct {
		Result struct {
			Status map[string]json.RawMessage `json:"status"`
		} `json:"result"`
	}
	if _, err := h.call(ctx, "GET", target.String(), nil, &reply); err != nil {
		return nil, err
	}
	var c *struct {
		Exist   []bool   `json:"filament_exist"`
		Type    []string `json:"filament_type"`
		SubType []string `json:"filament_sub_type"`
		Color   []string `json:"filament_color_rgba"`
	}
	if raw := reply.Result.Status["print_task_config"]; raw != nil {
		json.Unmarshal(raw, &c)
	}
	if c == nil {
		return nil, errors.New("This printer doesn't report Snapmaker U1 toolheads.")
	}
	at := func(list []string, i int) string {
		if i < len(list) {
			return strings.TrimSpace(list[i])
		}
		return ""
	}
	heads := make([]u1Head, u1Heads)
	for i := range heads {
		heads[i] = u1Head{Head: i, Loaded: i < len(c.Exist) && c.Exist[i]}
		var extruder struct {
			Nozzle float64 `json:"nozzle_diameter"`
		}
		if raw := reply.Result.Status[u1Extruder(i)]; raw != nil && json.Unmarshal(raw, &extruder) == nil {
			heads[i].Nozzle = extruder.Nozzle
		}
		if !heads[i].Loaded {
			continue
		}
		heads[i].Type = strings.ToUpper(at(c.Type, i))
		if heads[i].Type == "NONE" {
			heads[i].Type = ""
		}
		heads[i].SubType = at(c.SubType, i)
		if rgba := at(c.Color, i); len(rgba) >= 6 {
			heads[i].Color = "#" + strings.ToUpper(rgba[:6])
		}
	}
	return heads, nil
}

func gcodeFilaments(file io.ReaderAt, size int64) []u1Filament {
	const window = 1 << 20
	var types, colours, nozzles []string
	for _, part := range [][2]int64{{max(0, size-window), size}, {0, min(size, window)}} {
		sc := bufio.NewScanner(io.NewSectionReader(file, part[0], part[1]-part[0]))
		sc.Buffer(make([]byte, 64<<10), 4<<20)
		for sc.Scan() {
			line := sc.Text()
			if v, ok := strings.CutPrefix(line, "; filament_type = "); ok && types == nil {
				types = strings.Split(v, ";")
			} else if v, ok := strings.CutPrefix(line, "; filament_colour = "); ok && colours == nil {
				colours = strings.Split(v, ";")
			} else if v, ok := strings.CutPrefix(line, "; nozzle_diameter = "); ok && nozzles == nil {
				nozzles = strings.Split(v, ",")
			}
		}
		if types != nil {
			break
		}
	}
	used := map[int]bool{}
	for _, t := range gcodeToolsUsed(file, size) {
		used[t] = true
	}
	n := min(max(len(types), len(colours)), u1MaxFilaments)
	for t := range used {
		n = max(n, min(t+1, u1MaxFilaments))
	}
	out := make([]u1Filament, n)
	for i := range out {
		out[i] = u1Filament{Filament: i, Used: used[i]}
		if i < len(types) {
			out[i].Type = strings.ToUpper(strings.TrimSpace(types[i]))
		}
		if i < len(colours) {
			out[i].Color = strings.ToUpper(strings.TrimSpace(colours[i]))
		}
		if i < len(nozzles) {
			out[i].Nozzle, _ = strconv.ParseFloat(strings.TrimSpace(nozzles[i]), 64)
		}
	}
	return out
}

func nozzleDiffers(f u1Filament, h u1Head) bool {
	return f.Nozzle > 0 && h.Nozzle > 0 && !resolve.SameMm(f.Nozzle, h.Nozzle)
}

// u1NozzleMismatches lists the used filaments that pairs puts on a head with another nozzle
// than the filament was sliced for.
func u1NozzleMismatches(filaments []u1Filament, heads []u1Head, pairs [][2]int) []string {
	out := []string{}
	for _, pair := range pairs {
		if pair[0] >= len(filaments) || pair[1] >= len(heads) {
			continue
		}
		if f, h := filaments[pair[0]], heads[pair[1]]; f.Used && nozzleDiffers(f, h) {
			out = append(out, fmt.Sprintf("Filament %d is sliced for a %g mm nozzle; T%d has a %g mm nozzle.", pair[0]+1, f.Nozzle, pair[1]+1, h.Nozzle))
		}
	}
	return out
}

func materialFamily(t string) string {
	t = strings.ToUpper(strings.TrimSpace(t))
	if i := strings.IndexAny(t, "-+ "); i > 0 {
		t = t[:i]
	}
	return t
}

func colourDistance(a, b string) float64 {
	parse := func(s string) ([3]float64, bool) {
		s = strings.TrimPrefix(s, "#")
		var rgb [3]float64
		if len(s) < 6 {
			return rgb, false
		}
		for i := range rgb {
			v, err := strconv.ParseUint(s[2*i:2*i+2], 16, 8)
			if err != nil {
				return rgb, false
			}
			rgb[i] = float64(v)
		}
		return rgb, true
	}
	x, ok1 := parse(a)
	y, ok2 := parse(b)
	if !ok1 || !ok2 {
		return 0
	}
	d := 0.0
	for i := range x {
		d += (x[i] - y[i]) * (x[i] - y[i])
	}
	return d
}

func u1MatchCost(f u1Filament, h u1Head) float64 {
	cost := colourDistance(f.Color, h.Color)
	switch {
	case f.Type == "" || strings.EqualFold(f.Type, h.Type):
	case materialFamily(f.Type) == materialFamily(h.Type):
		cost += 1e6
	default:
		cost += 1e7
	}
	if nozzleDiffers(f, h) {
		cost += 1e8
	}
	return cost
}

func u1AutoMap(filaments []u1Filament, heads []u1Head) [][2]int {
	loaded := []int{}
	for _, h := range heads {
		if h.Loaded {
			loaded = append(loaded, h.Head)
		}
	}
	type pair struct {
		cost     float64
		f, h     int
		identity bool
	}
	pairs := []pair{}
	for _, f := range filaments {
		if !f.Used {
			continue
		}
		for _, h := range loaded {
			pairs = append(pairs, pair{u1MatchCost(f, heads[h]), f.Filament, h, f.Filament == h})
		}
	}
	sort.Slice(pairs, func(i, j int) bool {
		a, b := pairs[i], pairs[j]
		if a.cost != b.cost {
			return a.cost < b.cost
		}
		if a.identity != b.identity {
			return a.identity
		}
		if a.f != b.f {
			return a.f < b.f
		}
		return a.h < b.h
	})
	chosen, taken := map[int]int{}, map[int]bool{}
	for _, p := range pairs {
		if _, done := chosen[p.f]; !done && !taken[p.h] {
			chosen[p.f], taken[p.h] = p.h, true
		}
	}
	out := [][2]int{}
	for _, f := range filaments {
		if !f.Used {
			continue
		}
		h, ok := chosen[f.Filament]
		if !ok && len(loaded) > 0 {
			h = loaded[0]
			for _, t := range loaded[1:] {
				if u1MatchCost(f, heads[t]) < u1MatchCost(f, heads[h]) {
					h = t
				}
			}
		} else if !ok {
			h = f.Filament % u1Heads
		}
		out = append(out, [2]int{f.Filament, h})
	}
	return out
}

// startSnapmakerU1 checks each used head's nozzle, sets the head map and print options and
// starts the uploaded file.
func startSnapmakerU1(ctx context.Context, h *hostSession, u *upload, base *url.URL) error {
	ctx, cancel := context.WithTimeoutCause(ctx, 60*time.Second, errors.New("The printer took too long to start the print."))
	defer cancel()
	fail := func(err error) error {
		if cause := context.Cause(ctx); cause != nil {
			return cause
		}
		return err
	}
	used := gcodeToolsUsed(u.file, u.size)
	pairs := u1HeadPairs(u.options.headMap, used)
	if !u.options.nozzleOverride {
		heads, err := readU1Heads(ctx, h, base)
		if err != nil {
			return fail(err)
		}
		if problems := u1NozzleMismatches(gcodeFilaments(u.file, u.size), heads, pairs); len(problems) > 0 {
			return fmt.Errorf("%s The file is on %s; nothing was started.", strings.Join(problems, " "), u.printer.Name)
		}
	}
	post := func(path string, body any) error {
		raw, _ := json.Marshal(body)
		_, err := h.call(ctx, "POST", base.JoinPath(path).String(), raw, nil)
		return err
	}
	if err := post("printer/gcode/script", map[string]string{"script": u1StartScript(u.options, pairs, used)}); err != nil {
		return fmt.Errorf("The printer didn't take the toolhead setup: %w", fail(err))
	}
	if err := post("printer/print/start", map[string]string{"filename": u.filename}); err != nil {
		return fmt.Errorf("The printer didn't start the print: %w", fail(err))
	}
	return nil
}

func u1Recoloured(ctx context.Context, h *hostSession, u *upload, base *url.URL) (int64, func() io.Reader) {
	whole := func() io.Reader { return io.NewSectionReader(u.file, 0, u.size) }
	pairs := u1HeadPairs(u.options.headMap, gcodeToolsUsed(u.file, u.size))
	start, end, value, ok := gcodeColourLine(u.file, u.size)
	if !ok || len(pairs) == 0 {
		return u.size, whole
	}
	heads, err := readU1Heads(ctx, h, base)
	if err != nil {
		return u.size, whole
	}
	colours := strings.Split(value, ";")
	changed := false
	for _, pair := range pairs {
		head := heads[pair[1]]
		if head.Loaded && head.Color != "" && pair[0] < len(colours) && !strings.EqualFold(strings.TrimSpace(colours[pair[0]]), head.Color) {
			colours[pair[0]] = head.Color
			changed = true
		}
	}
	if !changed {
		return u.size, whole
	}
	line := "; filament_colour = " + strings.Join(colours, ";")
	return u.size - (end - start) + int64(len(line)), func() io.Reader {
		return io.MultiReader(io.NewSectionReader(u.file, 0, start), strings.NewReader(line), io.NewSectionReader(u.file, end, u.size-end))
	}
}

func gcodeColourLine(file io.ReaderAt, size int64) (start, end int64, value string, ok bool) {
	const window = 1 << 20
	pos := max(0, size-window)
	r := bufio.NewReader(io.NewSectionReader(file, pos, size-pos))
	if pos > 0 {
		skipped, err := r.ReadString('\n')
		if err != nil {
			return 0, 0, "", false
		}
		pos += int64(len(skipped))
	}
	for {
		line, err := r.ReadString('\n')
		content := strings.TrimRight(line, "\r\n")
		if v, found := strings.CutPrefix(content, "; filament_colour = "); found {
			start, end, value, ok = pos, pos+int64(len(content)), v, true
		}
		pos += int64(len(line))
		if err != nil {
			return start, end, value, ok
		}
	}
}
