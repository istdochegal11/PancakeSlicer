package main

import (
	"archive/zip"
	"context"
	"crypto/md5"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"log"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"sync/atomic"
	"time"
)

var (
	pluginJobStarted  func(j *Job)
	pluginJobFinished func(j *Job)
	pluginCopySeq     atomic.Int64
	plateGcodeEntry   = regexp.MustCompile(`^Metadata/plate_\d+\.gcode$`)
)

var orcaHostNames = map[string]string{"moonraker": "OctoPrint", "octoprint": "OctoPrint", "prusalink": "PrusaLink", "duet": "Duet", "repetier": "Repetier", "flashforge": "Flashforge", "elegoolink": "ElegooLink", "bambu-lan": "BambuLab", "bambu-connect": "BambuLab"}

func pluginConfigPath(j *Job) string { return filepath.Join(j.Dir, "out", "plugin-config.ini") }

func (s *Server) wirePluginJobs() {
	h := s.plugins
	pluginJobStarted = func(j *Job) {
		if !previewableRequest(j.Request) {
			return
		}
		h.fire("SliceStarted", map[string]any{"job_id": j.ID})
		go func() {
			ctx, cancel := context.WithTimeout(context.Background(), 2*time.Minute)
			defer cancel()
			h.call(ctx, "pipeline.run", map[string]any{"step": "posSlice", "job": j.ID}, nil)
		}()
	}
	pluginJobFinished = func(j *Job) {
		if !previewableRequest(j.Request) {
			return
		}
		code := "Ok"
		if j.State() != StateDone {
			code = "Error"
		}
		if code == "Ok" {
			path := j.OutputPath("gcode")
			if _, err := os.Stat(path); err != nil {
				path = j.OutputPath(j.Request.Output)
			}
			h.fire("GCodeExportStarted", map[string]any{"job_id": j.ID, "msg": path})
			h.fire("GCodeExportFinished", map[string]any{"job_id": j.ID, "msg": path, "code": code})
		}
		h.fire("SlicingJobComplete", map[string]any{"job_id": j.ID, "code": code})
	}
}

type pluginPipelineError struct{ message string }

func (e *pluginPipelineError) Error() string { return e.message }

func (s *Server) postProcess(ctx context.Context, j *Job, host, outputName string) (string, func(), error) {
	noop := func() {}
	if s.plugins == nil || !previewableRequest(j.Request) {
		return "", noop, nil
	}
	if running, _, _ := s.plugins.status(); !running {
		return "", noop, nil
	}
	src := j.OutputPath(j.Request.Output)
	n := pluginCopySeq.Add(1)
	work := filepath.Join(j.Dir, fmt.Sprintf("post-%d", n))
	if err := os.MkdirAll(work, 0o755); err != nil {
		return "", noop, err
	}
	cleanup := func() { os.RemoveAll(work) }
	gcode := filepath.Join(work, outputBase(j.Request)+".gcode")
	if j.Request.Output == "gcode.3mf" {
		if err := extractPlateGcode(src, gcode); err != nil {
			cleanup()
			return "", noop, err
		}
	} else if err := copyFile(src, gcode); err != nil {
		cleanup()
		return "", noop, err
	}
	run := fmt.Sprintf("%s-%d", j.ID, n)
	params := map[string]any{"step": "psGCodePostProcess", "job": run, "gcode_path": gcode, "output_name": outputName, "host": host}
	if _, err := os.Stat(pluginConfigPath(j)); err == nil {
		params["config_path"] = pluginConfigPath(j)
	}
	var out struct {
		Results []map[string]any `json:"results"`
		Failed  bool             `json:"failed"`
		Message string           `json:"message"`
	}
	callCtx, cancel := context.WithTimeout(ctx, 30*time.Minute)
	defer cancel()
	finished := make(chan struct{})
	defer close(finished)
	go func() {
		select {
		case <-finished:
		case <-callCtx.Done():
			c, stop := context.WithTimeout(context.Background(), 5*time.Second)
			defer stop()
			s.plugins.call(c, "pipeline.cancel", map[string]any{"job": run}, nil)
		}
	}()
	if err := s.plugins.call(callCtx, "pipeline.run", params, &out); err != nil {
		cleanup()
		if errors.Is(err, errPluginsUnavailable) {
			return "", noop, nil
		}
		return "", noop, err
	}
	if out.Failed {
		cleanup()
		return "", noop, &pluginPipelineError{out.Message}
	}
	if len(out.Results) == 0 {
		cleanup()
		return "", noop, nil
	}
	log.Printf("job %s: plugin post-processing for %s: %v", j.ID, host, out.Results)
	if j.Request.Output == "gcode.3mf" {
		packed := filepath.Join(work, outputBase(j.Request)+".gcode.3mf")
		if err := replacePlateGcode(src, gcode, packed); err != nil {
			cleanup()
			return "", noop, err
		}
		return packed, cleanup, nil
	}
	return gcode, cleanup, nil
}

