package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"time"

	"github.com/OrcaSlicer/OrcaSlicer/server/resolve"
)

type bundlePreset struct {
	Name     string            `json:"name"`
	Product  string            `json:"product"`
	Settings map[string]string `json:"settings"`
	Colour   string            `json:"colour"`
}

var (
	optionTypesOnce sync.Once
	optionTypes     map[string]string
	bundleMu        sync.Mutex
)

var orcaHostTypes = map[string]string{"moonraker": "octoprint", "octoprint": "octoprint", "prusalink": "prusalink", "duet": "duet", "repetier": "repetier", "flashforge": "flashforge", "elegoolink": "elegoolink"}

func (s *Server) pluginOptionTypes() map[string]string {
	optionTypesOnce.Do(func() {
		optionTypes = map[string]string{}
		var defs map[string]struct {
			Type string `json:"type"`
		}
		if s.cfg.Options != nil && json.Unmarshal(s.cfg.Options.plain, &defs) == nil {
			for k, d := range defs {
				optionTypes[k] = d.Type
			}
		}
	})
	return optionTypes
}

func (s *Server) bundleRegistryPath() string {
	return filepath.Join(s.cfg.DataDir, "plugins", "bundles.json")
}

func (s *Server) bundleRegistry() map[string]map[string]string {
	out := map[string]map[string]string{}
	if b, err := os.ReadFile(s.bundleRegistryPath()); err == nil {
		json.Unmarshal(b, &out)
	}
	return out
}

func (s *Server) saveBundleRegistry(reg map[string]map[string]string) error {
	b, err := json.MarshalIndent(reg, "", " ")
	if err != nil {
		return err
	}
	return writeFileAtomic(s.bundleRegistryPath(), append(b, '\n'))
}

func (s *Server) libraryName(list, id string) string {
	if id == "" {
		return ""
	}
	s.library.mu.Lock()
	e, err := s.library.read()
	s.library.mu.Unlock()
	if err != nil {
		return ""
	}
	var records []struct {
		ID   string `json:"id"`
		Name string `json:"name"`
	}
	json.Unmarshal(e.Document[list], &records)
	for _, r := range records {
		if r.ID == id {
			return r.Name
		}
	}
	return ""
}

func (s *Server) pluginWorld(current pluginContext) (map[string]any, error) {
	s.library.mu.Lock()
	e, err := s.library.read()
	s.library.mu.Unlock()
	if err != nil {
		return nil, err
	}
	connections := map[string]map[string]string{}
	for _, p := range s.sends.connections() {
		host := p.URL
		if host == "" && p.Host != "" {
			host = "http://" + p.Host
		}
		entry := map[string]string{"print_host": host, "host_type": orcaHostTypes[p.Kind], "kind": p.Kind}
		if orcaHostTypes[p.Kind] != "" {
			if secret, err := p.secret(); err == nil && secret != "" && p.Auth != "basic" {
				entry["printhost_apikey"] = secret
			}
		}
		if p.WebUI != "" {
			entry["print_host_webui"] = p.WebUI
		}
		connections[p.Printer] = entry
	}
	library := map[string]json.RawMessage{}
	for _, k := range []string{"printers", "filaments", "processes"} {
		if v, ok := e.Document[k]; ok {
			library[k] = v
		} else {
			library[k] = json.RawMessage("[]")
		}
	}
	return map[string]any{"current": current, "library": library, "connections": connections, "bundles": s.bundleRegistry(), "options": s.pluginOptionTypes()}, nil
}

func (s *Server) mutateLibrary(apply func(doc map[string]json.RawMessage) error) error {
	l := s.library
	l.mu.Lock()
	defer l.mu.Unlock()
	e, err := l.read()
	if err != nil {
		return err
	}
	revision := resolve.LibraryRevision(e.Document)
	doc := maps.Clone(e.Document)
	if err := apply(doc); err != nil {
		return err
	}
	if sameLibraryDocument(doc, e.Document) {
		return nil
	}
	previous := l.stored(e)
	if previous != nil {
		if dropped := droppedProfiles(previous, doc); len(dropped) > 0 {
			if owner, profile := slotUser(doc, dropped); profile.Name != "" {
				return fmt.Errorf("%s uses %s", owner, profile.Name)
			}
			if owner, profile, err := s.workspace.profileReference(dropped); err != nil {
				return err
			} else if profile.Name != "" {
				return fmt.Errorf("%s uses %s", owner, profile.Name)
			}
			dropCalibrations(doc, dropped)
		}
	}
	stampEdited(doc, e.Document, time.Now().UTC())
	if err := l.deviceDefaults(doc); err != nil {
		return err
	}
	next, err := l.catalog.ParseLibrary(doc, previous)
	if err != nil {
		return err
	}
	if kind, taken := takenName(previous, next); taken != "" {
		return fmt.Errorf("there's already a %s named %s", kind, taken)
	}
	doc["revision"] = json.RawMessage(fmt.Sprint(revision + 1))
	e.Document = doc
	if err := l.write(e); err != nil {
		return err
	}
	go s.reconcileConnections(doc, "plugin")
	return nil
}

