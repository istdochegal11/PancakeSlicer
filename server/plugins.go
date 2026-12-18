package main

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

type pluginReply struct {
	Result json.RawMessage `json:"result"`
	Error  *struct {
		Message string `json:"message"`
	} `json:"error"`
}

type pluginMessage struct {
	ID     *int64          `json:"id,omitempty"`
	Method string          `json:"method,omitempty"`
	Params json.RawMessage `json:"params,omitempty"`
	Result json.RawMessage `json:"result,omitempty"`
	Error  *struct {
		Message string `json:"message"`
	} `json:"error,omitempty"`
}

type pluginHost struct {
	s       *Server
	python  string
	dataDir string
	catalog string

	mu       sync.Mutex
	stdin    io.WriteCloser
	cmd      *exec.Cmd
	running  bool
	ready    bool
	lastErr  string
	pending  map[int64]chan pluginReply
	nextID   atomic.Int64
	writeMu  sync.Mutex
	stopping atomic.Bool

	subsMu   sync.Mutex
	subs     map[chan []byte]struct{}
	surfaces map[string]json.RawMessage
	dialogs  map[string]json.RawMessage
	progress map[string]json.RawMessage

	ctxMu   sync.Mutex
	current pluginContext
	poke    chan struct{}

	fireOnce  sync.Once
	fireQueue chan firedEvent

	extrasOnce sync.Once
	extra      *pluginExtras
}

type pluginProject struct {
	ID    string `json:"id"`
	Name  string `json:"name"`
	Dirty bool   `json:"dirty"`
}

type pluginContext struct {
	Printer string        `json:"printer"`
	Process string        `json:"process"`
	Plate   int           `json:"plate"`
	Project pluginProject `json:"project"`
	Rev     int64         `json:"rev"`
	// Seq is the server's own count of context changes. The browser's rev restarts with every tab and
	// world.update snapshots can arrive after a newer context.rev, so the host trusts only the highest seq.
	Seq int64 `json:"seq"`
}

var (
	errPluginsUnavailable = errors.New("The plugin host isn't running.")
	shutdownPlugins       func()
)

func newPluginHost(s *Server) *pluginHost {
	h := &pluginHost{s: s, python: s.cfg.Python, dataDir: filepath.Join(s.cfg.DataDir, "plugins"), catalog: filepath.Join(s.cfg.Resources, "catalog"),
		pending: map[int64]chan pluginReply{}, subs: map[chan []byte]struct{}{}, surfaces: map[string]json.RawMessage{}, dialogs: map[string]json.RawMessage{},
		progress: map[string]json.RawMessage{}, poke: make(chan struct{}, 1)}
	if err := os.MkdirAll(h.dataDir, 0o700); err != nil {
		h.lastErr = err.Error()
		return h
	}
	shutdownPlugins = h.stop
	go h.supervise()
	go h.worldLoop()
	return h
}

func (h *pluginHost) pluginsDir() string {
	return filepath.Join(h.dataDir, "OrcaSlicer", "orca_plugins")
}

func (h *pluginHost) status() (bool, bool, string) {
	h.mu.Lock()
	defer h.mu.Unlock()
	return h.running, h.ready, h.lastErr
}

func (h *pluginHost) supervise() {
	backoff := time.Second
	for !h.stopping.Load() {
		started := time.Now()
		err := h.runOnce()
		if h.stopping.Load() {
			return
		}
		h.mu.Lock()
		if err != nil {
			h.lastErr = err.Error()
		}
		h.mu.Unlock()
		log.Printf("plugins: host stopped: %v", err)
		h.broadcast(map[string]any{"kind": "plugins"})
		if time.Since(started) > time.Minute {
			backoff = time.Second
		}
		time.Sleep(backoff)
		backoff = min(backoff*2, 30*time.Second)
	}
}

