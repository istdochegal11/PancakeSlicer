package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/OrcaSlicer/OrcaSlicer/server/resolve"
)

type spoolCal struct {
	printer  string
	extruder int
	nozzle   float64
	values   map[string]string
}

type spoolPrinter struct {
	ID       string           `json:"id"`
	Archived json.RawMessage  `json:"archived"`
	Nozzles  []resolve.Nozzle `json:"nozzles"`
}

type spoolLibrary struct {
	filaments map[string]map[string]any
	printers  map[string]spoolPrinter
	cals      []map[string]any
}

type spoolLocal struct {
	exists     bool
	archivedBy string
	name       string
	product    string
	settings   map[string]string
	cals       []spoolCal
	diameters  []float64
}

type spoolSynced struct {
	SpoolmanID int    `json:"spoolman_id"`
	LibraryID  string `json:"library_id"`
	Name       string `json:"name"`
}

type spoolPlan struct {
	filament spoolmanFilament
	want     spoolDesired
	libID    string
	expect   string
	archive  bool
	skipped  bool
}

func readSpoolLibrary(doc map[string]json.RawMessage) spoolLibrary {
	out := spoolLibrary{filaments: map[string]map[string]any{}, printers: map[string]spoolPrinter{}}
	var filaments []map[string]any
	json.Unmarshal(doc["filaments"], &filaments)
	for _, f := range filaments {
		if id, _ := f["id"].(string); id != "" {
			out.filaments[id] = f
		}
	}
	var printers []spoolPrinter
	json.Unmarshal(doc["printers"], &printers)
	for _, p := range printers {
		if len(p.Archived) == 0 || string(p.Archived) == "null" {
			out.printers[p.ID] = p
		}
	}
	json.Unmarshal(doc["calibrations"], &out.cals)
	return out
}

func recordText(v any) (string, bool) {
	if list, ok := v.([]any); ok && len(list) == 1 {
		v = list[0]
	}
	return anyText(v)
}

func valueTexts(v any) map[string]string {
	obj, _ := v.(map[string]any)
	out := map[string]string{}
	for k, item := range obj {
		if text, ok := recordText(item); ok {
			out[k] = text
		}
	}
	return out
}

func (l spoolLibrary) local(id string) spoolLocal {
	rec := l.filaments[id]
	if rec == nil {
		return spoolLocal{}
	}
	out := spoolLocal{exists: true, settings: valueTexts(rec["settings"])}
	out.name, _ = rec["name"].(string)
	out.product, _ = rec["product"].(string)
	if mark, ok := rec["archived"].(map[string]any); ok {
		out.archivedBy, _ = mark["operationId"].(string)
		if out.archivedBy == "" {
			out.archivedBy = "archived"
		}
	}
	for _, c := range l.cals {
		if c["filament"] != id {
			continue
		}
		pid, _ := c["printer"].(string)
		ext, _ := c["extruder"].(float64)
		nozzle, _ := c["nozzle"].(float64)
		p, live := l.printers[pid]
		if !live || int(ext) < 0 || int(ext) >= len(p.Nozzles) || nozzle <= 0 {
			continue
		}
		out.cals = append(out.cals, spoolCal{printer: pid, extruder: int(ext), nozzle: nozzle, values: valueTexts(c["values"])})
	}
	for _, p := range l.printers {
		for _, n := range p.Nozzles {
			if n.Diameter > 0 && !slices.ContainsFunc(out.diameters, func(d float64) bool { return resolve.SameMm(d, n.Diameter) }) {
				out.diameters = append(out.diameters, n.Diameter)
			}
		}
	}
	return out
}

func (l spoolLocal) hash() string {
	cals := map[string][]string{}
	for _, c := range l.cals {
		key, d := fmtNum(c.nozzle), digestOf(normMap(c.values))
		if !slices.Contains(cals[key], d) {
			cals[key] = append(cals[key], d)
			sort.Strings(cals[key])
		}
	}
	return digestOf(map[string]any{"product": l.product, "settings": normMap(l.settings), "cals": cals})
}

