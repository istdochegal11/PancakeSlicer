package main

import (
	"bufio"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"math"
	"net/http"
	"os"
	"slices"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/OrcaSlicer/OrcaSlicer/server/resolve"
)

type spoolUsage struct {
	Filament int     `json:"filament"`
	Slot     string  `json:"slot"`
	Grams    float64 `json:"grams"`
	Spool    *int    `json:"spool,omitempty"`
	Booked   bool    `json:"booked,omitempty"`
	Error    string  `json:"error,omitempty"`
}

const usageWatchLimit = 72 * time.Hour

func jobGrams(j *Job) map[int]float64 {
	j.mu.Lock()
	raw := j.slice
	j.mu.Unlock()
	out := map[int]float64{}
	var record sliceRecord
	if json.Unmarshal(raw, &record) == nil && record.Statistics != nil {
		for _, e := range record.Statistics.Extruders {
			if e.ID >= 0 && e.ID < u1MaxFilaments && e.G > 0 {
				out[e.ID] += e.G
			}
		}
	}
	if len(out) > 0 || j.Request.Output != "gcode" {
		return out
	}
	f, err := os.Open(j.OutputPath("gcode"))
	if err != nil {
		return out
	}
	defer f.Close()
	if st, err := f.Stat(); err == nil {
		for i, g := range gcodeGrams(f, st.Size()) {
			if g > 0 && i < u1MaxFilaments {
				out[i] = g
			}
		}
	}
	return out
}

func gcodeGrams(file io.ReaderAt, size int64) []float64 {
	const window = 512 << 10
	for _, part := range [][2]int64{{max(0, size-window), size}, {0, min(size, window)}} {
		sc := bufio.NewScanner(io.NewSectionReader(file, part[0], part[1]-part[0]))
		sc.Buffer(make([]byte, 64<<10), 1<<20)
		for sc.Scan() {
			value, ok := strings.CutPrefix(sc.Text(), "; filament used [g] =")
			if !ok {
				continue
			}
			out := []float64{}
			for _, field := range strings.Split(value, ",") {
				g, _ := strconv.ParseFloat(strings.TrimSpace(field), 64)
				out = append(out, g)
			}
			return out
		}
	}
	return nil
}

func traySlots(st PrinterStatus) []slotReport {
	out := []slotReport{}
	for _, t := range st.Trays {
		out = append(out, slotReport{Slot: slotID(t), SpoolID: t.SpoolID, Tray: slotTray{Type: t.Type}})
	}
	return out
}

func (s *Server) sendUsage(j *Job, p *PrinterConfig, headMap [][2]int, trays map[int]string) []spoolUsage {
	grams := jobGrams(j)
	lib, err := s.libraryDocument()
	if len(grams) == 0 || err != nil {
		return nil
	}
	used := make([]int, 0, len(grams))
	for i := range grams {
		used = append(used, i)
	}
	sort.Ints(used)
	var reports []slotReport
	if st, ok := s.sends.hub.current(p.Printer); ok && st.Online {
		reports = traySlots(st)
	}
	mapping := trays
	if mapping == nil && p.Kind == "moonraker" && (len(headMap) > 0 || headReports(reports)) {
		pairs := headMap
		if len(pairs) == 0 {
			for _, i := range used {
				pairs = append(pairs, [2]int{i, i})
			}
		}
		mapping = map[int]string{}
		for _, pair := range pairs {
			mapping[pair[0]] = fmt.Sprintf("head%d", pair[1])
		}
	}
	if mapping == nil {
		mapping = s.filamentSlotMap(j, p.Printer, lib, reports, nil, used)
	}
	out := []spoolUsage{}
	for _, i := range used {
		u := spoolUsage{Filament: i, Slot: mapping[i], Grams: math.Round(grams[i]*100) / 100}
		if t, ok := s.slotTarget(p.Printer, lib, u.Slot, reports); ok && t.report != nil && t.report.SpoolID != nil {
			u.Spool = ptr(*t.report.SpoolID)
		}
		out = append(out, u)
	}
	return out
}