func copyFile(src, dst string) error {
	in, err := os.Open(src)
	if err != nil {
		return err
	}
	defer in.Close()
	out, err := os.Create(dst)
	if err != nil {
		return err
	}
	if _, err := io.Copy(out, in); err != nil {
		out.Close()
		return err
	}
	return out.Close()
}

func extractPlateGcode(archive, dst string) error {
	r, err := zip.OpenReader(archive)
	if err != nil {
		return err
	}
	defer r.Close()
	for _, f := range r.File {
		if plateGcodeEntry.MatchString(f.Name) {
			in, err := f.Open()
			if err != nil {
				return err
			}
			defer in.Close()
			out, err := os.Create(dst)
			if err != nil {
				return err
			}
			if _, err := io.Copy(out, io.LimitReader(in, 4<<30)); err != nil {
				out.Close()
				return err
			}
			return out.Close()
		}
	}
	return errors.New("the .gcode.3mf holds no plate G-code")
}

func replacePlateGcode(archive, gcode, dst string) error {
	r, err := zip.OpenReader(archive)
	if err != nil {
		return err
	}
	defer r.Close()
	sum, err := fileMD5(gcode)
	if err != nil {
		return err
	}
	out, err := os.Create(dst)
	if err != nil {
		return err
	}
	w := zip.NewWriter(out)
	for _, f := range r.File {
		header := f.FileHeader
		switch {
		case plateGcodeEntry.MatchString(f.Name):
			fw, err := w.CreateHeader(&zip.FileHeader{Name: f.Name, Method: zip.Deflate, Modified: header.Modified})
			if err == nil {
				err = copyInto(fw, gcode)
			}
			if err != nil {
				w.Close()
				out.Close()
				return err
			}
		case strings.HasSuffix(f.Name, ".gcode.md5") && plateGcodeEntry.MatchString(strings.TrimSuffix(f.Name, ".md5")):
			fw, err := w.CreateHeader(&zip.FileHeader{Name: f.Name, Method: zip.Deflate, Modified: header.Modified})
			if err == nil {
				_, err = io.WriteString(fw, strings.ToUpper(hex.EncodeToString(sum)))
			}
			if err != nil {
				w.Close()
				out.Close()
				return err
			}
		default:
			if err := w.Copy(f); err != nil {
				w.Close()
				out.Close()
				return err
			}
		}
	}
	if err := w.Close(); err != nil {
		out.Close()
		return err
	}
	return out.Close()
}

func fileMD5(path string) ([]byte, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	h := md5.New()
	if _, err := io.Copy(h, f); err != nil {
		return nil, err
	}
	return h.Sum(nil), nil
}

func copyInto(w io.Writer, path string) error {
	f, err := os.Open(path)
	if err != nil {
		return err
	}
	defer f.Close()
	_, err = io.Copy(w, f)
	return err
}
