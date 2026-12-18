package main

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"math"
	"slices"
	"sort"
	"strconv"
	"strings"

	"github.com/OrcaSlicer/OrcaSlicer/server/resolve"
)

type spoolValueField struct {
	key, field, kind string
	native           bool
}

var spoolValueFields = []spoolValueField{
	{"flow_ratio", "orca_flow_ratio", "float", false},
	{"pressure_advance", "orca_pressure_advance", "float", false},
	{"max_volumetric_speed", "orca_max_volumetric_speed", "float", false},
	{"nozzle_temp", "settings_extruder_temp", "integer", true},
	{"nozzle_temp_initial", "pancake_nozzle_temp_initial", "integer", false},
	{"nozzle_temp_range", "pancake_nozzle_temp_range", "integer_range", false},
	{"bed_temp", "settings_bed_temp", "integer", true},
	{"bed_temp_textured", "pancake_bed_temp_textured", "integer", false},
	{"bed_temp_smooth", "pancake_bed_temp_smooth", "integer", false},
	{"bed_temp_cool", "pancake_bed_temp_cool", "integer", false},
	{"fan_range", "pancake_fan_range", "integer_range", false},
	{"shrinkage_xy", "pancake_shrinkage_xy", "float", false},
	{"shrinkage_z", "pancake_shrinkage_z", "float", false},
	{"drying_temp", "pancake_drying_temp", "integer", false},
	{"drying_time", "pancake_drying_time", "integer", false},
}

var spoolmanExtraFields = []spoolmanField{
	{Key: "orca_flow_ratio", Name: "Flow ratio", FieldType: "float", Order: 100},
	{Key: "orca_pressure_advance", Name: "Pressure advance", FieldType: "float", Order: 101},
	{Key: "orca_max_volumetric_speed", Name: "Max volumetric speed", FieldType: "float", Unit: "mm³/s", Order: 102},
	{Key: "pancake_profile", Name: "Basisprofil", FieldType: "text", Order: 110},
	{Key: "pancake_nozzle_temp_initial", Name: "Düse erste Schicht", FieldType: "integer", Unit: "°C", Order: 111},
	{Key: "pancake_nozzle_temp_range", Name: "Düse min/max", FieldType: "integer_range", Unit: "°C", Order: 112},
	{Key: "pancake_bed_temp_textured", Name: "Bett texturiert", FieldType: "integer", Unit: "°C", Order: 113},
	{Key: "pancake_bed_temp_smooth", Name: "Bett glatt", FieldType: "integer", Unit: "°C", Order: 114},
	{Key: "pancake_bed_temp_cool", Name: "Bett Cool Plate", FieldType: "integer", Unit: "°C", Order: 115},
	{Key: "pancake_fan_range", Name: "Lüfter min/max", FieldType: "integer_range", Unit: "%", Order: 116},
	{Key: "pancake_shrinkage_xy", Name: "Schrumpfung XY", FieldType: "float", Unit: "%", Order: 117},
	{Key: "pancake_shrinkage_z", Name: "Schrumpfung Z", FieldType: "float", Unit: "%", Order: 118},
	{Key: "pancake_drying_temp", Name: "Trocknen Temperatur", FieldType: "integer", Unit: "°C", Order: 119},
	{Key: "pancake_drying_time", Name: "Trocknen Dauer", FieldType: "integer", Unit: "h", Order: 120},
	{Key: "pancake_settings", Name: "Weitere Profilwerte", FieldType: "text", Order: 121},
	{Key: "pancake_nozzle_overrides", Name: "Werte pro Düse", FieldType: "text", Order: 122},
}

var spoolPlates = [][2]string{{"hot_plate_temp", "hot_plate_temp_initial_layer"}, {"textured_plate_temp", "textured_plate_temp_initial_layer"},
	{"cool_plate_temp", "cool_plate_temp_initial_layer"}, {"eng_plate_temp", "eng_plate_temp_initial_layer"},
	{"supertack_plate_temp", "supertack_plate_temp_initial_layer"}, {"textured_cool_plate_temp", "textured_cool_plate_temp_initial_layer"}}

var spoolPlateFields = map[string]string{"hot_plate_temp": "bed_temp_smooth", "textured_plate_temp": "bed_temp_textured", "cool_plate_temp": "bed_temp_cool"}