func (h *pluginHost) runOnce() error {
	cmd := exec.CommandContext(context.Background(), h.python, "-I", "-m", "pancake_pluginhost")
	cmd.Dir = h.dataDir
	cmd.Env = append(pluginEnv(os.Environ()), "ORCA_PLUGINHOST_DATA="+h.dataDir, "ORCA_PLUGINHOST_CATALOG="+h.catalog, "ORCA_PLUGINHOST_PROFILES="+filepath.Join(h.s.cfg.Resources, "profiles"), "PYTHONUNBUFFERED=1", "PYTHONDONTWRITEBYTECODE=1")
	if exe, err := os.Executable(); err == nil {
		cmd.Env = append(cmd.Env, "ORCA_PLUGINHOST_SERVER_BIN="+exe)
	}
	if u := internalURL(h.s.cfg.Listen); u != "" {
		cmd.Env = append(cmd.Env, "ORCA_PLUGINHOST_SERVER_URL="+u)
	}
	stdin, err := cmd.StdinPipe()
	if err != nil {
		return err
	}
	stdout, err := cmd.StdoutPipe()
	if err != nil {
		return err
	}
	stderr, err := cmd.StderrPipe()
	if err != nil {
		return err
	}
	configureJobProcess(cmd)
	if err := cmd.Start(); err != nil {
		return fmt.Errorf("cannot start %s: %w", h.python, err)
	}
	h.mu.Lock()
	h.cmd, h.stdin, h.running, h.ready, h.lastErr = cmd, stdin, true, false, ""
	h.mu.Unlock()
	h.subsMu.Lock()
	h.surfaces, h.dialogs, h.progress = map[string]json.RawMessage{}, map[string]json.RawMessage{}, map[string]json.RawMessage{}
	h.subsMu.Unlock()
	log.Printf("plugins: host started (pid %d)", cmd.Process.Pid)
	go func() {
		scanner := bufio.NewScanner(stderr)
		scanner.Buffer(make([]byte, 64<<10), 1<<20)
		for scanner.Scan() {
			log.Printf("plugins: %s", scanner.Text())
		}
	}()
	h.notify("clients", map[string]int{"count": h.clientCount()})
	h.pushWorld()
	reader := bufio.NewReaderSize(stdout, 1<<20)
	for {
		line, err := reader.ReadBytes('\n')
		if len(line) > 0 {
			h.handle(line)
		}
		if err != nil {
			break
		}
	}
	waitErr := cmd.Wait()
	h.mu.Lock()
	h.running, h.ready, h.stdin = false, false, nil
	pending := h.pending
	h.pending = map[int64]chan pluginReply{}
	h.mu.Unlock()
	for _, ch := range pending {
		select {
		case ch <- pluginReply{Error: &struct {
			Message string `json:"message"`
		}{errPluginsUnavailable.Error()}}:
		default:
		}
	}
	h.subsMu.Lock()
	h.surfaces, h.dialogs, h.progress = map[string]json.RawMessage{}, map[string]json.RawMessage{}, map[string]json.RawMessage{}
	h.subsMu.Unlock()
	if waitErr == nil {
		waitErr = errors.New("exited")
	}
	return waitErr
}

func internalURL(listen string) string {
	host, port, err := net.SplitHostPort(listen)
	if err != nil || port == "" {
		return ""
	}
	if ip := net.ParseIP(host); host == "" || ip != nil && ip.IsUnspecified() {
		host = "127.0.0.1"
		if ip != nil && ip.To4() == nil {
			host = "::1"
		}
	}
	return "http://" + net.JoinHostPort(host, port)
}

func pluginEnv(env []string) []string {
	var out []string
	for _, kv := range env {
		name, _, _ := strings.Cut(kv, "=")
		switch {
		case name == "PATH", name == "HOME", name == "TZ", name == "LANG", name == "TMPDIR", name == "SSL_CERT_FILE", name == "SSL_CERT_DIR",
			strings.HasPrefix(name, "LC_"), strings.HasPrefix(name, "ORCA_PLUGINHOST_"):
			out = append(out, kv)
		}
	}
	return out
}

func (h *pluginHost) stop() {
	h.stopping.Store(true)
	h.mu.Lock()
	stdin, cmd := h.stdin, h.cmd
	h.mu.Unlock()
	if stdin != nil {
		stdin.Close()
	}
	deadline := time.Now().Add(5 * time.Second)
	for time.Now().Before(deadline) {
		if running, _, _ := h.status(); !running {
			return
		}
		time.Sleep(50 * time.Millisecond)
	}
	if cmd != nil && cmd.Process != nil {
		if cmd.Cancel != nil {
			cmd.Cancel()
		} else {
			cmd.Process.Kill()
		}
	}
}

