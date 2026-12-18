package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"math"
	"net/url"
	"os"
	"path/filepath"
	"slices"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/OrcaSlicer/OrcaSlicer/server/resolve"
)

type spoolmanLink struct {
	Filament string `json:"filament"`
	Remote   string `json:"remote,omitempty"`
	Local    string `json:"local,omitempty"`
}

type spoolmanSettings struct {
	URL       string                   `json:"url,omitempty"`
	LowStockG int                      `json:"low_stock_g"`
	MarginPct int                      `json:"margin_pct"`
	BookUsage string                   `json:"book_usage"`
	Links     map[string]*spoolmanLink `json:"links"`
}

type spoolmanService struct {
	s    *Server
	path string

	mu         sync.Mutex
	settings   spoolmanSettings
	url        string
	source     string
	detected   time.Time
	client     *spoolmanClient
	connected  bool
	version    string
	lastErr    string
	spools     []spoolmanSpool
	filaments  []spoolmanFilament
	fields     map[string]map[string]spoolmanField
	digest     string
	ensured    string
	fieldErr   string
	revision   uint64
	changed    chan struct{}
	listening  string
	stopListen context.CancelFunc
	live       bool

	kick   chan struct{}
	syncMu sync.Mutex
}

func newSpoolmanService(s *Server) *spoolmanService {
	m := &spoolmanService{s: s, path: filepath.Join(s.cfg.DataDir, "printers", "spoolman.json"), revision: uint64(time.Now().UnixMilli()), kick: make(chan struct{}, 1), changed: make(chan struct{})}
	m.settings = spoolmanSettings{LowStockG: 100, MarginPct: 10, BookUsage: "auto", Links: map[string]*spoolmanLink{}}
	if raw, err := os.ReadFile(m.path); err == nil {
		if err := json.Unmarshal(raw, &m.settings); err != nil {
			log.Printf("spoolman: %s: %v", m.path, err)
		}
	} else if !errors.Is(err, os.ErrNotExist) {
		log.Printf("spoolman: %v", err)
	}
	if m.settings.Links == nil {
		m.settings.Links = map[string]*spoolmanLink{}
	}
	if m.settings.BookUsage != "off" {
		m.settings.BookUsage = "auto"
	}
	return m
}

func (m *spoolmanService) saveLocked() error {
	b, err := json.MarshalIndent(m.settings, "", " ")
	if err != nil {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(m.path), 0o700); err != nil {
		return err
	}
	return writeFileAtomic(m.path, append(b, '\n'))
}

func (m *spoolmanService) bumpLocked() {
	m.revision++
	close(m.changed)
	m.changed = make(chan struct{})
}

func (m *spoolmanService) wait() <-chan struct{} {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.changed
}

func (m *spoolmanService) currentRevision() uint64 {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.revision
}

func (m *spoolmanService) trigger() {
	select {
	case m.kick <- struct{}{}:
	default:
	}
}

func (m *spoolmanService) run() {
	poll := time.NewTicker(60 * time.Second)
	defer poll.Stop()
	refresh := true
	for {
		libraryChanged := m.s.library.wait()
		ctx := context.Background()
		if refresh {
			m.refresh(ctx)
		}
		if _, errs := m.syncLibrary(ctx, 0, false); len(errs) > 0 {
			log.Printf("spoolman: %s", strings.Join(errs, "; "))
		}
		select {
		case <-poll.C:
			refresh = true
		case <-m.kick:
			refresh = true
		case <-libraryChanged:
			refresh = false
		}
		quiet := time.NewTimer(300 * time.Millisecond)
	settle:
		for {
			select {
			case <-m.kick:
				refresh = true
			case <-quiet.C:
				break settle
			}
		}
	}
}