var spoolInverse = map[string]string{
	"filament_flow_ratio": "flow_ratio", "pressure_advance": "pressure_advance", "filament_max_volumetric_speed": "max_volumetric_speed",
	"nozzle_temperature": "nozzle_temp", "nozzle_temperature_initial_layer": "nozzle_temp_initial",
	"hot_plate_temp": "bed_temp_smooth", "textured_plate_temp": "bed_temp_textured", "cool_plate_temp": "bed_temp_cool",
	"filament_shrink": "shrinkage_xy", "filament_shrinkage_compensation_z": "shrinkage_z",
}

var spoolInverseRange = map[string]struct {
	key   string
	side  int
	other string
}{
	"nozzle_temperature_range_low":  {"nozzle_temp_range", 0, "nozzle_temperature_range_high"},
	"nozzle_temperature_range_high": {"nozzle_temp_range", 1, "nozzle_temperature_range_low"},
	"fan_min_speed":                 {"fan_range", 0, "fan_max_speed"},
	"fan_max_speed":                 {"fan_range", 1, "fan_min_speed"},
}

type spoolSpec struct {
	Material  string
	Vendor    string
	Density   *float64
	Diameter  *float64
	Weight    *float64
	Price     *float64
	Values    map[string]any
	Settings  map[string]string
	Overrides map[string]map[string]string
	Profile   string
}

func (sp spoolSpec) clone() spoolSpec {
	out := sp
	out.Values, out.Settings, out.Overrides = maps.Clone(sp.Values), maps.Clone(sp.Settings), map[string]map[string]string{}
	for k, v := range sp.Overrides {
		out.Overrides[k] = maps.Clone(v)
	}
	return out
}

func fmtNum(f float64) string {
	return strconv.FormatFloat(math.Round(f*1e6)/1e6, 'f', -1, 64)
}

func numberOf(v any) (float64, bool) {
	switch n := v.(type) {
	case float64:
		return n, !math.IsNaN(n) && !math.IsInf(n, 0)
	case int:
		return float64(n), true
	case json.Number:
		f, err := n.Float64()
		return f, err == nil
	case string:
		f, err := strconv.ParseFloat(strings.TrimSpace(n), 64)
		return f, err == nil && !math.IsNaN(f) && !math.IsInf(f, 0)
	}
	return 0, false
}

func rangeOf(v any) ([]float64, bool) {
	switch r := v.(type) {
	case []float64:
		return r, len(r) == 2
	case []any:
		if len(r) != 2 {
			return nil, false
		}
		lo, ok1 := numberOf(r[0])
		hi, ok2 := numberOf(r[1])
		return []float64{lo, hi}, ok1 && ok2
	case string:
		text := strings.TrimSpace(r)
		if strings.HasPrefix(text, "[") {
			var list []any
			dec := json.NewDecoder(strings.NewReader(text))
			dec.UseNumber()
			if dec.Decode(&list) == nil {
				return rangeOf(list)
			}
		}
		for _, sep := range []string{",", ";", "-", "–"} {
			if a, b, ok := strings.Cut(text, sep); ok {
				return rangeOf([]any{a, b})
			}
		}
	}
	return nil, false
}

func decodeJSON(raw string) (any, bool) {
	var v any
	dec := json.NewDecoder(strings.NewReader(raw))
	dec.UseNumber()
	if dec.Decode(&v) != nil {
		return nil, false
	}
	return v, true
}

func decodeSpoolValue(raw, kind string) (any, bool) {
	v, ok := decodeJSON(raw)
	if !ok || v == nil {
		return nil, false
	}
	if text, isText := v.(string); isText {
		if inner, ok := decodeJSON(text); ok && inner != nil {
			if _, still := inner.(string); !still {
				v = inner
			}
		}
	}
	if strings.HasSuffix(kind, "_range") {
		r, ok := rangeOf(v)
		if !ok {
			return nil, false
		}
		return r, true
	}
	n, ok := numberOf(v)
	if !ok {
		return nil, false
	}
	return n, true
}

func extraText(raw string) string {
	var text string
	if json.Unmarshal([]byte(raw), &text) != nil {
		return ""
	}
	return strings.TrimSpace(text)
}

