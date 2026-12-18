package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"mime"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"
)

var (
	pluginSendStarted  func(j *Job, t Transfer)
	pluginSendFinished func(j *Job, t Transfer)
)

var browserLifecycleEvents = map[string]bool{
	"NewProject": true, "ProjectOpened": true, "ProjectBeforeSave": true, "ProjectAfterSave": true, "ProjectClosed": true, "ProjectDirtyChanged": true,
	"PlateCreated": true, "PlateDeleted": true, "PlateSelected": true, "PlateRenamed": true,
	"ObjectAdded": true, "ObjectDeleted": true, "ObjectRenamed": true, "ObjectChanged": true, "ObjectTransformed": true,
}

var modelExtensions = map[string]bool{".3mf": true, ".stl": true, ".obj": true, ".step": true, ".stp": true, ".amf": true}

type pluginFileOffer struct {
	ID     string `json:"id"`
	Plugin string `json:"plugin"`
	Name   string `json:"name"`
	Size   int64  `json:"size"`
	Kind   string `json:"kind"`
	path   string
	at     time.Time
}

type projectExportReply struct {
	Job   string `json:"job"`
	Error string `json:"error"`
}

type pluginExtras struct {
	mu      sync.Mutex
	offers  map[string]*pluginFileOffer
	exports map[string]chan projectExportReply
	seq     int
}

func (h *pluginHost) extras() *pluginExtras {
	h.extrasOnce.Do(func() {
		h.extra = &pluginExtras{offers: map[string]*pluginFileOffer{}, exports: map[string]chan projectExportReply{}}
	})
	return h.extra
}

func (h *pluginHost) underData(path string) (string, error) {
	root, err := filepath.EvalSymlinks(h.dataDir)
	if err != nil {
		return "", err
	}
	real, err := filepath.EvalSymlinks(path)
	if err != nil {
		return "", err
	}
	if !strings.HasPrefix(real, root+string(os.PathSeparator)) {
		return "", errors.New("the file is outside the plugin data folder")
	}
	// the host's own state is no plugin output: registry files at the top, plugin settings and install state
	rel, _ := filepath.Rel(root, real)
	if filepath.Base(real) == ".install_state.json" || rel == "bundles.json" || rel == "bundle-colours.json" ||
		rel == filepath.Join("OrcaSlicer", "orca_plugins", "config.json") {
		return "", errors.New("that file belongs to PancakeSlicer, not to a plugin")
	}
	return real, nil
}

func (h *pluginHost) offerFile(plugin, path, name string, silent bool) (map[string]string, error) {
	real, err := h.underData(path)
	if err != nil {
		return nil, err
	}
	st, err := os.Stat(real)
	if err != nil || !st.Mode().IsRegular() {
		return nil, errors.New("not a regular file")
	}
	if name == "" {
		name = filepath.Base(real)
	}
	name = filepath.Base(name)
	ext := strings.ToLower(filepath.Ext(name))
	kind := "other"
	switch {
	case modelExtensions[ext] && !strings.HasSuffix(strings.ToLower(name), ".gcode.3mf"):
		kind = "model"
	case ext == ".gcode" || strings.HasSuffix(strings.ToLower(name), ".gcode.3mf"):
		kind = "gcode"
	}
	x := h.extras()
	x.mu.Lock()
	offer := &pluginFileOffer{ID: newID("offer"), Plugin: plugin, Name: name, Size: st.Size(), Kind: kind, path: real, at: time.Now()}
	x.offers[offer.ID] = offer
	for id, o := range x.offers {
		if time.Since(o.at) > 24*time.Hour {
			delete(x.offers, id)
		}
	}
	x.mu.Unlock()
	if !silent {
		h.broadcast(map[string]any{"kind": "file_offer", "id": offer.ID, "plugin": plugin, "name": name, "size": st.Size(), "file_kind": kind, "type": kind})
	}
	return map[string]string{"id": offer.ID}, nil
}

func (h *pluginHost) exportProject(ctx context.Context) (map[string]any, error) {
	if h.clientCount() == 0 {
		return nil, errors.New("PancakeSlicer is not open in a browser, so the project can't be exported")
	}
	x := h.extras()
	x.mu.Lock()
	x.seq++
	id := fmt.Sprintf("e%d", x.seq)
	asked := h.clientCount()
	ch := make(chan projectExportReply, asked+1)
	x.exports[id] = ch
	x.mu.Unlock()
	defer func() {
		x.mu.Lock()
		delete(x.exports, id)
		x.mu.Unlock()
	}()
	h.broadcast(map[string]any{"kind": "project_export", "id": id})
	// Every open tab may answer; an empty tab answering first must not hide the tab that has the project.
	var reply projectExportReply
	failed, firstErr := 0, ""
	tick := time.NewTicker(time.Second)
	defer tick.Stop()
wait:
	for {
		select {
		case r := <-ch:
			if r.Error == "" {
				reply = r
				break wait
			}
			if failed++; firstErr == "" {
				firstErr = r.Error
			}
			if failed >= asked {
				return nil, errors.New(firstErr)
			}
		case <-tick.C:
			if h.clientCount() == 0 {
				return nil, errors.New("PancakeSlicer was closed in the browser before the project was exported")
			}
		case <-ctx.Done():
			if firstErr != "" {
				return nil, errors.New(firstErr)
			}
			return nil, errors.New("the browser didn't export the project in time")
		}
	}
	j := h.s.jobs.Get(reply.Job)
	if j == nil {
		return nil, errors.New("the export job is gone")
	}
	if j.AwaitFinished(ctx) != StateDone {
		return nil, errors.New("the project export failed")
	}
	dir := filepath.Join(h.dataDir, "run", "exports")
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return nil, err
	}
	dst := filepath.Join(dir, id+".3mf")
	if err := copyFile(j.OutputPath("3mf"), dst); err != nil {
		return nil, err
	}
	entries, _ := os.ReadDir(dir)
	for _, e := range entries {
		if info, err := e.Info(); err == nil && time.Since(info.ModTime()) > time.Hour {
			os.Remove(filepath.Join(dir, e.Name()))
		}
	}
	c := h.context()
	return map[string]any{"path": dst, "plate": c.Plate, "project": c.Project}, nil
}