func (m *spoolmanService) resolveURL(ctx context.Context) (*url.URL, string, error) {
	m.mu.Lock()
	configured, previous, source, detected := m.settings.URL, m.url, m.source, m.detected
	m.mu.Unlock()
	if configured != "" {
		u, err := spoolmanURL(configured)
		return u, "config", err
	}
	if previous != "" && source != "config" && time.Since(detected) < 10*time.Minute {
		u, err := spoolmanURL(previous)
		return u, source, err
	}
	var failures []string
	for _, p := range m.s.sends.connections() {
		if p.Kind != "moonraker" {
			continue
		}
		server, err := spoolmanFromMoonraker(ctx, p)
		if err != nil {
			failures = append(failures, p.Name+": "+err.Error())
			continue
		}
		if server == "" {
			continue
		}
		u, err := spoolmanURL(server)
		if err != nil {
			failures = append(failures, p.Name+": "+err.Error())
			continue
		}
		m.mu.Lock()
		m.detected = time.Now()
		m.mu.Unlock()
		return u, "printer:" + p.Name, nil
	}
	if len(failures) > 0 {
		return nil, "", errors.New("Couldn't ask the printers for Spoolman's address: " + strings.Join(failures, "; "))
	}
	return nil, "", nil
}

func (m *spoolmanService) fail(base *url.URL, source string, err error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	text := ""
	if base != nil {
		text = base.String()
	}
	message := ""
	if err != nil {
		message = err.Error()
	}
	if m.connected || m.url != text || m.source != source || m.lastErr != message {
		m.connected, m.url, m.source, m.lastErr = false, text, source, message
		m.bumpLocked()
	}
	if base == nil || m.listening != text {
		m.stopLocked()
	}
}

func (m *spoolmanService) stopLocked() {
	if m.stopListen != nil {
		m.stopListen()
	}
	m.stopListen, m.listening, m.live = nil, "", false
}

func (m *spoolmanService) refresh(ctx context.Context) error {
	base, source, err := m.resolveURL(ctx)
	if err != nil || base == nil {
		m.fail(base, source, err)
		return err
	}
	m.mu.Lock()
	client := m.client
	m.mu.Unlock()
	if client == nil || client.base.String() != base.String() {
		if client, err = newSpoolmanClient(ctx, m.s, base); err != nil {
			m.fail(base, source, err)
			return err
		}
	}
	var info struct {
		Version string `json:"version"`
	}
	var spools []spoolmanSpool
	var filaments []spoolmanFilament
	fields := map[string]map[string]spoolmanField{}
	err = client.call(ctx, "GET", "info", nil, &info)
	if err == nil {
		err = client.call(ctx, "GET", "spool?allow_archived=true", nil, &spools)
	}
	if err == nil {
		err = client.call(ctx, "GET", "filament", nil, &filaments)
	}
	for _, entity := range []string{"filament", "spool"} {
		var list []spoolmanField
		if err == nil {
			err = client.call(ctx, "GET", "field/"+entity, nil, &list)
		}
		fields[entity] = map[string]spoolmanField{}
		for _, f := range list {
			fields[entity][f.Key] = f
		}
	}
	if err != nil {
		m.mu.Lock()
		m.client = nil
		m.mu.Unlock()
		m.fail(base, source, err)
		return err
	}
	m.mu.Lock()
	ensured := m.ensured
	m.mu.Unlock()
	fieldErr := ""
	if ensured != base.String() {
		var failures []string
		for _, f := range spoolmanExtraFields {
			if _, ok := fields["filament"][f.Key]; ok {
				continue
			}
			var created []spoolmanField
			body := map[string]any{"name": f.Name, "field_type": f.FieldType, "order": f.Order}
			if f.Unit != "" {
				body["unit"] = f.Unit
			}
			if err := client.call(ctx, "POST", "field/filament/"+f.Key, body, &created); err != nil {
				failures = append(failures, f.Key+": "+err.Error())
				continue
			}
			fields["filament"][f.Key] = f
			for _, c := range created {
				if c.Key == f.Key {
					fields["filament"][f.Key] = c
				}
			}
		}
		if len(failures) > 0 {
			fieldErr = "Couldn't add Spoolman fields (" + strings.Join(failures, "; ") + ")."
		}
	}
	sort.Slice(spools, func(i, j int) bool { return spools[i].ID < spools[j].ID })
	sort.Slice(filaments, func(i, j int) bool { return filaments[i].ID < filaments[j].ID })
	sum := sha256.Sum256(must(json.Marshal([]any{info.Version, spools, filaments, fields, base.String(), source})))
	digest := hex.EncodeToString(sum[:])
	m.mu.Lock()
	defer m.mu.Unlock()
	if ensured != base.String() {
		m.fieldErr = fieldErr
		if fieldErr == "" {
			m.ensured = base.String()
		}
	}
	m.client = client
	if !m.connected || m.digest != digest || m.lastErr != "" {
		m.bumpLocked()
	}
	m.url, m.source, m.connected, m.version, m.lastErr = base.String(), source, true, info.Version, ""
	m.spools, m.filaments, m.fields, m.digest = spools, filaments, fields, digest
	if m.listening != base.String() {
		m.stopLocked()
		listenCtx, cancel := context.WithCancel(context.Background())
		m.stopListen, m.listening = cancel, base.String()
		go m.listen(listenCtx, base)
	}
	return nil
}

