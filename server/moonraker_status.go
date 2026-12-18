package main

import (
	"context"
	"math"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"time"
)

type moonrakerStatus struct {
	PrintStats struct {
		State         string  `json:"state"`
		Filename      string  `json:"filename"`
		PrintDuration float64 `json:"print_duration"`
		TotalDuration float64 `json:"total_duration"`
		Message       string  `json:"message"`
		Info          struct {
			Current *int `json:"current_layer"`
			Total   *int `json:"total_layer"`
		} `json:"info"`
	} `json:"print_stats"`
	SD struct {
		Progress     *float64 `json:"progress"`
		FilePosition *float64 `json:"file_position"`
	} `json:"virtual_sdcard"`
	Display struct {
		Progress *float64 `json:"progress"`
	} `json:"display_status"`
	Toolhead struct {
		Extruder string `json:"extruder"`
	} `json:"toolhead"`
	Extruder  *moonrakerHeater    `json:"extruder"`
	Extruder1 *moonrakerHeater    `json:"extruder1"`
	Extruder2 *moonrakerHeater    `json:"extruder2"`
	Extruder3 *moonrakerHeater    `json:"extruder3"`
	Bed       *moonrakerHeater    `json:"heater_bed"`
	Tasks     *moonrakerTaskHeads `json:"print_task_config"`
}

type moonrakerTaskHeads struct {
	Exist   []bool   `json:"filament_exist"`
	Type    []string `json:"filament_type"`
	SubType []string `json:"filament_sub_type"`
	Vendor  []string `json:"filament_vendor"`
	Color   []string `json:"filament_color_rgba"`
	Spool   []int    `json:"filament_spool_id"`
}

const moonrakerTaskFields = "filament_exist,filament_type,filament_sub_type,filament_vendor,filament_color_rgba,filament_spool_id"

func (c *moonrakerTaskHeads) trays() []AMSTray {
	if c == nil || len(c.Exist) == 0 {
		return nil
	}
	at := func(list []string, i int) string {
		if i < len(list) {
			return strings.TrimSpace(list[i])
		}
		return ""
	}
	trays := make([]AMSTray, len(c.Exist))
	for i := range trays {
		t := AMSTray{Kind: "head", ID: i, Slot: i}
		if c.Exist[i] {
			if t.Type = strings.ToUpper(at(c.Type, i)); t.Type == "NONE" {
				t.Type = ""
			}
			t.Name = strings.TrimSpace(at(c.Vendor, i) + " " + at(c.SubType, i))
			if rgba := at(c.Color, i); len(rgba) >= 6 {
				t.Color = "#" + strings.ToUpper(rgba[:6])
			}
		}
		if i < len(c.Spool) && c.Spool[i] > 0 {
			t.Spool, t.SpoolID = "spoolman:"+strconv.Itoa(c.Spool[i]), ptr(c.Spool[i])
		}
		trays[i] = t
	}
	return trays
}

func (s moonrakerStatus) activeExtruder() *moonrakerHeater {
	heater := map[string]*moonrakerHeater{"extruder1": s.Extruder1, "extruder2": s.Extruder2, "extruder3": s.Extruder3}[s.Toolhead.Extruder]
	if heater == nil {
		return s.Extruder
	}
	return heater
}

type moonrakerHeater struct {
	Temperature    float64  `json:"temperature"`
	Target         float64  `json:"target"`
	NozzleDiameter *float64 `json:"nozzle_diameter"`
}

type moonrakerMetadata struct {
	EstimatedTime *float64 `json:"estimated_time"`
	StartByte     *float64 `json:"gcode_start_byte"`
	EndByte       *float64 `json:"gcode_end_byte"`
	LayerCount    *int     `json:"layer_count"`
}

