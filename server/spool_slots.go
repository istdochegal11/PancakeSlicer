package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"net/http"
	"net/url"
	"os"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/OrcaSlicer/OrcaSlicer/server/resolve"
)

type spoolCache struct {
	mu      sync.Mutex
	idx     *spoolIndex
	at      time.Time
	loaded  bool
	loading chan struct{}
}

type spoolIndex struct {
	byID       map[int]SpoolView
	byLocation map[string]SpoolView
}

const spoolCacheFresh = 10 * time.Second

func spoolLocationKey(location string) string {
	return strings.ToLower(strings.Join(strings.Fields(location), " "))
}

func newSpoolIndex(list []SpoolView) *spoolIndex {
	x := &spoolIndex{byID: map[int]SpoolView{}, byLocation: map[string]SpoolView{}}
	for _, sp := range list {
		x.byID[sp.ID] = sp
		key := spoolLocationKey(sp.Location)
		if key == "" || sp.Archived {
			continue
		}
		if old, ok := x.byLocation[key]; ok && usedAt(old).After(usedAt(sp)) {
			continue
		}
		x.byLocation[key] = sp
	}
	return x
}

func usedAt(sp SpoolView) time.Time {
	if sp.LastUsed != nil {
		return *sp.LastUsed
	}
	return time.Time{}
}

func (x *spoolIndex) spool(id int) *SpoolView {
	if x == nil {
		return nil
	}
	if sp, ok := x.byID[id]; ok {
		return &sp
	}
	return nil
}

func (x *spoolIndex) at(location string) *SpoolView {
	if x == nil || location == "" {
		return nil
	}
	if sp, ok := x.byLocation[spoolLocationKey(location)]; ok {
		return &sp
	}
	return nil
}

func (s *Server) cachedSpools(wait bool) *spoolIndex {
	c := s.filamentSlots.spools
	c.mu.Lock()
	idx, fresh, loaded, loading := c.idx, c.loaded && time.Since(c.at) < spoolCacheFresh, c.loaded, c.loading
	if !fresh && loading == nil {
		loading = make(chan struct{})
		c.loading = loading
		go func() {
			ctx, cancel := context.WithTimeout(context.Background(), 8*time.Second)
			list, err := s.spoolmanSpools(ctx, false)
			cancel()
			c.mu.Lock()
			c.idx, c.at, c.loaded, c.loading = nil, time.Now(), true, nil
			if err == nil {
				c.idx = newSpoolIndex(list)
			}
			c.mu.Unlock()
			close(loading)
		}()
	}
	c.mu.Unlock()
	if wait && !loaded {
		select {
		case <-loading:
		case <-time.After(4 * time.Second):
		}
		c.mu.Lock()
		idx = c.idx
		c.mu.Unlock()
	}
	return idx
}

func (s *Server) freshSpools(ctx context.Context) (*spoolIndex, error) {
	list, err := s.spoolmanSpools(ctx, false)
	var idx *spoolIndex
	if err == nil {
		idx = newSpoolIndex(list)
	}
	c := s.filamentSlots.spools
	c.mu.Lock()
	c.idx, c.at, c.loaded = idx, time.Now(), true
	c.mu.Unlock()
	return idx, err
}

func (s *Server) dropSpoolCache() {
	c := s.filamentSlots.spools
	c.mu.Lock()
	c.at = time.Time{}
	c.mu.Unlock()
}

func spoolPercent(sp *SpoolView) *int {
	if sp.RemainingPct != nil {
		return ptr(*sp.RemainingPct)
	}
	if sp.RemainingG != nil && sp.InitialG != nil && *sp.InitialG > 0 {
		return ptr(int(math.Round(math.Max(0, math.Min(100, *sp.RemainingG / *sp.InitialG * 100)))))
	}
	return nil
}

func spoolTitle(sp *SpoolView) string {
	name := strings.TrimSpace(sp.Name)
	if sp.Vendor != "" && !strings.HasPrefix(strings.ToLower(name), strings.ToLower(sp.Vendor)) {
		name = strings.TrimSpace(sp.Vendor + " " + name)
	}
	if name == "" {
		name = "Spool " + strconv.Itoa(sp.ID)
	}
	return name
}

