package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"strconv"
	"strings"
	"time"
)

func spoolmanFail(w http.ResponseWriter, err error) {
	var se *spoolmanError
	var refused *hostRefusal
	switch {
	case errors.Is(err, errSpoolmanOff):
		fail(w, 503, "spoolman_off")
	case errors.Is(err, errSpoolNotFound):
		fail(w, 404, "spool_not_found")
	case errors.Is(err, errSpoolFilamentNotFound):
		fail(w, 404, "spool_filament_not_found")
	case errors.As(err, &refused):
		fail(w, 403, "spoolman_host_refused")
	case errors.As(err, &se) && se.Status >= 400 && se.Status < 500:
		fail(w, 422, "spoolman_refused", se.Error())
	default:
		fail(w, 502, "spoolman_upstream", err.Error())
	}
}

func pathID(w http.ResponseWriter, r *http.Request, code string) (int, bool) {
	id, err := strconv.Atoi(r.PathValue("id"))
	if err != nil || id <= 0 {
		fail(w, 400, code)
		return 0, false
	}
	return id, true
}

func readBody(w http.ResponseWriter, r *http.Request, into any) bool {
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 256<<10)).Decode(into); err != nil {
		fail(w, 400, "spoolman_body_invalid", err.Error())
		return false
	}
	return true
}