func records(doc map[string]json.RawMessage, list string) ([]map[string]any, error) {
	var out []map[string]any
	if raw, ok := doc[list]; ok {
		if err := json.Unmarshal(raw, &out); err != nil {
			return nil, err
		}
	}
	return out, nil
}

func bumpRevision(r map[string]any) {
	n, _ := r["revision"].(float64)
	r["revision"] = n + 1
}

func (s *Server) cleanFilamentSettings(values map[string]string) map[string]any {
	allowed := s.catalog.FilamentSettings()
	out := map[string]any{}
	for k, v := range values {
		if !allowed[k] || slices.Contains(resolve.ColourKeys, k) || resolve.HiddenSetting(k) {
			continue
		}
		raw, _ := json.Marshal(v)
		if string(resolve.CanonicalValue(k, raw)) != string(raw) {
			continue
		}
		out[k] = v
	}
	return out
}

func uniqueName(taken map[string]bool, name string) string {
	if !taken[name] {
		return name
	}
	for i := 2; ; i++ {
		candidate := fmt.Sprintf("%s (%d)", name, i)
		if !taken[candidate] {
			return candidate
		}
	}
}

func (s *Server) productFilament(filaments []map[string]any, product string) (string, map[string]any) {
	for _, f := range filaments {
		if f["product"] == product && f["archived"] == nil {
			if settings, _ := f["settings"].(map[string]any); len(settings) == 0 {
				id, _ := f["id"].(string)
				return id, nil
			}
		}
	}
	taken := map[string]bool{}
	for _, f := range filaments {
		if name, ok := f["name"].(string); ok {
			taken[name] = true
		}
	}
	id := newID("profile")
	return id, map[string]any{"id": id, "name": uniqueName(taken, product), "revision": 0, "product": product}
}

func (s *Server) pluginAssignSlot(printer string, slot int, filament map[string]string, colour string) error {
	if colour != "" && !validHexColour(colour) {
		colour = ""
	}
	return s.mutateLibrary(func(doc map[string]json.RawMessage) error {
		printers, err := records(doc, "printers")
		if err != nil {
			return err
		}
		filaments, err := records(doc, "filaments")
		if err != nil {
			return err
		}
		var target string
		switch {
		case filament["library"] != "":
			for _, f := range filaments {
				if f["id"] == filament["library"] {
					target = filament["library"]
					if f["archived"] != nil {
						delete(f, "archived")
						bumpRevision(f)
					}
				}
			}
		case filament["product"] != "":
			if s.catalog.Filaments[filament["product"]] == nil {
				return fmt.Errorf("unknown filament product %s", filament["product"])
			}
			id, created := s.productFilament(filaments, filament["product"])
			if created != nil {
				filaments = append(filaments, created)
			}
			target = id
		}
		if target == "" {
			return errors.New("unknown filament")
		}
		for _, p := range printers {
			if p["id"] != printer {
				continue
			}
			slots, _ := p["slots"].([]any)
			if slot < 1 || slot > len(slots) {
				return fmt.Errorf("slot %d is out of range", slot)
			}
			entry, _ := slots[slot-1].(map[string]any)
			if entry == nil {
				return errors.New("bad slot")
			}
			entry["filament"] = target
			if colour != "" {
				entry["colour"] = strings.ToUpper(colour)
			}
			bumpRevision(p)
			doc["printers"] = must(json.Marshal(printers))
			doc["filaments"] = must(json.Marshal(filaments))
			return nil
		}
		return errors.New("unknown printer")
	})
}

func validHexColour(c string) bool {
	if len(c) != 7 && len(c) != 9 || c[0] != '#' {
		return false
	}
	return strings.Trim(strings.ToLower(c[1:]), "0123456789abcdef") == ""
}

func (s *Server) pluginUpdateFilament(id string, settings map[string]string) error {
	clean := s.cleanFilamentSettings(settings)
	return s.mutateLibrary(func(doc map[string]json.RawMessage) error {
		filaments, err := records(doc, "filaments")
		if err != nil {
			return err
		}
		for _, f := range filaments {
			if f["id"] == id {
				current, _ := f["settings"].(map[string]any)
				if current == nil {
					current = map[string]any{}
				}
				maps.Copy(current, clean)
				f["settings"] = current
				bumpRevision(f)
				doc["filaments"] = must(json.Marshal(filaments))
				return nil
			}
		}
		return errors.New("unknown filament")
	})
}