func (m *spoolmanService) syncLibrary(ctx context.Context, only int, force bool) ([]spoolSynced, []string) {
	m.syncMu.Lock()
	defer m.syncMu.Unlock()
	synced, errs := []spoolSynced{}, []string{}
	snap, err := m.snapshot()
	if err != nil {
		return synced, errs
	}
	lib := m.s.library
	lib.mu.Lock()
	e, err := lib.read()
	lib.mu.Unlock()
	if err != nil {
		return synced, append(errs, "profile library: "+err.Error())
	}
	state := readSpoolLibrary(e.Document)
	active, known := map[int]bool{}, map[int]bool{}
	for _, sp := range snap.spools {
		if !sp.Archived {
			active[sp.Filament.ID] = true
		}
	}
	var plans []*spoolPlan
	for _, f := range snap.filaments {
		known[f.ID] = true
		link, linked := snap.links[strconv.Itoa(f.ID)]
		if only != 0 && f.ID != only || !force && !linked && !active[f.ID] {
			continue
		}
		plan := &spoolPlan{filament: f, want: m.s.spoolDesired(f)}
		if !linked {
			plans = append(plans, plan)
			continue
		}
		local := state.local(link.Filament)
		plan.libID = link.Filament
		switch {
		case !local.exists:
			plan.libID = ""
		case local.archivedBy != "" && local.archivedBy != "spoolman":
			continue
		case plan.want.hash() != link.Remote:
		case local.hash() != link.Local:
			next, err := m.writeBack(ctx, f, local, snap.fields)
			if err != nil {
				errs = append(errs, fmt.Sprintf("%s: %v", plan.want.Name, err))
				continue
			}
			plan.filament, plan.want, plan.expect = next, m.s.spoolDesired(next), local.hash()
		default:
			plan.expect = link.Local
		}
		plans = append(plans, plan)
	}
	if only == 0 {
		for key, link := range snap.links {
			id, _ := strconv.Atoi(key)
			if known[id] {
				continue
			}
			if _, err := m.fetchFilament(ctx, id); !errors.Is(err, errSpoolFilamentNotFound) {
				continue
			}
			plans = append(plans, &spoolPlan{filament: spoolmanFilament{ID: id}, libID: link.Filament, archive: true})
		}
	}
	if len(plans) == 0 {
		return synced, errs
	}
	if err := m.s.mutateLibrary(func(doc map[string]json.RawMessage) error { return m.s.applySpoolPlans(doc, plans) }); err != nil {
		return synced, append(errs, "profile library: "+err.Error())
	}
	lib.mu.Lock()
	e, err = lib.read()
	lib.mu.Unlock()
	if err != nil {
		return synced, append(errs, "profile library: "+err.Error())
	}
	state = readSpoolLibrary(e.Document)
	colours := map[string]string{}
	m.mu.Lock()
	changed := false
	for _, p := range plans {
		key := strconv.Itoa(p.filament.ID)
		if p.archive {
			delete(m.settings.Links, key)
			changed = true
			continue
		}
		if p.skipped || p.libID == "" {
			continue
		}
		local := state.local(p.libID)
		next := &spoolmanLink{Filament: p.libID, Remote: p.want.hash(), Local: local.hash()}
		if cur := m.settings.Links[key]; cur == nil || *cur != *next {
			m.settings.Links[key], changed = next, true
		}
		synced = append(synced, spoolSynced{SpoolmanID: p.filament.ID, LibraryID: p.libID, Name: local.name})
		if p.want.Colour != "" {
			colours[p.libID] = p.want.Colour
		}
	}
	if changed {
		if err := m.saveLocked(); err != nil {
			errs = append(errs, "Spoolman settings: "+err.Error())
		}
		m.bumpLocked()
	}
	m.mu.Unlock()
	m.s.saveSpoolColours(colours)
	sort.Slice(synced, func(i, j int) bool { return synced[i].SpoolmanID < synced[j].SpoolmanID })
	return synced, errs
}

func (m *spoolmanService) writeBack(ctx context.Context, f spoolmanFilament, local spoolLocal, fields map[string]map[string]spoolmanField) (spoolmanFilament, error) {
	old := spoolSpecOf(f)
	next := m.s.specFromLibrary(old, local.settings)
	if local.product != "" && local.product != m.s.spoolProduct(old, f) {
		next.Profile = local.product
	}
	next.Overrides = m.s.overridesFromLibrary(old, local.cals, local.diameters)
	body, err := spoolPatch(old, next, fields)
	if err != nil || len(body) == 0 {
		return f, err
	}
	client, err := m.session()
	if err != nil {
		return f, err
	}
	var updated spoolmanFilament
	if err := client.call(ctx, "PATCH", fmt.Sprintf("filament/%d", f.ID), body, &updated); err != nil {
		return f, err
	}
	m.storeFilament(updated)
	return updated, nil
}