func (h *pluginHost) send(msg pluginMessage) error {
	b, err := json.Marshal(msg)
	if err != nil {
		return err
	}
	h.mu.Lock()
	stdin := h.stdin
	h.mu.Unlock()
	if stdin == nil {
		return errPluginsUnavailable
	}
	h.writeMu.Lock()
	defer h.writeMu.Unlock()
	_, err = stdin.Write(append(b, '\n'))
	return err
}

func (h *pluginHost) notify(method string, params any) {
	raw, _ := json.Marshal(params)
	h.send(pluginMessage{Method: method, Params: raw})
}

func (h *pluginHost) call(ctx context.Context, method string, params any, out any) error {
	raw, err := json.Marshal(params)
	if err != nil {
		return err
	}
	id := h.nextID.Add(1)
	ch := make(chan pluginReply, 1)
	h.mu.Lock()
	if !h.running {
		h.mu.Unlock()
		return errPluginsUnavailable
	}
	h.pending[id] = ch
	h.mu.Unlock()
	defer func() {
		h.mu.Lock()
		delete(h.pending, id)
		h.mu.Unlock()
	}()
	if err := h.send(pluginMessage{ID: &id, Method: method, Params: raw}); err != nil {
		return err
	}
	select {
	case reply := <-ch:
		if reply.Error != nil {
			return errors.New(reply.Error.Message)
		}
		if out != nil && len(reply.Result) > 0 {
			return json.Unmarshal(reply.Result, out)
		}
		return nil
	case <-ctx.Done():
		return ctx.Err()
	}
}

func (h *pluginHost) handle(line []byte) {
	var msg pluginMessage
	if err := json.Unmarshal(line, &msg); err != nil {
		log.Printf("plugins: bad message: %.200s", line)
		return
	}
	if msg.Method == "" {
		if msg.ID == nil {
			return
		}
		h.mu.Lock()
		ch := h.pending[*msg.ID]
		delete(h.pending, *msg.ID)
		h.mu.Unlock()
		if ch != nil {
			select {
			case ch <- pluginReply{Result: msg.Result, Error: msg.Error}:
			default:
			}
		}
		return
	}
	if msg.ID == nil {
		h.handleNotification(msg.Method, msg.Params)
		return
	}
	go func(id int64) {
		result, err := h.handleRequest(msg.Method, msg.Params)
		reply := pluginMessage{ID: &id}
		if err != nil {
			reply.Error = &struct {
				Message string `json:"message"`
			}{err.Error()}
		} else {
			reply.Result, _ = json.Marshal(result)
		}
		h.send(reply)
	}(*msg.ID)
}

func (h *pluginHost) handleNotification(method string, params json.RawMessage) {
	switch method {
	case "ui.event":
		var p struct {
			Event json.RawMessage `json:"event"`
		}
		if json.Unmarshal(params, &p) == nil && len(p.Event) > 0 {
			h.track(p.Event)
			h.broadcastRaw(p.Event)
		}
	case "host.ready":
		h.mu.Lock()
		h.ready = true
		h.mu.Unlock()
		h.broadcast(map[string]any{"kind": "plugins"})
	}
}

func (h *pluginHost) track(event json.RawMessage) {
	var head struct {
		Kind    string          `json:"kind"`
		ID      json.RawMessage `json:"id"`
		Surface json.RawMessage `json:"surface"`
		State   string          `json:"state"`
	}
	if json.Unmarshal(event, &head) != nil {
		return
	}
	h.subsMu.Lock()
	defer h.subsMu.Unlock()
	switch head.Kind {
	case "surface_open":
		var s struct {
			ID json.RawMessage `json:"id"`
		}
		if json.Unmarshal(head.Surface, &s) == nil {
			h.surfaces[string(s.ID)] = head.Surface
		}
	case "surface_close":
		delete(h.surfaces, string(head.Surface))
	case "message_box":
		h.dialogs[string(head.ID)] = event
	case "dialog_closed":
		delete(h.dialogs, string(head.ID))
	case "progress":
		switch head.State {
		case "open":
			h.progress[string(head.ID)] = event
		case "close":
			delete(h.progress, string(head.ID))
		}
	case "surface_show":
		var show struct {
			Show bool `json:"show"`
		}
		if json.Unmarshal(event, &show) == nil {
			if s, ok := h.surfaces[string(head.Surface)]; ok {
				var m map[string]any
				if json.Unmarshal(s, &m) == nil {
					m["hidden"] = !show.Show
					h.surfaces[string(head.Surface)], _ = json.Marshal(m)
				}
			}
		}
	}
}