func (s *Server) spoolmanRoutes(mux *http.ServeMux) {
	m := s.spoolman
	mux.HandleFunc("GET /api/spoolman", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Cache-Control", "no-store")
		writeJSON(w, 200, s.spoolmanStatus(r.Context()))
	})
	mux.HandleFunc("PUT /api/spoolman", func(w http.ResponseWriter, r *http.Request) {
		var in struct {
			URL       *string `json:"url"`
			LowStockG *int    `json:"low_stock_g"`
			MarginPct *int    `json:"margin_pct"`
			BookUsage *string `json:"book_usage"`
		}
		if !readBody(w, r, &in) {
			return
		}
		url := ""
		if in.URL != nil && strings.TrimSpace(*in.URL) != "" {
			base, err := spoolmanURL(*in.URL)
			if err != nil {
				fail(w, 400, "spoolman_url_invalid", err.Error())
				return
			}
			p, err := spoolmanHost(s)
			if err != nil {
				fail(w, 409, "spoolman_printers_off")
				return
			}
			ctx, cancel := context.WithTimeout(r.Context(), 6*time.Second)
			_, err = p.hosts.resolve(ctx, base)
			cancel()
			if errors.Is(err, errHostRefused) {
				fail(w, 403, "spoolman_host_refused")
				return
			}
			url = base.String()
		}
		switch {
		case in.LowStockG != nil && (*in.LowStockG < 0 || *in.LowStockG > 100000):
			fail(w, 400, "spoolman_settings_invalid", "low_stock_g must be 0 to 100000 grams.")
			return
		case in.MarginPct != nil && (*in.MarginPct < 0 || *in.MarginPct > 500):
			fail(w, 400, "spoolman_settings_invalid", "margin_pct must be 0 to 500.")
			return
		case in.BookUsage != nil && *in.BookUsage != "auto" && *in.BookUsage != "off":
			fail(w, 400, "spoolman_settings_invalid", "book_usage must be auto or off.")
			return
		}
		m.mu.Lock()
		next := m.settings
		if in.URL != nil {
			next.URL = url
		}
		if in.LowStockG != nil {
			next.LowStockG = *in.LowStockG
		}
		if in.MarginPct != nil {
			next.MarginPct = *in.MarginPct
		}
		if in.BookUsage != nil {
			next.BookUsage = *in.BookUsage
		}
		moved := next.URL != m.settings.URL
		previous := m.settings
		m.settings = next
		if err := m.saveLocked(); err != nil {
			m.settings = previous
			m.mu.Unlock()
			fail(w, storageStatus(err), "spoolman_settings_unsaved", storageCause(err))
			return
		}
		if moved {
			m.client, m.detected, m.ensured = nil, time.Time{}, ""
			if next.URL == "" {
				m.url, m.source = "", ""
			}
		}
		m.bumpLocked()
		m.mu.Unlock()
		if moved {
			ctx, cancel := context.WithTimeout(r.Context(), 20*time.Second)
			m.refresh(ctx)
			cancel()
		}
		m.trigger()
		writeJSON(w, 200, s.spoolmanStatus(r.Context()))
	})
	mux.HandleFunc("POST /api/spoolman/sync", func(w http.ResponseWriter, r *http.Request) {
		if err := m.refresh(r.Context()); err != nil {
			spoolmanFail(w, err)
			return
		}
		if _, err := m.session(); err != nil {
			spoolmanFail(w, err)
			return
		}
		synced, errs := m.syncLibrary(r.Context(), 0, false)
		writeJSON(w, 200, map[string]any{"filaments": synced, "errors": errs})
	})
	mux.HandleFunc("GET /api/spools", func(w http.ResponseWriter, r *http.Request) {
		q := r.URL.Query()
		spools, err := s.spoolmanSpools(r.Context(), q.Get("archived") == "1" || q.Get("archived") == "true")
		if err != nil {
			spoolmanFail(w, err)
			return
		}
		text, material, location, low := strings.ToLower(strings.TrimSpace(q.Get("q"))), strings.TrimSpace(q.Get("material")), strings.TrimSpace(q.Get("location")), q.Get("low") == "1" || q.Get("low") == "true"
		out := []SpoolView{}
		for _, sp := range spools {
			if material != "" && !strings.EqualFold(sp.Material, material) || location != "" && !strings.EqualFold(strings.TrimSpace(sp.Location), location) || low && !sp.Low {
				continue
			}
			if text != "" {
				hay := strings.ToLower(strings.Join([]string{strconv.Itoa(sp.ID), "#" + strconv.Itoa(sp.ID), sp.Name, sp.Vendor, sp.Material, sp.Location, sp.LotNr, sp.Comment, sp.Color}, "\x00"))
				if !strings.Contains(hay, text) && !strings.Contains(strings.ToLower(sp.Vendor+" "+sp.Name), text) {
					continue
				}
			}
			out = append(out, sp)
		}
		w.Header().Set("Cache-Control", "no-store")
		writeJSON(w, 200, map[string]any{"spools": out})
	})
	mux.HandleFunc("GET /api/spools/{id}", func(w http.ResponseWriter, r *http.Request) {
		id, ok := pathID(w, r, "spool_id_invalid")
		if !ok {
			return
		}
		sp, err := s.spoolmanSpool(r.Context(), id)
		if err != nil {
			spoolmanFail(w, err)
			return
		}
		w.Header().Set("Cache-Control", "no-store")
		writeJSON(w, 200, sp)
	})
	mux.HandleFunc("PATCH /api/spools/{id}", func(w http.ResponseWriter, r *http.Request) {
		id, ok := pathID(w, r, "spool_id_invalid")
		if !ok {
			return
		}
		var in map[string]json.RawMessage
		if !readBody(w, r, &in) {
			return
		}
		body, err := spoolEdit(in)
		if err != nil {
			fail(w, 400, "spool_invalid", err.Error())
			return
		}
		s.writeSpool(w, r, id, "PATCH", fmt.Sprintf("spool/%d", id), body)
	})
	mux.HandleFunc("POST /api/spools/{id}/measure", func(w http.ResponseWriter, r *http.Request) {
		id, ok := pathID(w, r, "spool_id_invalid")
		if !ok {
			return
		}
		var in struct {
			WeightG *float64 `json:"weight_g"`
		}
		if !readBody(w, r, &in) {
			return
		}
		if in.WeightG == nil || *in.WeightG < 0 || *in.WeightG > 100000 {
			fail(w, 400, "spool_invalid", "Send the spool's gross weight as {\"weight_g\": grams}.")
			return
		}
		s.writeSpool(w, r, id, "PUT", fmt.Sprintf("spool/%d/measure", id), map[string]any{"weight": *in.WeightG})
	})
	mux.HandleFunc("POST /api/spools/{id}/use", func(w http.ResponseWriter, r *http.Request) {
		id, ok := pathID(w, r, "spool_id_invalid")
		if !ok {
			return
		}
		var in struct {
			Grams *float64 `json:"grams"`
		}
		if !readBody(w, r, &in) {
			return
		}
		if in.Grams == nil || *in.Grams < -100000 || *in.Grams > 100000 {
			fail(w, 400, "spool_invalid", "Send the used filament as {\"grams\": number}.")
			return
		}
		if err := s.spoolmanUse(r.Context(), id, *in.Grams); err != nil {
			spoolmanFail(w, err)
			return
		}
		sp, err := s.spoolmanSpool(r.Context(), id)
		if err != nil {
			spoolmanFail(w, err)
			return
		}
		writeJSON(w, 200, sp)
	})
	mux.HandleFunc("GET /api/spool-filaments", func(w http.ResponseWriter, r *http.Request) {
		snap, err := m.snapshot()
		if err != nil {
			spoolmanFail(w, err)
			return
		}
		lib, _ := s.libraryDocument()
		out := []SpoolFilamentView{}
		for _, f := range snap.filaments {
			out = append(out, s.spoolFilamentView(f, snap, lib))
		}
		w.Header().Set("Cache-Control", "no-store")
		writeJSON(w, 200, map[string]any{"filaments": out})
	})
	mux.HandleFunc("GET /api/spool-filaments/{id}", func(w http.ResponseWriter, r *http.Request) {
		id, ok := pathID(w, r, "spool_filament_id_invalid")
		if !ok {
			return
		}
		view, err := s.spoolFilament(r.Context(), id)
		if err != nil {
			spoolmanFail(w, err)
			return
		}
		w.Header().Set("Cache-Control", "no-store")
		writeJSON(w, 200, view)
	})
	mux.HandleFunc("PATCH /api/spool-filaments/{id}", func(w http.ResponseWriter, r *http.Request) {
		id, ok := pathID(w, r, "spool_filament_id_invalid")
		if !ok {
			return
		}
		var in map[string]json.RawMessage
		if !readBody(w, r, &in) {
			return
		}
		f, err := m.filament(r.Context(), id)
		if err != nil {
			spoolmanFail(w, err)
			return
		}
		snap, err := m.snapshot()
		if err != nil {
			spoolmanFail(w, err)
			return
		}
		old := spoolSpecOf(*f)
		next, err := s.spoolFilamentEdit(old, in)
		if err != nil {
			fail(w, 400, "spool_filament_invalid", err.Error())
			return
		}
		body, err := spoolPatch(old, next, snap.fields)
		if err != nil {
			fail(w, 409, "spool_filament_invalid", err.Error())
			return
		}
		if len(body) > 0 {
			client, err := m.session()
			if err != nil {
				spoolmanFail(w, err)
				return
			}
			var updated spoolmanFilament
			if err := client.call(r.Context(), "PATCH", fmt.Sprintf("filament/%d", id), body, &updated); err != nil {
				spoolmanFail(w, err)
				return
			}
			m.storeFilament(updated)
			m.syncLibrary(r.Context(), id, false)
		}
		view, err := s.spoolFilament(r.Context(), id)
		if err != nil {
			spoolmanFail(w, err)
			return
		}
		writeJSON(w, 200, view)
	})
}