func anyText(v any) (string, bool) {
	switch t := v.(type) {
	case string:
		return t, true
	case json.Number:
		return t.String(), true
	case float64:
		return fmtNum(t), true
	case bool:
		if t {
			return "1", true
		}
		return "0", true
	case []any:
		parts := make([]string, 0, len(t))
		for _, item := range t {
			text, ok := anyText(item)
			if !ok {
				return "", false
			}
			parts = append(parts, text)
		}
		return strings.Join(parts, ","), true
	}
	return "", false
}

func textMap(v any) map[string]string {
	obj, _ := v.(map[string]any)
	out := map[string]string{}
	for k, item := range obj {
		if text, ok := anyText(item); ok && k != "" {
			out[k] = text
		}
	}
	return out
}

func spoolSpecOf(f spoolmanFilament) spoolSpec {
	sp := spoolSpec{Material: strings.TrimSpace(f.Material), Vendor: vendorName(f), Density: f.Density, Diameter: f.Diameter, Weight: f.Weight, Price: f.Price,
		Values: map[string]any{}, Settings: map[string]string{}, Overrides: map[string]map[string]string{}}
	for _, vf := range spoolValueFields {
		if vf.native {
			value := f.ExtruderTemp
			if vf.field == "settings_bed_temp" {
				value = f.BedTemp
			}
			if value != nil {
				sp.Values[vf.key] = *value
			}
			continue
		}
		if raw, ok := f.Extra[vf.field]; ok {
			if v, ok := decodeSpoolValue(raw, vf.kind); ok {
				sp.Values[vf.key] = v
			}
		}
	}
	sp.Profile = extraText(f.Extra["pancake_profile"])
	if v, ok := decodeJSON(extraText(f.Extra["pancake_settings"])); ok {
		sp.Settings = textMap(v)
	}
	if v, ok := decodeJSON(extraText(f.Extra["pancake_nozzle_overrides"])); ok {
		obj, _ := v.(map[string]any)
		for d, values := range obj {
			if m := textMap(values); len(m) > 0 {
				sp.Overrides[d] = m
			}
		}
	}
	return sp
}

func (sp spoolSpec) number(key string) (float64, bool) {
	v, ok := sp.Values[key]
	if !ok {
		return 0, false
	}
	return numberOf(v)
}

func (sp spoolSpec) orcaSettings(withSettings bool) map[string]string {
	out := map[string]string{}
	whole := func(f float64) string { return strconv.FormatInt(int64(math.Round(f)), 10) }
	if sp.Material != "" {
		material := sp.Material
		if enum := resolve.OptionEnum("filament_type"); len(enum) > 0 {
			material = ""
			for _, e := range enum {
				if strings.EqualFold(e, sp.Material) {
					material = e
				}
			}
		}
		if material != "" {
			out["filament_type"] = material
		}
	}
	if sp.Vendor != "" {
		out["filament_vendor"] = sp.Vendor
	}
	if sp.Density != nil && *sp.Density > 0 {
		out["filament_density"] = fmtNum(*sp.Density)
	}
	if sp.Diameter != nil && *sp.Diameter > 0 {
		out["filament_diameter"] = fmtNum(*sp.Diameter)
	}
	if sp.Price != nil && sp.Weight != nil && *sp.Weight > 0 {
		out["filament_cost"] = fmtNum(math.Round(*sp.Price / *sp.Weight * 1000 * 100) / 100)
	}
	if t, ok := sp.number("nozzle_temp"); ok {
		out["nozzle_temperature"], out["nozzle_temperature_initial_layer"] = whole(t), whole(t)
	}
	if t, ok := sp.number("nozzle_temp_initial"); ok {
		out["nozzle_temperature_initial_layer"] = whole(t)
	}
	if r, ok := rangeOf(sp.Values["nozzle_temp_range"]); ok {
		out["nozzle_temperature_range_low"], out["nozzle_temperature_range_high"] = whole(r[0]), whole(r[1])
	}
	if t, ok := sp.number("bed_temp"); ok {
		for _, plate := range spoolPlates {
			out[plate[0]], out[plate[1]] = whole(t), whole(t)
		}
	}
	for _, plate := range spoolPlates {
		if t, ok := sp.number(spoolPlateFields[plate[0]]); ok {
			out[plate[0]], out[plate[1]] = whole(t), whole(t)
		}
	}
	if r, ok := rangeOf(sp.Values["fan_range"]); ok {
		out["fan_min_speed"], out["fan_max_speed"] = whole(r[0]), whole(r[1])
	}
	if f, ok := sp.number("flow_ratio"); ok {
		out["filament_flow_ratio"] = fmtNum(f)
	}
	if f, ok := sp.number("pressure_advance"); ok {
		out["pressure_advance"], out["enable_pressure_advance"] = fmtNum(f), "1"
	}
	if f, ok := sp.number("max_volumetric_speed"); ok {
		out["filament_max_volumetric_speed"] = fmtNum(f)
	}
	if f, ok := sp.number("shrinkage_xy"); ok {
		out["filament_shrink"] = fmtNum(f) + "%"
	}
	if f, ok := sp.number("shrinkage_z"); ok {
		out["filament_shrinkage_compensation_z"] = fmtNum(f) + "%"
	}
	if withSettings {
		maps.Copy(out, sp.Settings)
	}
	return out
}