func (h *pluginHost) hello() []byte {
	h.subsMu.Lock()
	defer h.subsMu.Unlock()
	surfaces, dialogs, progress := []json.RawMessage{}, []json.RawMessage{}, []json.RawMessage{}
	for _, v := range h.surfaces {
		surfaces = append(surfaces, v)
	}
	for _, v := range h.dialogs {
		dialogs = append(dialogs, v)
	}
	for _, v := range h.progress {
		progress = append(progress, v)
	}
	b, _ := json.Marshal(map[string]any{"kind": "hello", "surfaces": surfaces, "dialogs": dialogs, "progress": progress})
	return b
}

func (h *pluginHost) subscribe() (chan []byte, func()) {
	ch := make(chan []byte, 256)
	h.subsMu.Lock()
	h.subs[ch] = struct{}{}
	n := len(h.subs)
	h.subsMu.Unlock()
	h.notify("clients", map[string]int{"count": n})
	return ch, func() {
		h.subsMu.Lock()
		if _, ok := h.subs[ch]; ok {
			delete(h.subs, ch)
			close(ch)
		}
		n := len(h.subs)
		h.subsMu.Unlock()
		h.notify("clients", map[string]int{"count": n})
	}
}

func (h *pluginHost) clientCount() int {
	h.subsMu.Lock()
	defer h.subsMu.Unlock()
	return len(h.subs)
}

func (h *pluginHost) broadcast(event any) {
	b, err := json.Marshal(event)
	if err == nil {
		h.broadcastRaw(b)
	}
}

func (h *pluginHost) broadcastRaw(event []byte) {
	h.subsMu.Lock()
	defer h.subsMu.Unlock()
	for ch := range h.subs {
		select {
		case ch <- event:
		default:
			delete(h.subs, ch)
			close(ch)
		}
	}
}

func (h *pluginHost) setContext(c pluginContext) bool {
	return h.updateContext(func(*pluginContext) pluginContext { return c })
}

func (h *pluginHost) updateContext(change func(*pluginContext) pluginContext) bool {
	h.ctxMu.Lock()
	previous := h.current
	c := change(&previous)
	c.Seq = previous.Seq
	changed := previous != c
	if changed {
		c.Seq++
	}
	h.current = c
	if changed {
		same, next := previous, c
		same.Rev, next.Rev, same.Seq, next.Seq = 0, 0, 0, 0
		if same == next {
			// only the document changed: tell the host without rebuilding the whole world snapshot. The host
			// keeps the highest seq, so this may race world.update and other context.rev messages.
			h.ctxMu.Unlock()
			b, _ := json.Marshal(map[string]int64{"rev": c.Rev, "seq": c.Seq})
			_ = h.send(pluginMessage{Method: "context.rev", Params: b})
			return true
		}
	}
	h.ctxMu.Unlock()
	if changed {
		h.wake()
		if c.Printer != "" && previous.Printer != c.Printer {
			h.fire("DeviceSelected", map[string]any{"device_id": c.Printer, "name": h.s.libraryName("printers", c.Printer), "previous_name": h.s.libraryName("printers", previous.Printer)})
		}
		if previous.Printer != "" && c.Printer != "" && previous.Printer != c.Printer {
			h.fire("PresetSelected", map[string]any{"name": h.s.libraryName("printers", c.Printer), "msg": "printer", "previous_name": h.s.libraryName("printers", previous.Printer)})
		}
		if previous.Process != "" && c.Process != "" && previous.Process != c.Process {
			h.fire("PresetSelected", map[string]any{"name": h.s.libraryName("processes", c.Process), "msg": "print", "previous_name": h.s.libraryName("processes", previous.Process)})
		}
	}
	return changed
}