func (s *Server) pluginSyncBundle(bundle string, presets []bundlePreset) (map[string]string, error) {
	if bundle == "" || strings.ContainsAny(bundle, "/\\") || len(presets) > 2000 {
		return nil, errors.New("invalid bundle")
	}
	bundleMu.Lock()
	defer bundleMu.Unlock()
	reg := s.bundleRegistry()
	known := reg[bundle]
	if known == nil {
		known = map[string]string{}
	}
	ids := map[string]string{}
	var archive []string
	err := s.mutateLibrary(func(doc map[string]json.RawMessage) error {
		filaments, err := records(doc, "filaments")
		if err != nil {
			return err
		}
		byID := map[string]map[string]any{}
		taken := map[string]bool{}
		for _, f := range filaments {
			id, _ := f["id"].(string)
			byID[id] = f
			if name, ok := f["name"].(string); ok {
				taken[name] = true
			}
		}
		seen := map[string]bool{}
		for _, p := range presets {
			if p.Name == "" || resolve.ValidProfileName(p.Name) != nil || seen[p.Name] {
				continue
			}
			seen[p.Name] = true
			product := p.Product
			if s.catalog.Filaments[product] == nil {
				product = s.fallbackProduct(p.Settings)
			}
			if product == "" {
				continue
			}
			settings := s.cleanFilamentSettings(p.Settings)
			if id := known[p.Name]; id != "" && byID[id] != nil {
				f := byID[id]
				before := string(must(json.Marshal(f)))
				f["product"], f["settings"] = product, settings
				delete(f, "archived")
				if string(must(json.Marshal(f))) != before {
					bumpRevision(f)
				}
				ids[p.Name] = id
				continue
			}
			id := newID("profile")
			name := p.Name
			if taken[name] {
				name = uniqueName(taken, p.Name+" ("+bundle+")")
			}
			taken[name] = true
			rec := map[string]any{"id": id, "name": name, "revision": 0, "product": product, "settings": settings}
			filaments = append(filaments, rec)
			byID[id] = rec
			ids[p.Name] = id
		}
		used := usedFilaments(doc)
		kept := filaments[:0]
		for _, f := range filaments {
			id, _ := f["id"].(string)
			stale := false
			for name, kid := range known {
				if kid == id && ids[name] == "" {
					stale = true
				}
			}
			if stale && !used[id] {
				archive = append(archive, id)
				continue
			}
			if stale && f["archived"] == nil {
				f["archived"] = map[string]any{"at": float64(time.Now().UnixMilli()), "operationId": "plugin:" + bundle}
				bumpRevision(f)
			}
			kept = append(kept, f)
		}
		doc["filaments"] = must(json.Marshal(kept))
		return nil
	})
	if err != nil && len(archive) > 0 {
		archive = nil
		ids = map[string]string{}
		err = s.mutateLibrary(func(doc map[string]json.RawMessage) error {
			filaments, err := records(doc, "filaments")
			if err != nil {
				return err
			}
			for _, f := range filaments {
				id, _ := f["id"].(string)
				for name, kid := range known {
					if kid == id {
						ids[name] = id
						if f["archived"] == nil && !presetNamed(presets, name) {
							f["archived"] = map[string]any{"at": float64(time.Now().UnixMilli()), "operationId": "plugin:" + bundle}
							bumpRevision(f)
						}
					}
				}
			}
			doc["filaments"] = must(json.Marshal(filaments))
			return nil
		})
	}
	if err != nil {
		return nil, err
	}
	reg[bundle] = ids
	if len(ids) == 0 {
		delete(reg, bundle)
	}
	if err := s.saveBundleRegistry(reg); err != nil {
		return nil, err
	}
	if s.plugins != nil {
		s.plugins.wake()
	}
	return ids, nil
}

func presetNamed(presets []bundlePreset, name string) bool {
	for _, p := range presets {
		if p.Name == name {
			return true
		}
	}
	return false
}

func usedFilaments(doc map[string]json.RawMessage) map[string]bool {
	used := map[string]bool{}
	var printers []struct {
		Slots []struct {
			Filament string `json:"filament"`
		} `json:"slots"`
	}
	json.Unmarshal(doc["printers"], &printers)
	for _, p := range printers {
		for _, s := range p.Slots {
			used[s.Filament] = true
		}
	}
	return used
}

func (s *Server) fallbackProduct(settings map[string]string) string {
	material := strings.Trim(strings.Split(settings["filament_type"], ";")[0], "\" ")
	for _, candidate := range []string{"Generic " + material, "Generic PLA"} {
		if s.catalog.Filaments[candidate] != nil {
			return candidate
		}
	}
	return ""
}