func (m *spoolmanService) filament(ctx context.Context, id int) (*spoolmanFilament, error) {
	snap, err := m.snapshot()
	if err != nil {
		return nil, err
	}
	for i := range snap.filaments {
		if snap.filaments[i].ID == id {
			f := snap.filaments[i]
			return &f, nil
		}
	}
	return m.fetchFilament(ctx, id)
}

func (s *Server) spoolFilament(ctx context.Context, id int) (*SpoolFilamentView, error) {
	f, err := s.spoolman.filament(ctx, id)
	if err != nil {
		return nil, err
	}
	snap, err := s.spoolman.snapshot()
	if err != nil {
		return nil, err
	}
	lib, _ := s.libraryDocument()
	view := s.spoolFilamentView(*f, snap, lib)
	return &view, nil
}

func (s *Server) writeSpool(w http.ResponseWriter, r *http.Request, id int, method, path string, body map[string]any) {
	client, err := s.spoolman.session()
	if err != nil {
		spoolmanFail(w, err)
		return
	}
	var updated spoolmanSpool
	if err := client.call(r.Context(), method, path, body, &updated); err != nil {
		var se *spoolmanError
		if errors.As(err, &se) && se.Status == 404 {
			err = errSpoolNotFound
		}
		spoolmanFail(w, err)
		return
	}
	s.spoolman.storeSpool(updated)
	sp, err := s.spoolmanSpool(r.Context(), id)
	if err != nil {
		spoolmanFail(w, err)
		return
	}
	writeJSON(w, 200, sp)
}

