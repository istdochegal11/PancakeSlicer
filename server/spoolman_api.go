package main

import (
	"context"
	"errors"
	"fmt"
	"strconv"
	"strings"
	"time"
)

var errSpoolmanOff = errors.New("Spoolman isn't connected.")

type SpoolSlotRef struct {
	Printer string `json:"printer"`
	Slot    string `json:"slot"`
	Label   string `json:"label"`
}

type SpoolView struct {
	ID              int           `json:"id"`
	FilamentID      int           `json:"filament_id"`
	Name            string        `json:"name"`
	Vendor          string        `json:"vendor,omitempty"`
	Material        string        `json:"material,omitempty"`
	Color           string        `json:"color,omitempty"`
	Colors          []string      `json:"colors,omitempty"`
	RemainingG      *float64      `json:"remaining_g,omitempty"`
	InitialG        *float64      `json:"initial_g,omitempty"`
	UsedG           float64       `json:"used_g"`
	RemainingPct    *int          `json:"remaining_pct,omitempty"`
	SpoolWeightG    *float64      `json:"spool_weight_g,omitempty"`
	Price           *float64      `json:"price,omitempty"`
	Location        string        `json:"location,omitempty"`
	LotNr           string        `json:"lot_nr,omitempty"`
	Comment         string        `json:"comment,omitempty"`
	Archived        bool          `json:"archived"`
	Dried           *time.Time    `json:"dried,omitempty"`
	FirstUsed       *time.Time    `json:"first_used,omitempty"`
	LastUsed        *time.Time    `json:"last_used,omitempty"`
	Low             bool          `json:"low"`
	LibraryFilament string        `json:"library_filament,omitempty"`
	Slot            *SpoolSlotRef `json:"slot,omitempty"`
}

type SpoolFilamentView struct {
	ID              int                       `json:"id"`
	Name            string                    `json:"name"`
	Vendor          string                    `json:"vendor,omitempty"`
	Material        string                    `json:"material,omitempty"`
	Color           string                    `json:"color,omitempty"`
	Colors          []string                  `json:"colors,omitempty"`
	Density         *float64                  `json:"density,omitempty"`
	Diameter        *float64                  `json:"diameter,omitempty"`
	WeightG         *float64                  `json:"weight_g,omitempty"`
	SpoolWeightG    *float64                  `json:"spool_weight_g,omitempty"`
	Price           *float64                  `json:"price,omitempty"`
	Profile         string                    `json:"profile,omitempty"`
	Values          map[string]any            `json:"values"`
	NozzleOverrides map[string]map[string]any `json:"nozzle_overrides"`
	Settings        map[string]any            `json:"settings"`
	LibraryFilament string                    `json:"library_filament,omitempty"`
	Spools          int                       `json:"spools"`
}

type SpoolmanStatus struct {
	Configured bool   `json:"configured"`
	URL        string `json:"url,omitempty"`
	Source     string `json:"source,omitempty"`
	Connected  bool   `json:"connected"`
	Version    string `json:"version,omitempty"`
	Error      string `json:"error,omitempty"`
	LowStockG  int    `json:"low_stock_g"`
	MarginPct  int    `json:"margin_pct"`
	BookUsage  string `json:"book_usage"`
	Revision   uint64 `json:"revision"`
}

func (s *Server) spoolmanStatus(ctx context.Context) SpoolmanStatus {
	return s.spoolman.status()
}

func (s *Server) spoolmanSpools(ctx context.Context, includeArchived bool) ([]SpoolView, error) {
	snap, err := s.spoolman.snapshot()
	if err != nil {
		return nil, err
	}
	lib, _ := s.libraryDocument()
	slots := s.spoolSlots(lib)
	out := []SpoolView{}
	for _, sp := range snap.spools {
		if includeArchived || !sp.Archived {
			out = append(out, s.spoolView(sp, snap, lib, slots))
		}
	}
	return out, nil
}

func (s *Server) spoolmanSpool(ctx context.Context, id int) (*SpoolView, error) {
	snap, err := s.spoolman.snapshot()
	if err != nil {
		return nil, err
	}
	var found *spoolmanSpool
	for i := range snap.spools {
		if snap.spools[i].ID == id {
			found = &snap.spools[i]
		}
	}
	if found == nil {
		if found, err = s.spoolman.fetchSpool(ctx, id); err != nil {
			return nil, err
		}
		if snap, err = s.spoolman.snapshot(); err != nil {
			return nil, err
		}
	}
	lib, _ := s.libraryDocument()
	view := s.spoolView(*found, snap, lib, s.spoolSlots(lib))
	return &view, nil
}

func (s *Server) spoolmanUse(ctx context.Context, id int, grams float64) error {
	client, err := s.spoolman.session()
	if err != nil {
		return err
	}
	var updated spoolmanSpool
	if err := client.call(ctx, "PUT", fmt.Sprintf("spool/%d/use", id), map[string]any{"use_weight": grams}, &updated); err != nil {
		var se *spoolmanError
		if errors.As(err, &se) && se.Status == 404 {
			return errSpoolNotFound
		}
		return err
	}
	s.spoolman.storeSpool(updated)
	return nil
}

func (s *Server) spoolmanSetLocation(ctx context.Context, id int, location string) error {
	client, err := s.spoolman.session()
	if err != nil {
		return err
	}
	var updated spoolmanSpool
	if err := client.call(ctx, "PATCH", fmt.Sprintf("spool/%d", id), map[string]any{"location": strings.TrimSpace(location)}, &updated); err != nil {
		var se *spoolmanError
		if errors.As(err, &se) && se.Status == 404 {
			return errSpoolNotFound
		}
		return err
	}
	s.spoolman.storeSpool(updated)
	return nil
}

func (s *Server) spoolmanLibraryFilament(ctx context.Context, filamentID int) (string, error) {
	linked := func() (string, error) {
		snap, err := s.spoolman.snapshot()
		if err != nil {
			return "", err
		}
		link, ok := snap.links[strconv.Itoa(filamentID)]
		if !ok {
			return "", nil
		}
		lib, err := s.libraryDocument()
		if err != nil {
			return "", err
		}
		if f := lib.Filaments[link.Filament]; f != nil && (f.Live() || f.Archived.OperationID != "spoolman") {
			return f.ID, nil
		}
		return "", nil
	}
	if id, err := linked(); err != nil || id != "" {
		return id, err
	}
	if _, err := s.spoolman.filament(ctx, filamentID); err != nil {
		return "", err
	}
	_, errs := s.spoolman.syncLibrary(ctx, filamentID, true)
	id, err := linked()
	if err == nil && id == "" {
		err = errors.New("Couldn't make a library profile for that Spoolman filament: " + strings.Join(errs, "; "))
	}
	return id, err
}