func spoolColour(sp *SpoolView) string {
	c := strings.TrimPrefix(strings.TrimSpace(sp.Color), "#")
	if c == "" && len(sp.Colors) > 0 {
		c = strings.TrimPrefix(strings.TrimSpace(sp.Colors[0]), "#")
	}
	if len(c) < 6 {
		return ""
	}
	c = "#" + strings.ToUpper(c[:6])
	if !validHexColour(c) {
		return ""
	}
	return c
}

func (s *Server) enrichTrays(key string, st *PrinterStatus) {
	spooled := false
	for _, t := range st.Trays {
		spooled = spooled || t.Kind == "head" && t.SpoolID != nil
	}
	if !spooled {
		return
	}
	idx := s.cachedSpools(false)
	for i := range st.Trays {
		t := &st.Trays[i]
		if t.Kind != "head" || t.SpoolID == nil {
			continue
		}
		if sp := idx.spool(*t.SpoolID); sp != nil {
			t.Remaining, t.RemainingG = spoolPercent(sp), sp.RemainingG
		}
	}
}

func (s *Server) enrichSlots(key string, lib *resolve.Library, slots []slotReport, idx *spoolIndex) {
	for i := range slots {
		r := &slots[i]
		var sp *SpoolView
		if r.SpoolID != nil {
			sp = idx.spool(*r.SpoolID)
		} else if t, ok := s.slotTarget(key, lib, r.Slot, slots); ok {
			if sp = idx.at(t.location); sp != nil {
				r.SpoolID = ptr(sp.ID)
			}
		}
		if sp == nil {
			continue
		}
		r.RemainingG, r.SpoolName, r.Low = sp.RemainingG, spoolTitle(sp), sp.Low
		if r.Remaining == nil {
			r.Remaining = spoolPercent(sp)
		}
		if f := lib.Filament(sp.LibraryFilament); r.Earlier == nil && sp.LibraryFilament != "" && f != nil && f.Live() {
			id := f.ID
			r.Earlier = &id
		}
	}
}

type slotTarget struct {
	slot     string
	label    string
	report   *slotReport
	index    int
	head     int
	location string
}

func (s *Server) slotPrinterName(key string, lib *resolve.Library) string {
	if p := lib.Printers[key]; p != nil && p.Name != "" {
		return p.Name
	}
	if p := s.sends.printer(key); p != nil && p.Name != "" {
		return p.Name
	}
	return key
}

func (s *Server) slotTarget(key string, lib *resolve.Library, slot string, reports []slotReport) (slotTarget, bool) {
	t := slotTarget{slot: slot, index: -1, head: -1}
	position := -1
	for i := range reports {
		if reports[i].Slot == slot {
			t.report, t.label, position = &reports[i], reports[i].Label, i
		}
	}
	if rest, ok := strings.CutPrefix(slot, "head"); ok {
		if n, err := strconv.Atoi(rest); err == nil && n >= 0 && n < 64 && strconv.Itoa(n) == rest {
			t.head = n
		}
	}
	if printer := lib.Printers[key]; printer != nil {
		for i, sl := range printer.Slots {
			if sl.ID == slot || sl.Tray != "" && sl.Tray == slot || t.head == i {
				t.index = i
				break
			}
		}
	}
	n := 0
	switch {
	case t.head >= 0:
		n = t.head + 1
	case t.index >= 0:
		n = t.index + 1
	case position >= 0:
		n = position + 1
	}
	if n == 0 || t.report == nil && t.index < 0 {
		return t, false
	}
	if t.label == "" {
		t.label = "T" + strconv.Itoa(n)
	}
	t.location = s.slotPrinterName(key, lib) + " T" + strconv.Itoa(n)
	return t, true
}