func (s *Server) applySpoolPlans(doc map[string]json.RawMessage, plans []*spoolPlan) error {
	filaments, err := records(doc, "filaments")
	if err != nil {
		return err
	}
	cals, err := records(doc, "calibrations")
	if err != nil {
		return err
	}
	state := readSpoolLibrary(doc)
	byID, taken := map[string]map[string]any{}, map[string]bool{}
	for _, f := range filaments {
		id, _ := f["id"].(string)
		byID[id] = f
		if name, ok := f["name"].(string); ok {
			taken[name] = true
		}
	}
	for _, p := range plans {
		rec := byID[p.libID]
		if p.archive {
			if rec != nil && rec["archived"] == nil {
				rec["archived"] = map[string]any{"at": float64(time.Now().UnixMilli()), "operationId": "spoolman"}
				bumpRevision(rec)
			}
			continue
		}
		if rec != nil && p.expect != "" && state.local(p.libID).hash() != p.expect {
			p.skipped = true
			continue
		}
		fresh := rec == nil
		if fresh {
			name := uniqueName(taken, p.want.Name)
			taken[name] = true
			p.libID = newID("profile")
			rec = map[string]any{"id": p.libID, "name": name, "revision": 0}
			filaments = append(filaments, rec)
			byID[p.libID] = rec
		}
		before := string(must(json.Marshal(rec)))
		if mark, _ := rec["archived"].(map[string]any); mark != nil && mark["operationId"] == "spoolman" {
			delete(rec, "archived")
		}
		if current, _ := rec["name"].(string); current != p.want.Name && !strings.HasPrefix(current, p.want.Name+" (") {
			delete(taken, current)
			name := uniqueName(taken, p.want.Name)
			taken[name] = true
			rec["name"] = name
		}
		rec["product"] = p.want.Product
		if len(p.want.Settings) > 0 {
			rec["settings"] = encodedSettings(p.want.Settings)
		} else {
			delete(rec, "settings")
		}
		if !fresh && string(must(json.Marshal(rec))) != before {
			bumpRevision(rec)
		}
		cals = applySpoolCalibrations(cals, state, p.libID, p.want.Overrides)
	}
	doc["filaments"] = must(json.Marshal(filaments))
	if cals == nil {
		cals = []map[string]any{}
	}
	doc["calibrations"] = must(json.Marshal(cals))
	return nil
}

func applySpoolCalibrations(cals []map[string]any, state spoolLibrary, id string, overrides map[string]map[string]string) []map[string]any {
	type target struct {
		printer  string
		extruder int
		nozzle   float64
		volume   string
		values   map[string]string
		done     bool
	}
	var targets []*target
	pids := make([]string, 0, len(state.printers))
	for pid := range state.printers {
		pids = append(pids, pid)
	}
	sort.Strings(pids)
	keys := make([]string, 0, len(overrides))
	for k := range overrides {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	for _, pid := range pids {
		for i, n := range state.printers[pid].Nozzles {
			for _, k := range keys {
				if d, ok := spoolDiameter(k); ok && resolve.SameMm(d, n.Diameter) && len(overrides[k]) > 0 {
					targets = append(targets, &target{printer: pid, extruder: i, nozzle: n.Diameter, volume: n.Volume, values: overrides[k]})
					break
				}
			}
		}
	}
	out := make([]map[string]any, 0, len(cals)+len(targets))
	for _, c := range cals {
		pid, _ := c["printer"].(string)
		if _, live := state.printers[pid]; c["filament"] != id || !live {
			out = append(out, c)
			continue
		}
		ext, _ := c["extruder"].(float64)
		nozzle, _ := c["nozzle"].(float64)
		volume, _ := c["volume"].(string)
		var match *target
		for _, t := range targets {
			if !t.done && t.printer == pid && t.extruder == int(ext) && resolve.SameMm(t.nozzle, nozzle) && t.volume == volume {
				match = t
				break
			}
		}
		if match == nil {
			continue
		}
		match.done = true
		values := encodedSettings(match.values)
		if string(must(json.Marshal(c["values"]))) != string(must(json.Marshal(values))) {
			c["values"] = values
			bumpRevision(c)
		}
		out = append(out, c)
	}
	for _, t := range targets {
		if t.done {
			continue
		}
		c := map[string]any{"id": newID("calibration"), "revision": 0, "filament": id, "printer": t.printer, "extruder": t.extruder, "nozzle": t.nozzle, "values": encodedSettings(t.values)}
		if t.volume != "" {
			c["volume"] = t.volume
		}
		out = append(out, c)
	}
	return out
}

func (s *Server) saveSpoolColours(colours map[string]string) {
	if len(colours) == 0 || s.plugins == nil {
		return
	}
	bundleMu.Lock()
	current := s.bundleColours()
	changed := false
	for id, c := range colours {
		if current[id] != c {
			current[id], changed = c, true
		}
	}
	if changed {
		if b, err := json.MarshalIndent(current, "", " "); err == nil {
			writeFileAtomic(s.bundleColoursPath(), append(b, '\n'))
		}
	}
	bundleMu.Unlock()
	if changed {
		s.plugins.wake()
	}
}