func (s *Server) wireSpoolUsage() {
	hub := s.sends.hub
	hub.mu.Lock()
	hub.enrich = func(key string, st *PrinterStatus) {
		s.enrichTrays(key, st)
		if len(st.Nozzles) > 0 {
			nozzles := slices.Clone(st.Nozzles)
			go s.syncPrinterNozzles(key, nozzles)
		}
	}
	hub.mu.Unlock()
	h := s.sends.history
	if h == nil {
		return
	}
	var book, watch []Transfer
	h.mu.Lock()
	h.ended = func(t Transfer) { go s.bookUsage(t) }
	latest := map[string]int{}
	for i, t := range h.list {
		if t.Start {
			latest[t.Printer] = i
		}
	}
	for i, t := range h.list {
		switch {
		case len(t.Usage) == 0:
		case t.JobEnd == "finished" && t.Booking == "" && t.JobEndAt != nil && time.Since(*t.JobEndAt) < 2*24*time.Hour:
			book = append(book, t)
		case latest[t.Printer] == i && t.JobEnd == "" && (t.Outcome == "printing" || t.Outcome == "unconfirmed") && time.Since(t.Started) < usageWatchLimit:
			watch = append(watch, t)
		}
	}
	h.mu.Unlock()
	for _, t := range book {
		go s.bookUsage(t)
	}
	for _, t := range watch {
		s.watchUsage(t.ID)
	}
}

func (s *Server) watchUsage(id string) {
	go func() {
		ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		st := s.spoolmanStatus(ctx)
		cancel()
		if !st.Configured || st.BookUsage != "auto" {
			return
		}
		release := s.sends.hub.subscribe()
		defer release()
		deadline := time.NewTimer(usageWatchLimit)
		defer deadline.Stop()
		tick := time.NewTicker(30 * time.Second)
		defer tick.Stop()
		for s.sends.history.usagePending(id) {
			select {
			case <-deadline.C:
				return
			case <-tick.C:
			}
		}
	}()
}

func (s *Server) printerBooksItself(ctx context.Context, key string) (bool, error) {
	p := s.sends.printer(key)
	if p == nil || p.Kind != "moonraker" {
		return false, nil
	}
	secret, err := p.secret()
	if err != nil {
		return false, err
	}
	h, base, err := httpSession(ctx, p, secret)
	if err != nil {
		return false, err
	}
	var reply struct {
		Result struct {
			Connected bool              `json:"spoolman_connected"`
			Pending   []json.RawMessage `json:"pending_reports"`
		} `json:"result"`
	}
	code, err := h.call(ctx, "GET", base.JoinPath("/server/spoolman/status").String(), nil, &reply)
	switch {
	case code == http.StatusNotFound:
		return false, nil
	case err != nil:
		return false, err
	}
	return reply.Result.Connected || len(reply.Result.Pending) > 0, nil
}

func (s *Server) bookUsage(t Transfer) {
	h := s.sends.history
	if h == nil || t.JobEnd != "finished" || len(t.Usage) == 0 || t.Booking != "" {
		return
	}
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Minute)
	defer cancel()
	state := "booking"
	if st := s.spoolmanStatus(ctx); !st.Configured || st.BookUsage != "auto" {
		state = "off"
	} else if self, err := s.printerBooksItself(ctx, t.Printer); err != nil {
		state = "unknown"
		log.Printf("spool usage: %s on %s not booked: couldn't tell whether the printer books it itself: %v", t.Filename, t.Name, err)
	} else if self {
		state = "printer"
	}
	if !h.claimUsage(t.ID, state) || state != "booking" {
		return
	}
	lib, err := s.libraryDocument()
	if err != nil {
		lib = &resolve.Library{}
	}
	var reports []slotReport
	if st, ok := s.sends.hub.current(t.Printer); ok && st.Online {
		reports = traySlots(st)
	}
	idx, _ := s.freshSpools(ctx)
	usage := append([]spoolUsage{}, t.Usage...)
	for i := range usage {
		u := &usage[i]
		id := 0
		if target, ok := s.slotTarget(t.Printer, lib, u.Slot, reports); ok {
			if target.report != nil && target.report.SpoolID != nil {
				id = *target.report.SpoolID
			} else if sp := idx.at(target.location); sp != nil {
				id = sp.ID
			}
		}
		if id == 0 && u.Spool != nil {
			id = *u.Spool
		}
		if id == 0 {
			u.Error = newFailure("slot_spool_no_spool").Error
			continue
		}
		u.Spool = ptr(id)
		if err := s.spoolmanUse(ctx, id, u.Grams); err != nil {
			u.Error = err.Error()
		} else {
			u.Booked = true
		}
	}
	h.finishUsage(t.ID, usage)
	s.freshSpools(ctx)
	audit(map[string]any{"event": "spool_usage_booked", "printer": t.Printer, "send": t.ID, "job_id": t.Job, "usage": usage})
}