func (s *Server) slotSpool(ctx context.Context, t slotTarget, idx *spoolIndex) *SpoolView {
	if t.report != nil && t.report.SpoolID != nil {
		if sp, err := s.spoolmanSpool(ctx, *t.report.SpoolID); err == nil && sp != nil {
			return sp
		}
		return idx.spool(*t.report.SpoolID)
	}
	return idx.at(t.location)
}

func moonrakerSpoolMacro(ctx context.Context, p *PrinterConfig) (*hostSession, *url.URL, bool, error) {
	secret, err := p.secret()
	if err != nil {
		return nil, nil, false, err
	}
	h, base, err := httpSession(ctx, p, secret)
	if err != nil {
		return nil, nil, false, err
	}
	var list struct {
		Result struct {
			Objects []string `json:"objects"`
		} `json:"result"`
	}
	if _, err := h.call(ctx, "GET", base.JoinPath("/printer/objects/list").String(), nil, &list); err != nil {
		return nil, nil, false, errors.New(redact(err.Error(), secret))
	}
	for _, o := range list.Result.Objects {
		if strings.EqualFold(strings.Join(strings.Fields(o), " "), "gcode_macro SET_SPOOL_ID") {
			return h, base, true, nil
		}
	}
	return h, base, false, nil
}

func (s *Server) liveSlots(ctx context.Context, key string) {
	if s.sends.printer(key) != nil {
		s.sends.hub.watched(ctx, key, 8*time.Second, func(st PrinterStatus) bool { return st.State != "connecting" })
	}
}

func (s *Server) placeSpool(ctx context.Context, id int, location string) error {
	idx, err := s.freshSpools(ctx)
	if err != nil {
		return err
	}
	ids := make([]int, 0, len(idx.byID))
	for other := range idx.byID {
		ids = append(ids, other)
	}
	sort.Ints(ids)
	for _, other := range ids {
		if other != id && spoolLocationKey(idx.byID[other].Location) == spoolLocationKey(location) {
			if err := s.spoolmanSetLocation(ctx, other, ""); err != nil {
				return err
			}
		}
	}
	if id > 0 {
		return s.spoolmanSetLocation(ctx, id, location)
	}
	return nil
}

func (s *Server) applySpool(ctx context.Context, key string, t slotTarget, sp *SpoolView) error {
	library, err := s.spoolmanLibraryFilament(ctx, sp.FilamentID)
	if err == nil {
		err = s.pluginAssignSlot(key, t.index+1, map[string]string{"library": library}, spoolColour(sp))
	}
	if err != nil {
		return fmt.Errorf("Couldn't put %s on %s: %v", spoolTitle(sp), t.label, err)
	}
	return nil
}

func (s *Server) slotsAfterSpoolChange(ctx context.Context, w http.ResponseWriter, key string, problems []string) {
	s.freshSpools(ctx)
	lib, err := s.libraryDocument()
	if err != nil {
		fail(w, 503, "profile_library_isnt_available", storageCause(err))
		return
	}
	out, err := s.printerSlotsFor(key, lib)
	if err != nil {
		fail(w, 409, "filament_slots_conflict", err.Error())
		return
	}
	out.Error = strings.Join(problems, " ")
	writeJSON(w, 200, out)
}