func normSetting(v string) string {
	v = strings.TrimSpace(v)
	parts := strings.Split(v, ",")
	if len(parts) > 1 && !slices.ContainsFunc(parts, func(p string) bool { return strings.TrimSpace(p) != strings.TrimSpace(parts[0]) }) {
		v = strings.TrimSpace(parts[0])
	}
	if f, err := strconv.ParseFloat(v, 64); err == nil {
		return fmtNum(f)
	}
	return v
}

func sameSpoolSetting(a, b string) bool { return a == b || normSetting(a) == normSetting(b) }

func sameSettings(a, b map[string]string) bool {
	if len(a) != len(b) {
		return false
	}
	for k, v := range a {
		if w, ok := b[k]; !ok || !sameSpoolSetting(v, w) {
			return false
		}
	}
	return true
}

func parseSetting(v string) (float64, bool) {
	return numberOf(strings.TrimSuffix(normSetting(v), "%"))
}

func settingJSON(key, text string) json.RawMessage {
	if resolve.OptionKind(key) == "strings" {
		return must(json.Marshal(resolve.NativeStrings(text)))
	}
	return must(json.Marshal(text))
}

func settingText(raw json.RawMessage) (string, bool) {
	v, ok := decodeJSON(string(raw))
	if !ok || v == nil {
		return "", false
	}
	if list, isList := v.([]any); isList && len(list) == 1 {
		v = list[0]
	}
	return anyText(v)
}

func (s *Server) spoolClean(values map[string]string, calibration bool) map[string]string {
	allowed := s.catalog.FilamentSettings()
	out := map[string]string{}
	for k, v := range values {
		if calibration && !resolve.CalibrationKey(k) {
			continue
		}
		if !(allowed[k] || calibration && k == resolve.TemperatureOffset) || slices.Contains(resolve.ColourKeys, k) || resolve.HiddenSetting(k) {
			continue
		}
		raw := settingJSON(k, v)
		if string(resolve.CanonicalValue(k, raw)) != string(raw) {
			continue
		}
		out[k] = v
	}
	return out
}

func encodedSettings(values map[string]string) map[string]any {
	out := map[string]any{}
	for k, v := range values {
		out[k] = settingJSON(k, v)
	}
	return out
}

func spoolTokens(text string) []string {
	return strings.FieldsFunc(strings.ToLower(text), func(r rune) bool {
		return r == ' ' || r == '-' || r == '_' || r == '/' || r == '+' || r == '(' || r == ')' || r == ','
	})
}

func (s *Server) spoolProduct(sp spoolSpec, f spoolmanFilament) string {
	if p := sp.Profile; p != "" {
		if into := s.catalog.FoldedInto(p); into != "" {
			p = into
		}
		if s.catalog.Filaments[p] != nil {
			return p
		}
	}
	words := map[string]bool{}
	for _, w := range spoolTokens(f.Name + " " + extraText(f.Extra["variant"])) {
		words[w] = true
	}
	vendor := vendorName(f)
	best, bestScore := "", math.MinInt
	for id, p := range s.catalog.Filaments {
		lower := strings.ToLower(id)
		prefixed := vendor != "" && strings.HasPrefix(lower, strings.ToLower(vendor)+" ")
		if vendor == "" || !prefixed && !strings.EqualFold(p.Brand, vendor) || sp.Material != "" && !strings.EqualFold(p.Type, sp.Material) || s.catalog.FoldedInto(id) != "" {
			continue
		}
		if prefixed {
			lower = strings.TrimPrefix(lower, strings.ToLower(vendor))
		} else {
			lower = strings.TrimPrefix(lower, strings.ToLower(p.Brand))
		}
		score := 0
		for _, w := range spoolTokens(lower) {
			if words[w] {
				score += 2
			} else {
				score--
			}
		}
		if score > bestScore || score == bestScore && (len(id) < len(best) || len(id) == len(best) && id < best) {
			best, bestScore = id, score
		}
	}
	if best != "" {
		return best
	}
	for _, material := range []string{sp.Material, strings.ToUpper(sp.Material)} {
		if material != "" && s.catalog.Filaments["Generic "+material] != nil {
			return "Generic " + material
		}
	}
	return s.fallbackProduct(map[string]string{})
}

