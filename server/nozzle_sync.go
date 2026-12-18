package main

import (
	"context"
	"encoding/json"
	"fmt"
	"log"
	"strings"
	"time"

	"github.com/OrcaSlicer/OrcaSlicer/server/resolve"
)

func supportsNozzleSync(kind string) bool {
	return kind == "moonraker" || kind == "bambu-lan"
}

func (s *Server) nozzleVariantFor(printer *resolve.Printer, extruder int, diameter float64) string {
	if v := s.catalog.Variant(printer.Model, diameter); v != "" {
		if m := s.catalog.Machine(v); m != nil && max(1, len(resolve.ConfigList(m.Config["nozzle_diameter"]))) == len(printer.Nozzles) {
			return v
		}
	}
	for _, preset := range printer.NozzlePresets {
		if resolve.SameMm(preset.Diameter, diameter) && extruder < len(preset.Variants) && preset.Variants[extruder] != "" {
			if m := s.catalog.Machine(preset.Variants[extruder]); m != nil {
				return preset.Variants[extruder]
			}
		}
	}
	return ""
}

func (s *Server) ensureSyncedNozzles(key string) {
	if s.sends == nil || key == "" {
		return
	}
	conn := s.sends.printer(key)
	if conn == nil || !conn.SyncNozzles {
		return
	}
	if st, ok := s.sends.hub.current(key); ok && st.Online && len(st.Nozzles) > 0 {
		s.syncPrinterNozzles(key, st.Nozzles)
		return
	}
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	if st, ok := s.sends.hub.watched(ctx, key, 3*time.Second, func(st PrinterStatus) bool { return st.Online && len(st.Nozzles) > 0 }); ok {
		s.syncPrinterNozzles(key, st.Nozzles)
	}
}

func (s *Server) syncPrinterNozzles(key string, reported []NozzleStatus) {
	if s.sends == nil || s.library == nil || s.catalog == nil || len(reported) == 0 {
		return
	}
	conn := s.sends.printer(key)
	if conn == nil || !conn.SyncNozzles {
		return
	}
	byExtruder := map[int]NozzleStatus{}
	for _, n := range reported {
		if n.Rack || n.Abnormal || n.Diameter < 0.1 || n.Diameter > 2 {
			continue
		}
		byExtruder[n.Extruder] = n
	}
	if len(byExtruder) == 0 {
		return
	}
	s.nozzleSyncMu.Lock()
	defer s.nozzleSyncMu.Unlock()
	lib, err := s.libraryDocument()
	if err != nil {
		return
	}
	printer := lib.Printers[key]
	if printer == nil || !printer.Live() || len(printer.Nozzles) == 0 {
		return
	}
	nextNozzles := make([]resolve.Nozzle, len(printer.Nozzles))
	changed := false
	for i, cur := range printer.Nozzles {
		next := cur
		if rep, ok := byExtruder[i]; ok {
			next.Diameter = rep.Diameter
			if v := s.nozzleVariantFor(printer, i, rep.Diameter); v != "" {
				next.Variant = v
			}
			switch rep.Flow {
			case "high_flow":
				next.Volume = "High Flow"
			case "standard":
				next.Volume = "Standard"
			}
			if !resolve.SameMm(cur.Diameter, next.Diameter) || cur.Variant != next.Variant || cur.Volume != next.Volume {
				changed = true
			}
		}
		nextNozzles[i] = next
	}
	if !changed {
		return
	}
	var encodedNozzles []any
	rawNozzles, err := json.Marshal(nextNozzles)
	if err != nil || json.Unmarshal(rawNozzles, &encodedNozzles) != nil {
		return
	}
	err = s.mutateLibrary(func(doc map[string]json.RawMessage) error {
		printers, err := records(doc, "printers")
		if err != nil {
			return err
		}
		updated := false
		for _, rec := range printers {
			if rec["id"] != key || rec["archived"] != nil {
				continue
			}
			rec["nozzles"] = encodedNozzles
			bumpRevision(rec)
			updated = true
			break
		}
		if !updated {
			return nil
		}
		raw, err := json.Marshal(printers)
		if err != nil {
			return err
		}
		doc["printers"] = raw
		return nil
	})
	if err != nil {
		log.Printf("nozzle sync: %s (%s): %v", printer.Name, key, err)
		return
	}
	sizes := make([]string, len(nextNozzles))
	for i, n := range nextNozzles {
		sizes[i] = fmt.Sprintf("%gmm", n.Diameter)
	}
	log.Printf("nozzle sync: updated %s (%s) nozzles to [%s]", printer.Name, key, strings.Join(sizes, ", "))
}
