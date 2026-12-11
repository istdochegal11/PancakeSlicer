package main

import (
	"context"
	_ "embed"
	"encoding/json"
	"errors"
	"fmt"
	"html"
	"io"
	"mime"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"sync"
	"time"
)

//go:embed plugin_bridge.js
var pluginBridgeJS string

const pluginFrameCSP = "default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval' blob: data:; style-src 'unsafe-inline' data: https:; img-src data: blob: https: http:; font-src data: https:; media-src data: blob: https: http:; connect-src https: http: ws: wss:; frame-src https: http:; form-action 'none'; base-uri 'none'"

const pluginTheme = ":root{--orca-bg:#ffffff;--orca-fg:#1f2328;--orca-muted:#656d76;--orca-accent:#009688;--orca-accent-fg:#ffffff;--orca-border:#d0d7de;--orca-font:system-ui,-apple-system,'Segoe UI',Roboto,sans-serif}@media (prefers-color-scheme:dark){:root{--orca-bg:#1e1f22;--orca-fg:#e6e6e6;--orca-muted:#9aa0a6;--orca-accent:#26a69a;--orca-accent-fg:#ffffff;--orca-border:#3c3f44}}"

var (
	pluginInstallMu sync.Mutex
	headTag         = regexp.MustCompile(`(?is)<head(\s[^>]*)?>`)
	htmlTag         = regexp.MustCompile(`(?is)<html(\s[^>]*)?>`)
	pluginKeyName   = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$`)
)

func firstTag(body string, re *regexp.Regexp) []int {
	offset := 0
	for {
		loc := re.FindStringIndex(body[offset:])
		if loc == nil {
			return nil
		}
		start := offset + loc[0]
		open := strings.LastIndex(body[:start], "<!--")
		if open >= 0 && !strings.Contains(body[open:start], "-->") {
			end := strings.Index(body[start:], "-->")
			if end < 0 {
				return nil
			}
			offset = start + end + 3
			continue
		}
		return []int{start, offset + loc[1]}
	}
}

func wrapPluginHTML(body, surface string) string {
	return wrapPluginHTMLWith(body, surface, "")
}

func wrapPluginHTMLWith(body, surface, prelude string) string {
	head := prelude + `<meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="` + html.EscapeString(pluginFrameCSP) + `"><style id="orca-theme">` + pluginTheme + `</style><script data-surface="` + html.EscapeString(surface) + `">` + strings.ReplaceAll(pluginBridgeJS, "</script", "<\\/script") + `</script>`
	if loc := firstTag(body, headTag); loc != nil {
		return body[:loc[1]] + head + body[loc[1]:]
	}
	if loc := firstTag(body, htmlTag); loc != nil {
		return body[:loc[1]] + "<head>" + head + "</head>" + body[loc[1]:]
	}
	return "<!doctype html><html><head>" + head + "</head><body>" + body + "</body></html>"
}

func (s *Server) pluginRoutes(mux *http.ServeMux) {
	mux.HandleFunc("GET /api/plugins", s.pluginsState)
	if s.plugins == nil {
		return
	}
	mux.HandleFunc("GET /api/plugins/events", s.pluginEvents)
	mux.HandleFunc("GET /api/plugins/pages/{page}/html", s.pluginPageHTML)
	mux.HandleFunc("GET /api/plugins/pages/{page}/icon", s.pluginPageIcon)
	mux.HandleFunc("GET /api/plugins/surfaces/{surface}/html", s.pluginSurfaceHTML)
	mux.HandleFunc("POST /api/plugins/pages/{page}/message", s.pluginForward("page.message", "page", "data"))
	mux.HandleFunc("POST /api/plugins/surfaces/{surface}/event", s.pluginSurfaceEvent)
	mux.HandleFunc("POST /api/plugins/dialogs/{id}", s.pluginDialog)
	mux.HandleFunc("POST /api/plugins/notifications/{id}/click", s.pluginNotificationClick)
	mux.HandleFunc("POST /api/plugins/progress/{id}/cancel", s.pluginProgressCancel)
	mux.HandleFunc("POST /api/plugins/context", s.pluginContext)
	mux.HandleFunc("POST /api/plugins/event", s.pluginBrowserEvent)
	mux.HandleFunc("POST /api/plugins/project-export/{id}", s.pluginProjectExportReply)
	mux.HandleFunc("GET /api/plugins/files/{id}", s.pluginFileDownload)
	mux.HandleFunc("POST /api/plugins/scripts/run", s.pluginScriptRun)
	mux.HandleFunc("POST /api/plugins/scripts/cancel", s.pluginScriptCancel)
	mux.HandleFunc("POST /api/plugins/install", s.pluginInstall)
	mux.HandleFunc("POST /api/plugins/rescan", s.pluginRescan)
	mux.HandleFunc("DELETE /api/plugins/installed/{plugin}", s.pluginDelete)
	mux.HandleFunc("POST /api/plugins/installed/{plugin}/capabilities/{capability}", s.pluginCapability)
	mux.HandleFunc("GET /api/plugins/installed/{plugin}/capabilities/{capability}/config", s.pluginConfigGet)
	mux.HandleFunc("PUT /api/plugins/installed/{plugin}/capabilities/{capability}/config", s.pluginConfigPut)
}

func pluginUIScope(path, method string) string {
	if path != "/api/plugins" && !strings.HasPrefix(path, "/api/plugins/") {
		return ""
	}
	parts := strings.Split(strings.TrimPrefix(path, "/api/plugins"), "/")
	if len(parts) > 0 && parts[0] == "" {
		parts = parts[1:]
	}
	if method == "GET" || method == "HEAD" {
		if len(parts) == 5 && parts[0] == "installed" && parts[2] == "capabilities" && parts[4] == "config" {
			return "admin"
		}
		return "read"
	}
	if method != "POST" {
		return "admin"
	}
	switch {
	case len(parts) == 3 && parts[0] == "pages" && parts[2] == "message",
		len(parts) == 3 && parts[0] == "surfaces" && parts[2] == "event",
		len(parts) == 2 && parts[0] == "dialogs",
		len(parts) == 3 && parts[0] == "notifications" && parts[2] == "click",
		len(parts) == 3 && parts[0] == "progress" && parts[2] == "cancel",
		len(parts) == 1 && parts[0] == "context",
		len(parts) == 1 && parts[0] == "event",
		len(parts) == 2 && parts[0] == "project-export",
		len(parts) == 2 && parts[0] == "scripts" && (parts[1] == "run" || parts[1] == "cancel"):
		return "slice"
	}
	return "admin"
}

func pluginFail(w http.ResponseWriter, status int, code string, err error) {
	writeJSON(w, status, map[string]string{"error": err.Error(), "code": code})
}

func (s *Server) pluginCall(w http.ResponseWriter, r *http.Request, timeout time.Duration, method string, params any, out any) bool {
	ctx, cancel := context.WithTimeout(r.Context(), timeout)
	defer cancel()
	if err := s.plugins.call(ctx, method, params, out); err != nil {
		status := 502
		if errors.Is(err, errPluginsUnavailable) {
			status = 503
		}
		pluginFail(w, status, "plugin_call_failed", err)
		return false
	}
	return true
}

func (s *Server) pluginsState(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	if s.plugins == nil {
		writeJSON(w, 200, map[string]any{"enabled": false, "running": false, "plugins": []any{}, "pages": []any{}})
		return
	}
	running, ready, lastErr := s.plugins.status()
	out := map[string]any{"enabled": true, "running": running, "ready": ready, "error": lastErr, "plugins": []any{}, "pages": []any{}}
	if running {
		var state map[string]json.RawMessage
		ctx, cancel := context.WithTimeout(r.Context(), 20*time.Second)
		defer cancel()
		if err := s.plugins.call(ctx, "host.state", map[string]any{}, &state); err == nil {
			out["plugins"], out["pages"] = state["plugins"], state["pages"]
		} else {
			out["error"] = err.Error()
		}
	}
	writeJSON(w, 200, out)
}

func (s *Server) pluginEvents(w http.ResponseWriter, r *http.Request) {
	controller := http.NewResponseController(w)
	w.Header().Set("Content-Type", "text/event-stream")
	w.Header().Set("Cache-Control", "no-cache")
	w.Header().Set("X-Accel-Buffering", "no")
	defer controller.SetWriteDeadline(time.Time{})
	ch, done := s.plugins.subscribe()
	defer done()
	write := func(data []byte) bool {
		if controller.SetWriteDeadline(time.Now().Add(15*time.Second)) != nil {
			return false
		}
		if _, err := fmt.Fprintf(w, "event: plugin\ndata: %s\n\n", data); err != nil {
			return false
		}
		return controller.Flush() == nil
	}
	if _, err := io.WriteString(w, "retry: 3000\n\n"); err != nil || !write(s.plugins.hello()) {
		return
	}
	heartbeat := time.NewTicker(15 * time.Second)
	defer heartbeat.Stop()
	for {
		select {
		case <-r.Context().Done():
			return
		case <-streamsClosing:
			return
		case data := <-ch:
			if !write(data) {
				return
			}
		case <-heartbeat.C:
			if controller.SetWriteDeadline(time.Now().Add(15*time.Second)) != nil {
				return
			}
			if _, err := io.WriteString(w, ": ping\n\n"); err != nil || controller.Flush() != nil {
				return
			}
		}
	}
}

func servePluginHTML(w http.ResponseWriter, body, surface string) {
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("X-Content-Type-Options", "nosniff")
	w.Header().Set("Content-Security-Policy", "sandbox allow-scripts allow-forms allow-popups; "+pluginFrameCSP+"; frame-ancestors 'self'")
	io.WriteString(w, wrapPluginHTML(body, surface))
}

func (s *Server) pluginPageHTML(w http.ResponseWriter, r *http.Request) {
	var out struct {
		HTML string `json:"html"`
	}
	if s.pluginCall(w, r, 60*time.Second, "page.html", map[string]string{"page": r.PathValue("page")}, &out) {
		servePluginHTML(w, out.HTML, "page")
	}
}

func (s *Server) pluginSurfaceHTML(w http.ResponseWriter, r *http.Request) {
	var out struct {
		HTML string `json:"html"`
		Kind string `json:"kind"`
	}
	if s.pluginCall(w, r, 30*time.Second, "surface.html", map[string]string{"surface": r.PathValue("surface")}, &out) {
		kind := "window"
		if out.Kind == "dock" {
			kind = "dock"
		}
		servePluginHTML(w, out.HTML, kind)
	}
}

var pluginIconTypes = map[string]string{".png": "image/png", ".svg": "image/svg+xml", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif", ".ico": "image/x-icon"}

func (s *Server) pluginPageIcon(w http.ResponseWriter, r *http.Request) {
	var out struct {
		Path string `json:"path"`
	}
	if !s.pluginCall(w, r, 30*time.Second, "page.icon", map[string]string{"page": r.PathValue("page")}, &out) {
		return
	}
	root, _ := filepath.EvalSymlinks(s.plugins.dataDir)
	real, err := filepath.EvalSymlinks(out.Path)
	kind := pluginIconTypes[strings.ToLower(filepath.Ext(real))]
	if out.Path == "" || err != nil || root == "" || !strings.HasPrefix(real, root+string(os.PathSeparator)) || kind == "" {
		fail(w, 404, "unknown_api_endpoint")
		return
	}
	st, err := os.Stat(real)
	if err != nil || st.Size() > 2<<20 {
		fail(w, 404, "unknown_api_endpoint")
		return
	}
	b, err := os.ReadFile(real)
	if err != nil {
		fail(w, 404, "unknown_api_endpoint")
		return
	}
	w.Header().Set("Content-Type", kind)
	w.Header().Set("X-Content-Type-Options", "nosniff")
	w.Header().Set("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; sandbox")
	w.Header().Set("Cache-Control", "private, max-age=60")
	w.Write(b)
}

// pluginMessageLimit bounds page and window messages. Orca's WebView bridge has no limit and plugins such as
// Munch-3MF send dropped files as base64 chunks of 16 MB, so these get more room than other plugin requests.
const pluginMessageLimit = 32 << 20

func readPluginBody(w http.ResponseWriter, r *http.Request, v any) bool {
	return readPluginBodyLimit(w, r, v, 4<<20)
}

func readPluginBodyLimit(w http.ResponseWriter, r *http.Request, v any, limit int64) bool {
	raw, err := io.ReadAll(http.MaxBytesReader(w, r.Body, limit))
	if err == nil && len(raw) > 0 {
		err = json.Unmarshal(raw, v)
	}
	if err != nil {
		pluginFail(w, 400, "invalid_body", errors.New("The request body must be JSON."))
		return false
	}
	return true
}

func (s *Server) pluginForward(method, pathKey, bodyKey string) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		var body map[string]json.RawMessage
		if !readPluginBodyLimit(w, r, &body, pluginMessageLimit) {
			return
		}
		params := map[string]any{pathKey: r.PathValue(pathKey), bodyKey: body[bodyKey]}
		if s.pluginCall(w, r, 30*time.Second, method, params, nil) {
			writeJSON(w, 200, map[string]bool{"ok": true})
		}
	}
}

func (s *Server) pluginSurfaceEvent(w http.ResponseWriter, r *http.Request) {
	var body struct {
		Kind string          `json:"kind"`
		Data json.RawMessage `json:"data"`
	}
	if !readPluginBodyLimit(w, r, &body, pluginMessageLimit) {
		return
	}
	if body.Kind != "message" && body.Kind != "submit" && body.Kind != "close" {
		pluginFail(w, 400, "invalid_kind", errors.New("kind must be message, submit or close"))
		return
	}
	if s.pluginCall(w, r, 30*time.Second, "surface.event", map[string]any{"surface": r.PathValue("surface"), "kind": body.Kind, "data": body.Data}, nil) {
		writeJSON(w, 200, map[string]bool{"ok": true})
	}
}

func (s *Server) pluginDialog(w http.ResponseWriter, r *http.Request) {
	var body struct {
		Answer string `json:"answer"`
	}
	if !readPluginBody(w, r, &body) {
		return
	}
	if s.pluginCall(w, r, 30*time.Second, "dialog.answer", map[string]any{"id": r.PathValue("id"), "answer": body.Answer}, nil) {
		writeJSON(w, 200, map[string]bool{"ok": true})
	}
}

func (s *Server) pluginNotificationClick(w http.ResponseWriter, r *http.Request) {
	var out map[string]any
	if s.pluginCall(w, r, 35*time.Second, "notification.click", map[string]any{"id": r.PathValue("id")}, &out) {
		writeJSON(w, 200, out)
	}
}

func (s *Server) pluginProgressCancel(w http.ResponseWriter, r *http.Request) {
	if s.pluginCall(w, r, 10*time.Second, "progress.cancel", map[string]any{"id": r.PathValue("id")}, nil) {
		writeJSON(w, 200, map[string]bool{"ok": true})
	}
}

func (s *Server) pluginContext(w http.ResponseWriter, r *http.Request) {
	var body pluginContext
	if !readPluginBody(w, r, &body) {
		return
	}
	s.plugins.setContext(body)
	writeJSON(w, 200, map[string]bool{"ok": true})
}

func (s *Server) pluginScriptRun(w http.ResponseWriter, r *http.Request) {
	var body struct {
		Plugin     string `json:"plugin"`
		Capability string `json:"capability"`
	}
	if !readPluginBody(w, r, &body) {
		return
	}
	var out map[string]any
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Minute)
	defer cancel()
	if err := s.plugins.call(ctx, "script.run", body, &out); err != nil {
		status := 502
		if errors.Is(err, errPluginsUnavailable) {
			status = 503
		}
		pluginFail(w, status, "plugin_call_failed", err)
		return
	}
	writeJSON(w, 200, out)
}

func (s *Server) pluginScriptCancel(w http.ResponseWriter, r *http.Request) {
	var body struct {
		Plugin     string `json:"plugin"`
		Capability string `json:"capability"`
	}
	if !readPluginBody(w, r, &body) {
		return
	}
	var out map[string]any
	if s.pluginCall(w, r, 10*time.Second, "script.cancel", body, &out) {
		writeJSON(w, 200, out)
	}
}

func (s *Server) pluginRescan(w http.ResponseWriter, r *http.Request) {
	if s.pluginCall(w, r, 5*time.Minute, "plugins.rescan", map[string]any{}, nil) {
		writeJSON(w, 200, map[string]bool{"ok": true})
	}
}

func (s *Server) pluginInstall(w http.ResponseWriter, r *http.Request) {
	r.Body = http.MaxBytesReader(w, r.Body, 64<<20)
	if err := r.ParseMultipartForm(8 << 20); err != nil {
		pluginFail(w, 400, "invalid_upload", errors.New("Upload a .py or .whl plugin file (64 MiB at most)."))
		return
	}
	file, header, err := r.FormFile("file")
	if err != nil {
		pluginFail(w, 400, "invalid_upload", errors.New("Upload a .py or .whl plugin file."))
		return
	}
	defer file.Close()
	base := filepath.Base(header.Filename)
	ext := strings.ToLower(filepath.Ext(base))
	if ext != ".py" && ext != ".whl" || !pluginKeyName.MatchString(base) {
		pluginFail(w, 400, "invalid_upload", errors.New("The plugin must be a .py or .whl file with a plain file name."))
		return
	}
	folder := strings.TrimSuffix(base, filepath.Ext(base))
	if name := r.FormValue("name"); name != "" {
		folder = name
	}
	if !pluginKeyName.MatchString(folder) || folder == "plugin_data" || folder == "_subscribed" {
		pluginFail(w, 400, "invalid_upload", errors.New("Choose a plain folder name for the plugin."))
		return
	}
	pluginInstallMu.Lock()
	defer pluginInstallMu.Unlock()
	dir := filepath.Join(s.plugins.pluginsDir(), folder)
	tmp := filepath.Join(s.plugins.pluginsDir(), ".upload-"+folder)
	os.RemoveAll(tmp)
	if err := os.MkdirAll(tmp, 0o755); err != nil {
		pluginFail(w, 500, "install_failed", err)
		return
	}
	out, err := os.Create(filepath.Join(tmp, base))
	if err == nil {
		_, err = io.Copy(out, file)
		if cerr := out.Close(); err == nil {
			err = cerr
		}
	}
	if err != nil {
		os.RemoveAll(tmp)
		pluginFail(w, 500, "install_failed", err)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), time.Minute)
	defer cancel()
	if entries, err := os.ReadDir(dir); err == nil {
		for _, e := range entries {
			if ext := strings.ToLower(filepath.Ext(e.Name())); !e.IsDir() && (ext == ".py" || ext == ".whl") {
				s.plugins.call(ctx, "plugins.unload", map[string]string{"plugin": strings.TrimSuffix(e.Name(), filepath.Ext(e.Name()))}, nil)
			}
		}
	}
	if old, err := os.ReadFile(filepath.Join(dir, ".install_state.json")); err == nil {
		var state map[string]any
		if json.Unmarshal(old, &state) == nil {
			delete(state, "permissions")
			if b, err := json.Marshal(state); err == nil {
				os.WriteFile(filepath.Join(tmp, ".install_state.json"), b, 0o644)
			}
		}
	}
	os.RemoveAll(dir)
	if err := os.Rename(tmp, dir); err != nil {
		os.RemoveAll(tmp)
		pluginFail(w, 500, "install_failed", err)
		return
	}
	if !s.pluginCall(w, r, 5*time.Minute, "plugins.rescan", map[string]any{}, nil) {
		return
	}
	writeJSON(w, 200, map[string]any{"ok": true, "folder": folder})
}

func (s *Server) pluginFolder(key string) string {
	if !pluginKeyName.MatchString(key) {
		return ""
	}
	entries, _ := os.ReadDir(s.plugins.pluginsDir())
	for _, e := range entries {
		if !e.IsDir() || strings.HasPrefix(e.Name(), ".") || strings.HasPrefix(e.Name(), "__") || e.Name() == "plugin_data" || e.Name() == "_subscribed" {
			continue
		}
		files, _ := os.ReadDir(filepath.Join(s.plugins.pluginsDir(), e.Name()))
		for _, f := range files {
			ext := strings.ToLower(filepath.Ext(f.Name()))
			if !f.IsDir() && (ext == ".py" || ext == ".whl") && strings.TrimSuffix(f.Name(), filepath.Ext(f.Name())) == key {
				return filepath.Join(s.plugins.pluginsDir(), e.Name())
			}
		}
		if e.Name() == key {
			return filepath.Join(s.plugins.pluginsDir(), e.Name())
		}
	}
	return ""
}

func (s *Server) pluginDelete(w http.ResponseWriter, r *http.Request) {
	key := r.PathValue("plugin")
	dir := s.pluginFolder(key)
	if dir == "" {
		pluginFail(w, 404, "unknown_plugin", errors.New("That plugin isn't installed."))
		return
	}
	pluginInstallMu.Lock()
	defer pluginInstallMu.Unlock()
	ctx, cancel := context.WithTimeout(r.Context(), time.Minute)
	defer cancel()
	if err := s.plugins.call(ctx, "plugins.unload", map[string]string{"plugin": key}, nil); err != nil && !errors.Is(err, errPluginsUnavailable) {
		pluginFail(w, 502, "plugin_call_failed", err)
		return
	}
	if err := os.RemoveAll(dir); err != nil {
		pluginFail(w, 500, "remove_failed", err)
		return
	}
	rescan, stop := context.WithTimeout(r.Context(), 5*time.Minute)
	defer stop()
	s.plugins.call(rescan, "plugins.rescan", map[string]any{}, nil)
	writeJSON(w, 200, map[string]bool{"ok": true})
}

func (s *Server) pluginCapability(w http.ResponseWriter, r *http.Request) {
	var body struct {
		Enabled        *bool `json:"enabled"`
		PipelineActive *bool `json:"pipeline_active"`
	}
	if !readPluginBody(w, r, &body) {
		return
	}
	params := map[string]any{"plugin": r.PathValue("plugin"), "capability": r.PathValue("capability")}
	if body.Enabled != nil {
		params["enabled"] = *body.Enabled
		if !s.pluginCall(w, r, time.Minute, "plugin.set_enabled", params, nil) {
			return
		}
	}
	if body.PipelineActive != nil {
		delete(params, "enabled")
		params["active"] = *body.PipelineActive
		if !s.pluginCall(w, r, time.Minute, "plugin.set_pipeline", params, nil) {
			return
		}
	}
	writeJSON(w, 200, map[string]bool{"ok": true})
}

func (s *Server) pluginConfigGet(w http.ResponseWriter, r *http.Request) {
	var out map[string]json.RawMessage
	if s.pluginCall(w, r, time.Minute, "config.get", map[string]any{"plugin": r.PathValue("plugin"), "capability": r.PathValue("capability")}, &out) {
		if raw, ok := out["html"]; ok {
			var body string
			if json.Unmarshal(raw, &body) == nil && body != "" {
				config := out["config"]
				if len(config) == 0 {
					config = json.RawMessage("{}")
				}
				context := must(json.Marshal(map[string]any{"plugin": r.PathValue("plugin"), "capability": r.PathValue("capability"), "readOnly": false, "hasPresetOverride": false, "version": out["version"]}))
				safe := strings.NewReplacer("<", "\\u003c", ">", "\\u003e", "&", "\\u0026")
				prelude := `<script>window.__orcaConfig=` + safe.Replace(string(config)) + `;window.__orcaContext=` + safe.Replace(string(context)) + `;</script>`
				out["html"] = must(json.Marshal(wrapPluginHTMLWith(body, "config", prelude)))
			}
		}
		writeJSON(w, 200, out)
	}
}

func (s *Server) pluginConfigPut(w http.ResponseWriter, r *http.Request) {
	var body struct {
		Config json.RawMessage `json:"config"`
	}
	if !readPluginBody(w, r, &body) {
		return
	}
	var out map[string]any
	if s.pluginCall(w, r, time.Minute, "config.save", map[string]any{"plugin": r.PathValue("plugin"), "capability": r.PathValue("capability"), "config": body.Config}, &out) {
		writeJSON(w, 200, out)
	}
}

func init() {
	mime.AddExtensionType(".whl", "application/zip")
}