func spoolProfileName(f spoolmanFilament) string {
	name, vendor := strings.TrimSpace(f.Name), vendorName(f)
	if name == "" {
		name = strings.TrimSpace(f.Material)
	}
	if vendor != "" && !strings.HasPrefix(strings.ToLower(name), strings.ToLower(vendor)+" ") {
		name = strings.TrimSpace(vendor + " " + name)
	}
	if name == "" {
		name = fmt.Sprintf("Spoolman filament %d", f.ID)
	}
	if r := []rune(name); len(r) > 190 {
		name = strings.TrimSpace(string(r[:190]))
	}
	return name
}

func spoolDiameter(key string) (float64, bool) {
	d, err := strconv.ParseFloat(strings.TrimSpace(key), 64)
	return d, err == nil && d > 0 && d < 10
}

type spoolDesired struct {
	Name      string                       `json:"name"`
	Product   string                       `json:"product"`
	Colour    string                       `json:"colour"`
	Settings  map[string]string            `json:"settings"`
	Overrides map[string]map[string]string `json:"overrides"`
}

func (s *Server) spoolDesired(f spoolmanFilament) spoolDesired {
	sp := spoolSpecOf(f)
	d := spoolDesired{Name: spoolProfileName(f), Product: s.spoolProduct(sp, f), Colour: spoolmanColour(f.ColorHex),
		Settings: s.spoolClean(sp.orcaSettings(true), false), Overrides: map[string]map[string]string{}}
	for key, values := range sp.Overrides {
		if dia, ok := spoolDiameter(key); ok {
			if clean := s.spoolClean(values, true); len(clean) > 0 {
				d.Overrides[fmtNum(dia)] = clean
			}
		}
	}
	return d
}

func (d spoolDesired) hash() string {
	norm := map[string]any{"name": d.Name, "product": d.Product, "settings": normMap(d.Settings)}
	overrides := map[string]any{}
	for k, v := range d.Overrides {
		overrides[k] = normMap(v)
	}
	norm["overrides"] = overrides
	return digestOf(norm)
}

func normMap(values map[string]string) map[string]string {
	out := map[string]string{}
	for k, v := range values {
		out[k] = normSetting(v)
	}
	return out
}

func digestOf(v any) string {
	sum := sha256.Sum256(must(json.Marshal(v)))
	return hex.EncodeToString(sum[:16])
}