func (s *Server) putSlotSpool(w http.ResponseWriter, r *http.Request) {
	key, slot := r.PathValue("printer"), r.PathValue("slot")
	var body struct {
		SpoolID      *int  `json:"spool_id"`
		ApplyProfile *bool `json:"apply_profile"`
	}
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 4096)).Decode(&body); err != nil || body.SpoolID == nil || *body.SpoolID < 0 {
		fail(w, 400, "slot_spool_missing")
		return
	}
	id := *body.SpoolID
	lib, err := s.libraryDocument()
	if err != nil {
		fail(w, 503, "profile_library_isnt_available", storageCause(err))
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 30*time.Second)
	defer cancel()
	s.liveSlots(ctx, key)
	current, err := s.printerSlotsFor(key, lib)
	if err != nil {
		fail(w, 409, "filament_slots_conflict", err.Error())
		return
	}
	t, ok := s.slotTarget(key, lib, slot, current.Slots)
	if !ok {
		fail(w, 404, "slot_spool_unknown_slot", slot)
		return
	}
	var spool *SpoolView
	if id > 0 {
		if spool, err = s.spoolmanSpool(ctx, id); err != nil && !errors.Is(err, errSpoolmanOff) {
			fail(w, 502, "slot_spool_lookup", id, err.Error())
			return
		}
	}
	p := s.sends.printer(key)
	viaPrinter := false
	if p != nil && p.Kind == "moonraker" && t.head >= 0 && t.report != nil {
		h, base, macro, err := moonrakerSpoolMacro(ctx, p)
		if err != nil {
			fail(w, 502, "slot_spool_not_sent", err.Error())
			return
		}
		if viaPrinter = macro; macro {
			script, _ := json.Marshal(map[string]string{"script": fmt.Sprintf("SET_SPOOL_ID CHANNEL=%d SPOOL_ID=%d", t.head, id)})
			if _, err := h.call(ctx, "POST", base.JoinPath("/printer/gcode/script").String(), script, nil); err != nil {
				fail(w, 502, "slot_spool_not_sent", redact(err.Error(), h.secret))
				return
			}
			audit(map[string]any{"event": "printer_spool_assigned", "printer": key, "slot": slot, "spool": id, "client": s.clientIP(r)})
		}
	}
	if !viaPrinter {
		if err := s.placeSpool(ctx, id, t.location); err != nil {
			if errors.Is(err, errSpoolmanOff) {
				fail(w, 503, "slot_spool_spoolman_off")
			} else {
				fail(w, 502, "slot_spool_not_placed", t.location, err.Error())
			}
			return
		}
	}
	var problems []string
	if spool != nil && t.index >= 0 && (body.ApplyProfile == nil || *body.ApplyProfile) {
		if err := s.applySpool(ctx, key, t, spool); err != nil {
			problems = append(problems, err.Error())
		}
	} else if id > 0 && spool == nil && (body.ApplyProfile == nil || *body.ApplyProfile) {
		problems = append(problems, newFailure("slot_spool_profile_off").Error)
	}
	if viaPrinter {
		s.sends.hub.poke(key)
		s.sends.hub.watched(ctx, key, 8*time.Second, func(st PrinterStatus) bool {
			for _, tray := range st.Trays {
				if tray.Kind == "head" && tray.Slot == t.head {
					return id == 0 && tray.SpoolID == nil || tray.SpoolID != nil && *tray.SpoolID == id
				}
			}
			return false
		})
	}
	s.slotsAfterSpoolChange(ctx, w, key, problems)
}

func (s *Server) applySlotSpools(w http.ResponseWriter, r *http.Request) {
	key := r.PathValue("printer")
	lib, err := s.libraryDocument()
	if err != nil {
		fail(w, 503, "profile_library_isnt_available", storageCause(err))
		return
	}
	printer := lib.Printers[key]
	if printer == nil {
		fail(w, 404, "slot_spool_printer_unknown")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), time.Minute)
	defer cancel()
	s.liveSlots(ctx, key)
	current, err := s.printerSlotsFor(key, lib)
	if err != nil {
		fail(w, 409, "filament_slots_conflict", err.Error())
		return
	}
	idx, err := s.freshSpools(ctx)
	if err != nil {
		if errors.Is(err, errSpoolmanOff) {
			fail(w, 503, "slot_spool_spoolman_off")
		} else {
			fail(w, 502, "slot_spool_spoolman_failed", err.Error())
		}
		return
	}
	ids := []string{}
	for _, r := range current.Slots {
		ids = append(ids, r.Slot)
	}
	if len(ids) == 0 {
		for _, sl := range printer.Slots {
			ids = append(ids, sl.ID)
		}
	}
	var problems []string
	for _, id := range ids {
		t, ok := s.slotTarget(key, lib, id, current.Slots)
		if !ok || t.index < 0 || t.head >= 0 && t.report != nil && t.report.Tray.Type == "" {
			continue
		}
		if sp := s.slotSpool(ctx, t, idx); sp != nil {
			if err := s.applySpool(ctx, key, t, sp); err != nil {
				problems = append(problems, err.Error())
			}
		}
	}
	s.slotsAfterSpoolChange(ctx, w, key, problems)
}