func (m *spoolmanService) listen(ctx context.Context, base *url.URL) {
	for ctx.Err() == nil {
		err := spoolmanListen(ctx, m.s, base, func() {
			m.mu.Lock()
			m.live = true
			m.mu.Unlock()
			m.trigger()
		}, m.trigger)
		m.mu.Lock()
		m.live = false
		m.mu.Unlock()
		if ctx.Err() != nil {
			return
		}
		if err != nil {
			log.Printf("spoolman: live updates: %v", err)
		}
		select {
		case <-ctx.Done():
			return
		case <-time.After(30 * time.Second):
		}
	}
}

func (m *spoolmanService) session() (*spoolmanClient, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if !m.connected || m.client == nil {
		return nil, errSpoolmanOff
	}
	return m.client, nil
}

func (m *spoolmanService) status() SpoolmanStatus {
	m.mu.Lock()
	defer m.mu.Unlock()
	out := SpoolmanStatus{Configured: m.url != "", URL: m.url, Source: m.source, Connected: m.connected, Version: m.version, Error: m.lastErr,
		LowStockG: m.settings.LowStockG, MarginPct: m.settings.MarginPct, BookUsage: m.settings.BookUsage, Revision: m.revision}
	if out.Error == "" && m.connected {
		out.Error = m.fieldErr
	}
	if !m.connected {
		out.Version = ""
	}
	return out
}

func (m *spoolmanService) storeSpool(sp spoolmanSpool) {
	m.mu.Lock()
	defer m.mu.Unlock()
	spools := slices.Clone(m.spools)
	if i := slices.IndexFunc(spools, func(s spoolmanSpool) bool { return s.ID == sp.ID }); i >= 0 {
		spools[i] = sp
	} else {
		spools = append(spools, sp)
		sort.Slice(spools, func(i, j int) bool { return spools[i].ID < spools[j].ID })
	}
	m.spools = spools
	m.bumpLocked()
}

func (m *spoolmanService) storeFilament(f spoolmanFilament) {
	m.mu.Lock()
	defer m.mu.Unlock()
	filaments, spools := slices.Clone(m.filaments), slices.Clone(m.spools)
	if i := slices.IndexFunc(filaments, func(x spoolmanFilament) bool { return x.ID == f.ID }); i >= 0 {
		filaments[i] = f
	} else {
		filaments = append(filaments, f)
		sort.Slice(filaments, func(i, j int) bool { return filaments[i].ID < filaments[j].ID })
	}
	for i := range spools {
		if spools[i].Filament.ID == f.ID {
			spools[i].Filament = f
		}
	}
	m.filaments, m.spools = filaments, spools
	m.bumpLocked()
}

type spoolmanSnapshot struct {
	spools    []spoolmanSpool
	filaments []spoolmanFilament
	fields    map[string]map[string]spoolmanField
	links     map[string]spoolmanLink
	lowStock  int
}

func (m *spoolmanService) snapshot() (*spoolmanSnapshot, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if !m.connected {
		return nil, errSpoolmanOff
	}
	out := &spoolmanSnapshot{spools: m.spools, filaments: m.filaments, fields: m.fields, links: map[string]spoolmanLink{}, lowStock: m.settings.LowStockG}
	for k, v := range m.settings.Links {
		out.links[k] = *v
	}
	return out, nil
}