func (s *Server) specFromLibrary(old spoolSpec, local map[string]string) spoolSpec {
	present := s.spoolClean(old.orcaSettings(true), false)
	sp := old.clone()
	lookup := func(k string) (string, bool) {
		if v, ok := local[k]; ok {
			return v, true
		}
		v, ok := present[k]
		return v, ok
	}
	inverse := func(k, v string, has bool) bool {
		switch k {
		case "filament_density", "filament_diameter":
			if !has {
				return true
			}
			f, ok := parseSetting(v)
			if !ok || f <= 0 {
				return false
			}
			if k == "filament_density" {
				sp.Density = &f
			} else {
				sp.Diameter = &f
			}
			return true
		case "filament_type":
			if has && strings.TrimSpace(v) != "" {
				sp.Material = strings.TrimSpace(v)
			}
			return true
		case "filament_cost":
			if !has {
				return true
			}
			c, ok := parseSetting(v)
			if !ok || sp.Weight == nil || *sp.Weight <= 0 {
				return false
			}
			price := math.Round(c**sp.Weight/1000*100) / 100
			sp.Price = &price
			return true
		}
		if key, ok := spoolInverse[k]; ok {
			if !has {
				delete(sp.Values, key)
				return true
			}
			f, ok := parseSetting(v)
			if ok {
				sp.Values[key] = f
			}
			return ok
		}
		if r, ok := spoolInverseRange[k]; ok {
			if !has {
				delete(sp.Values, r.key)
				return true
			}
			f, ok := parseSetting(v)
			if !ok {
				return false
			}
			pair := []float64{f, f}
			if cur, ok := rangeOf(sp.Values[r.key]); ok {
				pair = slices.Clone(cur)
			} else if other, ok := lookup(r.other); ok {
				if o, ok := parseSetting(other); ok {
					pair[1-r.side] = o
				}
			}
			pair[r.side] = f
			sp.Values[r.key] = pair
			return true
		}
		return false
	}
	keys := func(a, b map[string]string) []string {
		out := make([]string, 0, len(a)+len(b))
		for k := range a {
			out = append(out, k)
		}
		for k := range b {
			if _, ok := a[k]; !ok {
				out = append(out, k)
			}
		}
		sort.Strings(out)
		return out
	}
	for _, k := range keys(local, present) {
		lv, has := local[k]
		pv, was := present[k]
		if has && was && sameSpoolSetting(lv, pv) || !has && !was {
			continue
		}
		if !inverse(k, lv, has) {
			if has {
				sp.Settings[k] = lv
			} else {
				delete(sp.Settings, k)
			}
		}
	}
	for _, settle := range []bool{false, true} {
		after := s.spoolClean(sp.orcaSettings(true), false)
		for _, k := range keys(local, after) {
			lv, has := local[k]
			pv, is := after[k]
			if has && is && sameSpoolSetting(lv, pv) || !has && !is || !settle && inverse(k, lv, has) {
				continue
			}
			if has {
				sp.Settings[k] = lv
			} else {
				delete(sp.Settings, k)
			}
		}
	}
	base := s.spoolClean(sp.orcaSettings(false), false)
	for k, v := range sp.Settings {
		if b, ok := base[k]; ok && sameSpoolSetting(b, v) {
			delete(sp.Settings, k)
		}
	}
	return sp
}

func (s *Server) overridesFromLibrary(old spoolSpec, cals []spoolCal, diameters []float64) map[string]map[string]string {
	out := map[string]map[string]string{}
	for k, v := range old.Overrides {
		out[k] = maps.Clone(v)
	}
	keyOf := func(d float64) string {
		for k := range out {
			if dia, ok := spoolDiameter(k); ok && resolve.SameMm(dia, d) {
				return k
			}
		}
		return fmtNum(d)
	}
	set := func(d float64, values map[string]string) {
		key := keyOf(d)
		next := map[string]string{}
		for k, v := range out[key] {
			if !resolve.CalibrationKey(k) {
				next[k] = v
			}
		}
		maps.Copy(next, values)
		if len(next) == 0 {
			delete(out, key)
		} else {
			out[key] = next
		}
	}
	wanted := func(d float64) map[string]string {
		key := keyOf(d)
		return s.spoolClean(out[key], true)
	}
	seen := map[string]bool{}
	for _, c := range cals {
		seen[fmtNum(c.nozzle)] = true
	}
	changed := map[string]map[string]string{}
	for _, c := range cals {
		if !sameSettings(c.values, wanted(c.nozzle)) {
			changed[fmtNum(c.nozzle)] = c.values
		}
	}
	for d, values := range changed {
		dia, _ := spoolDiameter(d)
		set(dia, values)
	}
	for _, d := range diameters {
		if !seen[fmtNum(d)] && len(wanted(d)) > 0 {
			set(d, map[string]string{})
		}
	}
	return out
}

func sameValue(a, b any) bool {
	if a == nil || b == nil {
		return a == nil && b == nil
	}
	if ra, ok := rangeOf(a); ok {
		rb, ok := rangeOf(b)
		return ok && fmtNum(ra[0]) == fmtNum(rb[0]) && fmtNum(ra[1]) == fmtNum(rb[1])
	}
	na, ok1 := numberOf(a)
	nb, ok2 := numberOf(b)
	return ok1 && ok2 && fmtNum(na) == fmtNum(nb)
}