type filamentCheckRow struct {
	Filament int        `json:"filament"`
	Slot     string     `json:"slot"`
	Label    string     `json:"label"`
	NeededG  float64    `json:"needed_g"`
	Spool    *SpoolView `json:"spool"`
	Status   string     `json:"status"`
}

type filamentCheckView struct {
	Printer   string             `json:"printer"`
	MarginPct int                `json:"margin_pct"`
	OK        bool               `json:"ok"`
	Slots     []filamentCheckRow `json:"slots"`
}

func parseFilamentMap(text string) ([][2]int, bool) {
	if strings.TrimSpace(text) == "" {
		return nil, true
	}
	pairs := [][2]int{}
	seen := map[int]bool{}
	for _, part := range strings.Split(text, ",") {
		a, b, ok := strings.Cut(strings.TrimSpace(part), ":")
		f, err1 := strconv.Atoi(strings.TrimSpace(a))
		h, err2 := strconv.Atoi(strings.TrimSpace(b))
		if !ok || err1 != nil || err2 != nil || f < 0 || f >= u1MaxFilaments || h < 0 || h >= 64 || seen[f] {
			return nil, false
		}
		seen[f] = true
		pairs = append(pairs, [2]int{f, h})
	}
	return pairs, true
}

func (s *Server) connectionFor(key string) *PrinterConfig {
	if p := s.sends.printer(key); p != nil {
		return p
	}
	for _, p := range s.sends.connections() {
		if p.id == key && key != "" {
			return p
		}
	}
	return nil
}

func headReports(reports []slotReport) bool {
	for _, r := range reports {
		if !strings.HasPrefix(r.Slot, "head") {
			return false
		}
	}
	return len(reports) > 0
}

func (s *Server) filamentSlotMap(j *Job, key string, lib *resolve.Library, reports []slotReport, pairs [][2]int, used []int) map[int]string {
	printer := lib.Printers[key]
	pick := func(i int) string {
		switch {
		case len(reports) > 0 && i >= 0 && i < len(reports):
			return reports[i].Slot
		case len(reports) == 0 && printer != nil && i >= 0 && i < len(printer.Slots) && printer.Swap == "toolheads":
			return fmt.Sprintf("head%d", i)
		case len(reports) == 0 && printer != nil && i >= 0 && i < len(printer.Slots):
			return printer.Slots[i].ID
		}
		return ""
	}
	out := map[int]string{}
	if pairs != nil {
		for _, pair := range pairs {
			out[pair[0]] = pick(pair[1])
		}
	}
	req := j.Request.Library
	for _, i := range used {
		if out[i] != "" {
			continue
		}
		at := i
		if req != nil && printer != nil && req.Printer == key && i < len(req.Slots) {
			if k := printer.SlotIndex(req.Slots[i]); k >= 0 {
				at = k
			} else if m := printer.MixByID(req.Slots[i]); m != nil && len(m.Components) > 0 && printer.SlotIndex(m.Components[0]) >= 0 {
				at = printer.SlotIndex(m.Components[0])
			}
		}
		slot := ""
		if len(reports) > 0 && printer != nil && at < len(printer.Slots) {
			want := printer.Slots[at].Tray
			if printer.Swap == "toolheads" || headReports(reports) {
				want = fmt.Sprintf("head%d", at)
			}
			for _, r := range reports {
				if want != "" && r.Slot == want {
					slot = r.Slot
				}
			}
		}
		if slot == "" {
			if slot = pick(at); slot == "" {
				slot = pick(i)
			}
		}
		out[i] = slot
	}
	return out
}

