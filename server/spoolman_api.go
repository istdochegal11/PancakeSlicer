package main

import (
	"context"
	"errors"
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
	return SpoolmanStatus{LowStockG: 100, MarginPct: 10, BookUsage: "auto"}
}

func (s *Server) spoolmanSpools(ctx context.Context, includeArchived bool) ([]SpoolView, error) {
	return nil, errSpoolmanOff
}

func (s *Server) spoolmanSpool(ctx context.Context, id int) (*SpoolView, error) {
	return nil, errSpoolmanOff
}

func (s *Server) spoolmanUse(ctx context.Context, id int, grams float64) error {
	return errSpoolmanOff
}

func (s *Server) spoolmanSetLocation(ctx context.Context, id int, location string) error {
	return errSpoolmanOff
}

func (s *Server) spoolmanLibraryFilament(ctx context.Context, filamentID int) (string, error) {
	return "", errSpoolmanOff
}