func (m *spoolmanService) fetchSpool(ctx context.Context, id int) (*spoolmanSpool, error) {
	client, err := m.session()
	if err != nil {
		return nil, err
	}
	var sp spoolmanSpool
	if err := client.call(ctx, "GET", fmt.Sprintf("spool/%d", id), nil, &sp); err != nil {
		var se *spoolmanError
		if errors.As(err, &se) && se.Status == 404 {
			return nil, errSpoolNotFound
		}
		return nil, err
	}
	m.storeSpool(sp)
	return &sp, nil
}

func (m *spoolmanService) fetchFilament(ctx context.Context, id int) (*spoolmanFilament, error) {
	client, err := m.session()
	if err != nil {
		return nil, err
	}
	var f spoolmanFilament
	if err := client.call(ctx, "GET", fmt.Sprintf("filament/%d", id), nil, &f); err != nil {
		var se *spoolmanError
		if errors.As(err, &se) && se.Status == 404 {
			return nil, errSpoolFilamentNotFound
		}
		return nil, err
	}
	m.storeFilament(f)
	return &f, nil
}

var errSpoolFilamentNotFound = errors.New("Spoolman doesn't know that filament.")

func spoolmanColour(hex string) string {
	hex = strings.TrimPrefix(strings.TrimSpace(hex), "#")
	if len(hex) == 8 {
		hex = hex[:6]
	}
	if len(hex) != 6 || strings.Trim(strings.ToLower(hex), "0123456789abcdef") != "" {
		return ""
	}
	return "#" + strings.ToUpper(hex)
}

func spoolmanColours(f spoolmanFilament) []string {
	var out []string
	for _, c := range strings.Split(f.MultiColorHexes, ",") {
		if c = spoolmanColour(c); c != "" {
			out = append(out, c)
		}
	}
	return out
}

func vendorName(f spoolmanFilament) string {
	if f.Vendor == nil {
		return ""
	}
	return strings.TrimSpace(f.Vendor.Name)
}

func (s *Server) spoolSlots(lib *resolve.Library) map[int]*SpoolSlotRef {
	out := map[int]*SpoolSlotRef{}
	for _, p := range s.sends.connections() {
		if p.Printer == "" {
			continue
		}
		st, ok := s.sends.hub.current(p.Printer)
		if !ok || !st.Online {
			continue
		}
		units := map[int]bool{}
		for _, t := range st.Trays {
			if t.Kind != "external" && t.Kind != "ams-ht" {
				units[t.AMS] = true
			}
		}
		for _, t := range st.Trays {
			id, err := strconv.Atoi(strings.TrimPrefix(t.Spool, "spoolman:"))
			if err != nil || !strings.HasPrefix(t.Spool, "spoolman:") || id <= 0 || out[id] != nil {
				continue
			}
			out[id] = &SpoolSlotRef{Printer: p.Printer, Slot: slotID(t), Label: slotLabel(t, len(units))}
		}
	}
	return out
}

func locationSlot(lib *resolve.Library, location string) *SpoolSlotRef {
	if lib == nil {
		return nil
	}
	location = strings.TrimSpace(location)
	at := strings.LastIndex(location, " T")
	if at < 0 {
		return nil
	}
	i, err := strconv.Atoi(location[at+2:])
	if err != nil || i < 1 {
		return nil
	}
	for _, p := range lib.Printers {
		if p.Live() && p.Swap == "toolheads" && strings.EqualFold(p.Name, location[:at]) && i <= len(p.Slots) {
			return &SpoolSlotRef{Printer: p.ID, Slot: fmt.Sprintf("head%d", i-1), Label: fmt.Sprintf("T%d", i)}
		}
	}
	return nil
}