func (s *Server) pluginProjectExportReply(w http.ResponseWriter, r *http.Request) {
	var body projectExportReply
	if !readPluginBody(w, r, &body) {
		return
	}
	if body.Job == "" && body.Error == "" {
		pluginFail(w, 400, "invalid_body", errors.New("job or error is required"))
		return
	}
	x := s.plugins.extras()
	x.mu.Lock()
	ch := x.exports[r.PathValue("id")]
	x.mu.Unlock()
	if ch == nil {
		pluginFail(w, 404, "unknown_export", errors.New("That export request is no longer waiting."))
		return
	}
	select {
	case ch <- body:
	default:
	}
	writeJSON(w, 200, map[string]bool{"ok": true})
}

func (s *Server) pluginFileDownload(w http.ResponseWriter, r *http.Request) {
	x := s.plugins.extras()
	x.mu.Lock()
	offer := x.offers[r.PathValue("id")]
	x.mu.Unlock()
	if owner := r.URL.Query().Get("plugin"); offer != nil && owner != "" && owner != offer.Plugin {
		offer = nil
	}
	if offer == nil {
		fail(w, 404, "unknown_api_endpoint")
		return
	}
	// the plugin may have swapped the file for a link since offering it
	real, err := s.plugins.underData(offer.path)
	if err != nil || real != offer.path {
		pluginFail(w, 410, "file_gone", errors.New("The plugin's file is gone."))
		return
	}
	if st, err := os.Lstat(real); err != nil || !st.Mode().IsRegular() {
		pluginFail(w, 410, "file_gone", errors.New("The plugin's file is gone."))
		return
	}
	f, err := os.Open(real)
	if err != nil {
		pluginFail(w, 410, "file_gone", errors.New("The plugin's file is gone."))
		return
	}
	defer f.Close()
	st, err := f.Stat()
	if err != nil {
		fail(w, 500, "http_internal", err.Error())
		return
	}
	w.Header().Set("Content-Disposition", mime.FormatMediaType("attachment", map[string]string{"filename": offer.Name}))
	w.Header().Set("Content-Type", "application/octet-stream")
	w.Header().Set("X-Content-Type-Options", "nosniff")
	w.Header().Set("Cache-Control", "no-store")
	http.ServeContent(w, r, offer.Name, st.ModTime(), f)
}

func (s *Server) pluginBrowserEvent(w http.ResponseWriter, r *http.Request) {
	var body struct {
		Event string         `json:"event"`
		Ctx   map[string]any `json:"ctx"`
	}
	if !readPluginBody(w, r, &body) {
		return
	}
	if !browserLifecycleEvents[body.Event] {
		pluginFail(w, 400, "unknown_event", errors.New("That lifecycle event can't be sent from the browser."))
		return
	}
	ctx := map[string]any{}
	for _, k := range []string{"name", "msg", "id", "previous_name", "source"} {
		if v, ok := body.Ctx[k].(string); ok && len(v) <= 1024 {
			ctx[k] = v
		}
	}
	if v, ok := body.Ctx["index"].(float64); ok {
		ctx["index"] = int(v)
	}
	if v, ok := body.Ctx["dirty"].(bool); ok {
		ctx["dirty"] = v
	}
	s.plugins.fire(body.Event, ctx)
	writeJSON(w, 200, map[string]bool{"ok": true})
}

func (s *Server) wirePluginSends() {
	h := s.plugins
	pluginSendStarted = func(j *Job, t Transfer) {
		ctx := map[string]any{"job_id": j.ID, "device_id": t.Printer, "name": t.Filename}
		h.fire("UploadStarted", ctx)
		h.fire("SendJobStarted", ctx)
		if t.Start {
			h.fire("PrintJobStarted", ctx)
		}
	}
	pluginSendFinished = func(j *Job, t Transfer) {
		code := "Ok"
		if t.State != TransferDone {
			code = "Error"
		}
		ctx := map[string]any{"job_id": j.ID, "device_id": t.Printer, "name": t.Filename, "code": code, "msg": t.Error}
		h.fire("UploadFinished", ctx)
		h.fire("SendJobFinished", ctx)
		if t.Start {
			h.fire("PrintJobFinished", ctx)
		}
	}
}

func (h *pluginHost) handleExtraRequest(method string, params json.RawMessage) (any, bool, error) {
	switch method {
	case "project.export":
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Minute)
		defer cancel()
		out, err := h.exportProject(ctx)
		return out, true, err
	case "files.offer":
		var p struct {
			Path   string `json:"path"`
			Name   string `json:"name"`
			Plugin string `json:"plugin"`
			Silent bool   `json:"silent"`
		}
		if err := json.Unmarshal(params, &p); err != nil {
			return nil, true, err
		}
		out, err := h.offerFile(p.Plugin, p.Path, p.Name, p.Silent)
		return out, true, err
	}
	return nil, false, nil
}