func statusMoonraker(ctx context.Context, h *hostSession, base *url.URL) (PrinterStatus, error) {
	st := PrinterStatus{Online: true}
	var q struct {
		Result struct {
			Status moonrakerStatus `json:"status"`
		} `json:"result"`
	}
	code, err := h.call(ctx, "GET", base.JoinPath("/printer/objects/query").String()+"?print_stats&virtual_sdcard&display_status&toolhead=extruder&extruder&extruder1&extruder2&extruder3&heater_bed&print_task_config="+moonrakerTaskFields, nil, &q)
	if err != nil {
		if code == http.StatusServiceUnavailable || code == http.StatusBadRequest {
			st.State, st.Detail = "error", err.Error()
			return st, nil
		}
		return st, err
	}
	s := q.Result.Status
	var metadata moonrakerMetadata
	if s.PrintStats.Filename != "" && (s.PrintStats.State == "printing" || s.PrintStats.State == "paused") {
		var response struct {
			Result moonrakerMetadata `json:"result"`
		}
		target := base.JoinPath("/server/files/metadata")
		query := target.Query()
		query.Set("filename", s.PrintStats.Filename)
		target.RawQuery = query.Encode()
		code, err := h.call(ctx, "GET", target.String(), nil, &response)
		if err == nil {
			metadata = response.Result
		} else if code != http.StatusNotFound {
			st.Messages = append(st.Messages, PrinterMessage{Code: "moonraker_metadata", Message: "Oops! Couldn't read print file metadata: " + err.Error()})
		}
	}
	applyMoonrakerJob(&st, s, metadata)
	if heater := s.activeExtruder(); heater != nil {
		st.Nozzle = &Temp{Actual: heater.Temperature, Target: heater.Target}
	}
	if s.Bed != nil {
		st.Bed = &Temp{Actual: s.Bed.Temperature, Target: s.Bed.Target}
	}
	st.Trays = s.Tasks.trays()
	for i, heater := range []*moonrakerHeater{s.Extruder, s.Extruder1, s.Extruder2, s.Extruder3} {
		if heater != nil && heater.NozzleDiameter != nil && *heater.NozzleDiameter >= 0.1 && *heater.NozzleDiameter <= 2 {
			st.Nozzles = append(st.Nozzles, NozzleStatus{ID: i, Extruder: i, Diameter: *heater.NozzleDiameter})
		}
	}
	return st, nil
}

func applyMoonrakerJob(st *PrinterStatus, s moonrakerStatus, metadata moonrakerMetadata) {
	stats := s.PrintStats
	st.Detail, st.File = stats.State, stats.Filename
	st.State = map[string]string{"standby": "idle", "printing": "printing", "paused": "paused", "complete": "finished", "cancelled": "idle", "error": "failed"}[stats.State]
	if stats.State == "error" && stats.Message != "" {
		st.Detail = stats.Message
	}
	st.Layer, st.Layers = stats.Info.Current, stats.Info.Total
	if st.State != "printing" && st.State != "paused" {
		return
	}
	if st.Layers == nil {
		st.Layers = metadata.LayerCount
	}
	progress := s.SD.Progress
	if position, start, end := s.SD.FilePosition, metadata.StartByte, metadata.EndByte; position != nil && start != nil && end != nil && *end > *start {
		progress = ptr((*position - *start) / (*end - *start))
	}
	if progress != nil {
		progress = ptr(math.Max(0, math.Min(1, *progress)))
	}
	fileProgress := progress
	if progress == nil {
		progress = s.Display.Progress
	}
	if progress != nil {
		st.Progress = ptr(math.Max(0, math.Min(1, *progress)))
	}
	duration := stats.PrintDuration
	st.Elapsed = ptr(int(math.Max(0, math.Floor(duration))))
	if fileProgress != nil && *fileProgress >= 0.01 && duration > 0 {
		total := duration / *fileProgress
		st.FileEstimate = ptr(int(math.Floor(total)))
		st.Remaining = ptr(int(math.Max(0, math.Floor(total-duration))))
	}
	if metadata.EstimatedTime != nil && *metadata.EstimatedTime > 0 {
		st.SlicerEstimate = ptr(int(math.Floor(*metadata.EstimatedTime)))
		st.Remaining = ptr(int(math.Max(0, math.Floor(*metadata.EstimatedTime-duration))))
	}
	if stats.TotalDuration > 0 {
		started := time.Now().Add(-time.Duration(stats.TotalDuration * float64(time.Second))).UTC()
		st.StartedAt = &started
	}
}