func (s *Server) filamentCheck(w http.ResponseWriter, r *http.Request) {
	j := s.job(w, r)
	if j == nil {
		return
	}
	pairs, ok := parseFilamentMap(r.URL.Query().Get("map"))
	if !ok {
		fail(w, 400, "head_map_invalid")
		return
	}
	lib, err := s.libraryDocument()
	if err != nil {
		fail(w, 503, "profile_library_isnt_available", storageCause(err))
		return
	}
	key := r.URL.Query().Get("printer")
	p := s.connectionFor(key)
	if p != nil {
		key = p.Printer
	}
	if p == nil && lib.Printers[key] == nil {
		fail(w, 404, "printer_isnt_connected_add")
		return
	}
	if j.AwaitFinished(r.Context()) != StateDone {
		fail(w, 409, "wait_slicing_finish_before")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 30*time.Second)
	defer cancel()
	if p != nil {
		s.liveSlots(ctx, key)
	}
	slots, err := s.printerSlotsFor(key, lib)
	if err != nil {
		fail(w, 409, "filament_slots_conflict", err.Error())
		return
	}
	grams := jobGrams(j)
	used := make([]int, 0, len(grams))
	for i := range grams {
		used = append(used, i)
	}
	sort.Ints(used)
	if pairs == nil && headReports(slots.Slots) && j.Request.Output == "gcode" {
		if f, err := os.Open(j.OutputPath("gcode")); err == nil {
			if st, err := f.Stat(); err == nil {
				liveNozzles := map[int]float64{}
				if st, ok := s.sends.hub.current(key); ok && st.Online {
					for _, n := range st.Nozzles {
						if !n.Rack && !n.Abnormal && n.Diameter > 0 {
							liveNozzles[n.Extruder] = n.Diameter
						}
					}
				}
				if len(liveNozzles) == 0 {
					if lp := lib.Printers[key]; lp != nil {
						for i, n := range lp.Nozzles {
							liveNozzles[i] = n.Diameter
						}
					}
				}
				heads := make([]u1Head, len(slots.Slots))
				for i, r := range slots.Slots {
					heads[i] = u1Head{Head: i, Loaded: r.Tray.Type != "", Type: r.Tray.Type, Color: r.Tray.Colour, Nozzle: liveNozzles[i]}
				}
				filaments := gcodeFilaments(f, st.Size())
				for _, i := range used {
					if i < len(filaments) {
						filaments[i].Used = true
					}
				}
				pairs = u1AutoMap(filaments, heads)
			}
			f.Close()
		}
	}
	mapping := s.filamentSlotMap(j, key, lib, slots.Slots, pairs, used)
	idx, _ := s.freshSpools(ctx)
	status := s.spoolmanStatus(ctx)
	view := filamentCheckView{Printer: key, MarginPct: status.MarginPct, OK: true, Slots: []filamentCheckRow{}}
	total := map[string]float64{}
	targets := map[string]slotTarget{}
	for _, i := range used {
		row := filamentCheckRow{Filament: i, Slot: mapping[i], NeededG: math.Round(grams[i]*100) / 100, Status: "unknown"}
		if t, ok := s.slotTarget(key, lib, row.Slot, slots.Slots); row.Slot != "" && ok {
			row.Label = t.label
			targets[row.Slot] = t
			total[row.Slot] += grams[i]
			row.Spool = s.slotSpool(ctx, t, idx)
		}
		view.Slots = append(view.Slots, row)
	}
	for k := range view.Slots {
		row := &view.Slots[k]
		t, ok := targets[row.Slot]
		need := total[row.Slot]
		switch {
		case !ok:
		case t.report != nil && t.report.Tray.Type == "":
			row.Status = "empty"
		case row.Spool == nil || row.Spool.RemainingG == nil:
		case *row.Spool.RemainingG < need:
			row.Status = "short"
		case *row.Spool.RemainingG < need*(1+float64(status.MarginPct)/100):
			row.Status = "tight"
		default:
			row.Status = "ok"
		}
		view.OK = view.OK && row.Status == "ok"
	}
	writeJSON(w, 200, view)
}