func samePtr(a, b *float64) bool {
	if a == nil || b == nil {
		return a == nil && b == nil
	}
	return fmtNum(*a) == fmtNum(*b)
}

func encodeSpoolValue(v any, fieldType string) (string, error) {
	switch fieldType {
	case "integer", "float":
		n, ok := numberOf(v)
		if !ok {
			return "", errors.New("expected a number")
		}
		if fieldType == "integer" {
			return strconv.FormatInt(int64(math.Round(n)), 10), nil
		}
		return fmtNum(n), nil
	case "integer_range", "float_range":
		r, ok := rangeOf(v)
		if !ok {
			return "", errors.New("expected [min, max]")
		}
		if fieldType == "integer_range" {
			return string(must(json.Marshal([]int64{int64(math.Round(r[0])), int64(math.Round(r[1]))}))), nil
		}
		return "[" + fmtNum(r[0]) + "," + fmtNum(r[1]) + "]", nil
	case "text":
		if r, ok := rangeOf(v); ok {
			return string(must(json.Marshal(fmtNum(r[0]) + "-" + fmtNum(r[1])))), nil
		}
		if n, ok := numberOf(v); ok {
			return string(must(json.Marshal(fmtNum(n)))), nil
		}
		if text, ok := v.(string); ok {
			return string(must(json.Marshal(text))), nil
		}
	}
	return "", fmt.Errorf("Spoolman's field is a %s field", fieldType)
}

func spoolFieldType(fields map[string]map[string]spoolmanField, key string) (string, error) {
	f, ok := fields["filament"][key]
	if !ok {
		return "", fmt.Errorf("Spoolman has no %s field yet", key)
	}
	return f.FieldType, nil
}

func spoolPatch(old, next spoolSpec, fields map[string]map[string]spoolmanField) (map[string]any, error) {
	body, extra := map[string]any{}, map[string]any{}
	if next.Material != old.Material && next.Material != "" {
		body["material"] = next.Material
	}
	for _, p := range []struct {
		name      string
		old, next *float64
	}{{"density", old.Density, next.Density}, {"diameter", old.Diameter, next.Diameter}, {"price", old.Price, next.Price}} {
		if !samePtr(p.old, p.next) && p.next != nil {
			body[p.name] = *p.next
		}
	}
	for _, vf := range spoolValueFields {
		ov, nv := old.Values[vf.key], next.Values[vf.key]
		if sameValue(ov, nv) {
			continue
		}
		if vf.native {
			if n, ok := numberOf(nv); ok {
				body[vf.field] = int64(math.Round(n))
			} else {
				body[vf.field] = nil
			}
			continue
		}
		fieldType, err := spoolFieldType(fields, vf.field)
		if err != nil {
			return nil, err
		}
		if nv == nil {
			extra[vf.field] = nil
			continue
		}
		enc, err := encodeSpoolValue(nv, fieldType)
		if err != nil {
			return nil, fmt.Errorf("%s: %w", vf.key, err)
		}
		extra[vf.field] = enc
	}
	text := func(key string, changed bool, empty bool, value any) error {
		if !changed {
			return nil
		}
		fieldType, err := spoolFieldType(fields, key)
		if err != nil {
			return err
		}
		if fieldType != "text" {
			return fmt.Errorf("Spoolman's %s field isn't a text field", key)
		}
		if empty {
			extra[key] = nil
			return nil
		}
		raw, ok := value.(string)
		if !ok {
			raw = string(must(json.Marshal(value)))
		}
		extra[key] = string(must(json.Marshal(raw)))
		return nil
	}
	if err := text("pancake_settings", !sameSettings(old.Settings, next.Settings), len(next.Settings) == 0, next.Settings); err != nil {
		return nil, err
	}
	sameOverrides := len(old.Overrides) == len(next.Overrides)
	for k, v := range old.Overrides {
		sameOverrides = sameOverrides && sameSettings(v, next.Overrides[k])
	}
	if err := text("pancake_nozzle_overrides", !sameOverrides, len(next.Overrides) == 0, next.Overrides); err != nil {
		return nil, err
	}
	if err := text("pancake_profile", old.Profile != next.Profile, next.Profile == "", next.Profile); err != nil {
		return nil, err
	}
	if len(extra) > 0 {
		body["extra"] = extra
	}
	return body, nil
}