func (h *pluginHost) context() pluginContext {
	h.ctxMu.Lock()
	defer h.ctxMu.Unlock()
	return h.current
}

func (h *pluginHost) wake() {
	select {
	case h.poke <- struct{}{}:
	default:
	}
}

type firedEvent struct {
	event string
	ctx   map[string]any
}

// fire queues a lifecycle event; one goroutine delivers them so plugins see them in the order they happened
// (a goroutine per event let GCodeExportFinished overtake GCodeExportStarted).
func (h *pluginHost) fire(event string, ctx map[string]any) {
	h.fireOnce.Do(func() {
		h.fireQueue = make(chan firedEvent, 256)
		go func() {
			for e := range h.fireQueue {
				c, cancel := context.WithTimeout(context.Background(), 10*time.Second)
				h.call(c, "lifecycle.fire", map[string]any{"event": e.event, "ctx": e.ctx}, nil)
				cancel()
			}
		}()
	})
	select {
	case h.fireQueue <- firedEvent{event, ctx}:
	default:
		log.Printf("plugins: lifecycle queue full, dropping %s", event)
	}
}

func (h *pluginHost) worldLoop() {
	last := ""
	timer := time.NewTimer(30 * time.Second)
	defer timer.Stop()
	for !h.stopping.Load() {
		changed := h.s.library.wait()
		timer.Reset(30 * time.Second)
		select {
		case <-changed:
		case <-h.poke:
		case <-timer.C:
		}
		if world, err := h.s.pluginWorld(h.context()); err == nil {
			b, _ := json.Marshal(world)
			if string(b) != last && h.send(pluginMessage{Method: "world.update", Params: b}) == nil {
				last = string(b)
			}
		}
	}
}

func (h *pluginHost) pushWorld() {
	if world, err := h.s.pluginWorld(h.context()); err == nil {
		b, _ := json.Marshal(world)
		h.send(pluginMessage{Method: "world.update", Params: b})
	}
}

func (h *pluginHost) handleRequest(method string, params json.RawMessage) (any, error) {
	if out, ok, err := h.handleExtraRequest(method, params); ok {
		return out, err
	}
	switch method {
	case "world.get":
		return h.s.pluginWorld(h.context())
	case "library.assign_slot":
		var p struct {
			Printer  string            `json:"printer"`
			Slot     int               `json:"slot"`
			Filament map[string]string `json:"filament"`
			Colour   string            `json:"colour"`
		}
		if err := json.Unmarshal(params, &p); err != nil {
			return nil, err
		}
		return map[string]bool{"ok": true}, h.s.pluginAssignSlot(p.Printer, p.Slot, p.Filament, p.Colour)
	case "library.update_filament":
		var p struct {
			ID       string            `json:"id"`
			Settings map[string]string `json:"settings"`
		}
		if err := json.Unmarshal(params, &p); err != nil {
			return nil, err
		}
		return map[string]bool{"ok": true}, h.s.pluginUpdateFilament(p.ID, p.Settings)
	case "library.sync_bundle":
		var p struct {
			Bundle  string         `json:"bundle"`
			Presets []bundlePreset `json:"presets"`
		}
		if err := json.Unmarshal(params, &p); err != nil {
			return nil, err
		}
		ids, err := h.s.pluginSyncBundle(p.Bundle, p.Presets)
		return map[string]any{"ids": ids}, err
	case "ui.select_printer":
		var p struct {
			Printer string `json:"printer"`
		}
		if err := json.Unmarshal(params, &p); err != nil {
			return nil, err
		}
		if h.s.libraryName("printers", p.Printer) == "" {
			return nil, errors.New("unknown printer")
		}
		h.updateContext(func(c *pluginContext) pluginContext { next := *c; next.Printer = p.Printer; return next })
		h.broadcast(map[string]any{"kind": "select_printer", "printer": p.Printer})
		return map[string]bool{"ok": true}, nil
	}
	return nil, fmt.Errorf("unknown method %s", method)
}
