package main

// Snapmaker U1 (Moonraker): Snapmaker Orca starts prints through the firmware's own
// server.files.start_local_print JSON-RPC method, which carries the filament-to-head
// map and the print options (bed leveling, flow calibration, timelapse). A plain
// upload with print=true skips them, so the printer asks for the filament setup on its
// screen and uses its stored defaults. The method is only offered over the WebSocket.

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"sort"
	"strconv"
	"strings"
	"time"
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

// u1MapTable formats the MAP_TABLE option: a Python literal [[logical, physical], ...].
func u1MapTable(pairs [][2]int) string {
	out := []string{}
	for _, pair := range pairs {
		if pair[0] >= 0 && pair[0] < u1MaxFilaments && pair[1] >= 0 && pair[1] < u1Heads {
			out = append(out, fmt.Sprintf("[%d, %d]", pair[0], pair[1]))
		}
	}
	if len(out) == 0 {
		return ""
	}
	return "[" + strings.Join(out, ", ") + "]"
}

func u1PrintOptions(u *upload) map[string]any {
	options := map[string]any{
		"bed_level":         boolInt(u.options.bedLeveling),
		"flow_calibrate":    boolInt(u.options.flowCali),
		"time_lapse_camera": boolInt(u.options.timelapse),
	}
	pairs := u.options.headMap
	if len(pairs) == 0 {
		for _, t := range gcodeToolsUsed(u.file, u.size) {
			pairs = append(pairs, [2]int{t, t})
		}
	}
	if table := u1MapTable(pairs); table != "" {
		options["map_table"] = table
	}
	return options
}

const (
	u1Heads        = 4
	u1MaxFilaments = 32
)

type u1Head struct {
	Head    int    `json:"head"`
	Loaded  bool   `json:"loaded"`
	Type    string `json:"type,omitempty"`
	SubType string `json:"sub_type,omitempty"`
	Color   string `json:"color,omitempty"`
}

type u1Filament struct {
	Filament int    `json:"filament"`
	Type     string `json:"type,omitempty"`
	Color    string `json:"color,omitempty"`
	Used     bool   `json:"used"`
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
	h := &hostSession{client: client, printer: p, secret: secret}
	target := base.JoinPath("printer/objects/query")
	target.RawQuery = "print_task_config=filament_exist,filament_type,filament_sub_type,filament_color_rgba"
	var reply struct {
		Result struct {
			Status struct {
				Config *struct {
					Exist   []bool   `json:"filament_exist"`
					Type    []string `json:"filament_type"`
					SubType []string `json:"filament_sub_type"`
					Color   []string `json:"filament_color_rgba"`
				} `json:"print_task_config"`
			} `json:"status"`
		} `json:"result"`
	}
	if _, err := h.call(ctx, "GET", target.String(), nil, &reply); err != nil {
		return nil, err
	}
	c := reply.Result.Status.Config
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
	var types, colours []string
	for _, part := range [][2]int64{{max(0, size-window), size}, {0, min(size, window)}} {
		sc := bufio.NewScanner(io.NewSectionReader(file, part[0], part[1]-part[0]))
		sc.Buffer(make([]byte, 64<<10), 4<<20)
		for sc.Scan() {
			line := sc.Text()
			if v, ok := strings.CutPrefix(line, "; filament_type = "); ok && types == nil {
				types = strings.Split(v, ";")
			} else if v, ok := strings.CutPrefix(line, "; filament_colour = "); ok && colours == nil {
				colours = strings.Split(v, ";")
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

// startSnapmakerU1 starts the uploaded file the way Snapmaker Orca does.
func startSnapmakerU1(ctx context.Context, u *upload, base *url.URL) error {
	ctx, cancel := context.WithTimeoutCause(ctx, 60*time.Second, errors.New("The printer took too long to start the print."))
	defer cancel()
	target := *base
	target.Path = strings.TrimSuffix(target.Path, "/") + "/websocket"
	target.RawQuery, target.Fragment = "", ""
	header := http.Header{}
	if u.secret != "" {
		header.Set("X-Api-Key", u.secret)
	}
	ws, err := dialWebSocket(ctx, u.printer, &target, header, "The printer refused the Moonraker WebSocket connection.")
	if err != nil {
		if cause := context.Cause(ctx); cause != nil {
			return cause
		}
		return err
	}
	defer ws.close()
	request, _ := json.Marshal(map[string]any{"jsonrpc": "2.0", "id": 1, "method": "server.files.start_local_print",
		"params": map[string]any{"path": u.filename, "print_plate": 1, "options": u1PrintOptions(u)}})
	ws.conn.SetWriteDeadline(time.Now().Add(10 * time.Second))
	if err := ws.writeFrame(0x1, request); err != nil {
		return netError(err, "the printer")
	}
	for {
		ws.conn.SetReadDeadline(time.Now().Add(45 * time.Second))
		raw, err := ws.readMessage()
		if err != nil {
			if cause := context.Cause(ctx); cause != nil {
				return cause
			}
			return netError(err, "the printer")
		}
		var reply struct {
			ID     *int            `json:"id"`
			Result json.RawMessage `json:"result"`
			Error  *struct {
				Message string `json:"message"`
			} `json:"error"`
		}
		if json.Unmarshal(raw, &reply) != nil || reply.ID == nil || *reply.ID != 1 {
			continue
		}
		if reply.Error != nil {
			return fmt.Errorf("The printer didn't start the print: %s", cmpOr(reply.Error.Message, "unknown error"))
		}
		var result struct {
			State   string `json:"state"`
			Message string `json:"message"`
		}
		if json.Unmarshal(reply.Result, &result) == nil && result.State != "" && result.State != "success" {
			return fmt.Errorf("The printer didn't start the print: %s", cmpOr(result.Message, result.State))
		}
		return nil
	}
}