func (s *Server) spoolView(sp spoolmanSpool, snap *spoolmanSnapshot, lib *resolve.Library, slots map[int]*SpoolSlotRef) SpoolView {
	f := sp.Filament
	v := SpoolView{ID: sp.ID, FilamentID: f.ID, Name: strings.TrimSpace(f.Name), Vendor: vendorName(f), Material: strings.TrimSpace(f.Material),
		Color: spoolmanColour(f.ColorHex), Colors: spoolmanColours(f), RemainingG: sp.RemainingWeight, InitialG: sp.InitialWeight, UsedG: sp.UsedWeight,
		Price: sp.Price, Location: sp.Location, LotNr: sp.LotNr, Comment: sp.Comment, Archived: sp.Archived, FirstUsed: sp.FirstUsed, LastUsed: sp.LastUsed}
	if v.InitialG == nil {
		v.InitialG = f.Weight
	}
	v.SpoolWeightG = sp.SpoolWeight
	if v.SpoolWeightG == nil {
		v.SpoolWeightG = f.SpoolWeight
	}
	if v.SpoolWeightG == nil && f.Vendor != nil {
		v.SpoolWeightG = f.Vendor.EmptySpoolWeight
	}
	if v.Price == nil {
		v.Price = f.Price
	}
	if v.RemainingG != nil && v.InitialG != nil && *v.InitialG > 0 {
		pct := int(math.Round(math.Max(0, math.Min(100, *v.RemainingG / *v.InitialG * 100))))
		v.RemainingPct = &pct
	}
	if raw := sp.Extra["dried"]; raw != "" {
		var text string
		if json.Unmarshal([]byte(raw), &text) == nil {
			if t, ok := parseSpoolmanTime(text); ok {
				v.Dried = &t
			}
		}
	}
	v.Low = !sp.Archived && v.RemainingG != nil && snap.lowStock > 0 && *v.RemainingG < float64(snap.lowStock)
	if link, ok := snap.links[strconv.Itoa(f.ID)]; ok && lib != nil {
		if rec := lib.Filaments[link.Filament]; rec != nil {
			v.LibraryFilament = rec.ID
		}
	}
	if slot := slots[sp.ID]; slot != nil {
		v.Slot = slot
	} else if !sp.Archived {
		v.Slot = locationSlot(lib, sp.Location)
	}
	return v
}

func parseSpoolmanTime(text string) (time.Time, bool) {
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04:05.999999", "2006-01-02T15:04:05", "2006-01-02 15:04:05", "2006-01-02"} {
		if t, err := time.Parse(layout, strings.TrimSpace(text)); err == nil {
			return t.UTC(), true
		}
	}
	return time.Time{}, false
}

func (s *Server) spoolFilamentView(f spoolmanFilament, snap *spoolmanSnapshot, lib *resolve.Library) SpoolFilamentView {
	spec := spoolSpecOf(f)
	v := SpoolFilamentView{ID: f.ID, Name: strings.TrimSpace(f.Name), Vendor: vendorName(f), Material: strings.TrimSpace(f.Material), Color: spoolmanColour(f.ColorHex),
		Colors: spoolmanColours(f), Density: f.Density, Diameter: f.Diameter, WeightG: f.Weight, SpoolWeightG: f.SpoolWeight, Price: f.Price, Profile: spec.Profile,
		Values: map[string]any{}, NozzleOverrides: map[string]map[string]any{}, Settings: map[string]any{}}
	if v.SpoolWeightG == nil && f.Vendor != nil {
		v.SpoolWeightG = f.Vendor.EmptySpoolWeight
	}
	for k, value := range spec.Values {
		v.Values[k] = value
	}
	for k, value := range spec.Settings {
		v.Settings[k] = value
	}
	for d, values := range spec.Overrides {
		v.NozzleOverrides[d] = map[string]any{}
		for k, value := range values {
			v.NozzleOverrides[d][k] = value
		}
	}
	if link, ok := snap.links[strconv.Itoa(f.ID)]; ok && lib != nil {
		if rec := lib.Filaments[link.Filament]; rec != nil {
			v.LibraryFilament = rec.ID
		}
	}
	for _, sp := range snap.spools {
		if sp.Filament.ID == f.ID && !sp.Archived {
			v.Spools++
		}
	}
	return v
}