func spoolEdit(in map[string]json.RawMessage) (map[string]any, error) {
	body, extra := map[string]any{}, map[string]any{}
	for k, raw := range in {
		null := string(raw) == "null"
		switch k {
		case "remaining_g":
			var g float64
			if json.Unmarshal(raw, &g) != nil || g < 0 || g > 100000 {
				return nil, errors.New("remaining_g must be 0 to 100000 grams.")
			}
			body["remaining_weight"] = g
		case "archived":
			var b bool
			if json.Unmarshal(raw, &b) != nil {
				return nil, errors.New("archived must be true or false.")
			}
			body["archived"] = b
		case "comment", "location", "lot_nr":
			var text string
			if !null && json.Unmarshal(raw, &text) != nil {
				return nil, fmt.Errorf("%s must be text.", k)
			}
			if len(text) > 1024 {
				return nil, fmt.Errorf("%s is too long.", k)
			}
			body[k] = strings.TrimSpace(text)
		case "dried":
			if null {
				extra["dried"] = nil
				continue
			}
			var text string
			if json.Unmarshal(raw, &text) != nil {
				return nil, errors.New("dried must be an RFC 3339 time, \"now\" or null.")
			}
			t := time.Now().UTC()
			if text != "now" {
				parsed, err := time.Parse(time.RFC3339, text)
				if err != nil {
					return nil, errors.New("dried must be an RFC 3339 time, \"now\" or null.")
				}
				t = parsed.UTC()
			}
			extra["dried"] = string(must(json.Marshal(t.Format("2006-01-02T15:04:05Z"))))
		default:
			return nil, fmt.Errorf("%s can't be changed here.", k)
		}
	}
	if len(extra) > 0 {
		body["extra"] = extra
	}
	if len(body) == 0 {
		return nil, errors.New("Send at least one of remaining_g, archived, comment, location, lot_nr or dried.")
	}
	return body, nil
}

func (s *Server) spoolFilamentEdit(old spoolSpec, in map[string]json.RawMessage) (spoolSpec, error) {
	next := old.clone()
	for k, raw := range in {
		switch k {
		case "values":
			var values map[string]json.RawMessage
			if json.Unmarshal(raw, &values) != nil {
				return next, errors.New("values must be an object.")
			}
			for key, value := range values {
				var field *spoolValueField
				for i := range spoolValueFields {
					if spoolValueFields[i].key == key {
						field = &spoolValueFields[i]
					}
				}
				if field == nil {
					return next, fmt.Errorf("%s isn't a Spoolman value PancakeSlicer knows.", key)
				}
				if string(value) == "null" {
					delete(next.Values, key)
					continue
				}
				v, ok := decodeJSON(string(value))
				if strings.HasSuffix(field.kind, "_range") {
					r, isRange := rangeOf(v)
					if !ok || !isRange || r[0] > r[1] {
						return next, fmt.Errorf("%s must be [min, max].", key)
					}
					next.Values[key] = r
					continue
				}
				n, isNumber := numberOf(v)
				if !ok || !isNumber {
					return next, fmt.Errorf("%s must be a number.", key)
				}
				next.Values[key] = n
			}
		case "settings":
			next.Settings = map[string]string{}
			if string(raw) == "null" {
				continue
			}
			v, ok := decodeJSON(string(raw))
			obj, isObj := v.(map[string]any)
			if !ok || !isObj {
				return next, errors.New("settings must be an object of profile values.")
			}
			next.Settings = textMap(obj)
			if len(next.Settings) != len(obj) {
				return next, errors.New("settings values must be text, numbers or flat lists.")
			}
		case "nozzle_overrides":
			next.Overrides = map[string]map[string]string{}
			if string(raw) == "null" {
				continue
			}
			v, ok := decodeJSON(string(raw))
			obj, isObj := v.(map[string]any)
			if !ok || !isObj {
				return next, errors.New("nozzle_overrides must be an object keyed by nozzle diameter.")
			}
			for d, values := range obj {
				inner, isInner := values.(map[string]any)
				if _, valid := spoolDiameter(d); !valid || !isInner {
					return next, fmt.Errorf("nozzle_overrides: %s must be a nozzle diameter with an object of profile values.", d)
				}
				texts := textMap(inner)
				if len(texts) != len(inner) {
					return next, errors.New("nozzle_overrides values must be text, numbers or flat lists.")
				}
				if len(texts) > 0 {
					next.Overrides[d] = texts
				}
			}
		case "profile":
			var profile string
			if string(raw) != "null" && json.Unmarshal(raw, &profile) != nil {
				return next, errors.New("profile must be a catalog filament name.")
			}
			profile = strings.TrimSpace(profile)
			if into := s.catalog.FoldedInto(profile); into != "" {
				profile = into
			}
			if profile != "" && s.catalog.Filaments[profile] == nil {
				return next, fmt.Errorf("%s isn't a filament of the catalog.", profile)
			}
			next.Profile = profile
		default:
			return next, fmt.Errorf("%s can't be changed here.", k)
		}
	}
	return next, nil
}
