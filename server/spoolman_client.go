package main

import (
	"bufio"
	"bytes"
	"context"
	"crypto/rand"
	"crypto/sha1"
	"crypto/tls"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"strings"
	"sync"
	"time"
)

type spoolmanVendor struct {
	ID               int               `json:"id"`
	Name             string            `json:"name"`
	EmptySpoolWeight *float64          `json:"empty_spool_weight"`
	Extra            map[string]string `json:"extra"`
}

type spoolmanFilament struct {
	ID              int               `json:"id"`
	Name            string            `json:"name"`
	Vendor          *spoolmanVendor   `json:"vendor"`
	Material        string            `json:"material"`
	Price           *float64          `json:"price"`
	Density         *float64          `json:"density"`
	Diameter        *float64          `json:"diameter"`
	Weight          *float64          `json:"weight"`
	SpoolWeight     *float64          `json:"spool_weight"`
	ExtruderTemp    *float64          `json:"settings_extruder_temp"`
	BedTemp         *float64          `json:"settings_bed_temp"`
	ColorHex        string            `json:"color_hex"`
	MultiColorHexes string            `json:"multi_color_hexes"`
	Comment         string            `json:"comment"`
	Extra           map[string]string `json:"extra"`
}

type spoolmanSpool struct {
	ID              int               `json:"id"`
	Filament        spoolmanFilament  `json:"filament"`
	RemainingWeight *float64          `json:"remaining_weight"`
	InitialWeight   *float64          `json:"initial_weight"`
	UsedWeight      float64           `json:"used_weight"`
	SpoolWeight     *float64          `json:"spool_weight"`
	Price           *float64          `json:"price"`
	Location        string            `json:"location"`
	LotNr           string            `json:"lot_nr"`
	Comment         string            `json:"comment"`
	Archived        bool              `json:"archived"`
	FirstUsed       *time.Time        `json:"first_used"`
	LastUsed        *time.Time        `json:"last_used"`
	Extra           map[string]string `json:"extra"`
}

type spoolmanField struct {
	Key       string `json:"key"`
	Name      string `json:"name"`
	FieldType string `json:"field_type"`
	Unit      string `json:"unit,omitempty"`
	Order     int    `json:"order"`
}

type spoolmanError struct {
	Status  int
	Message string
}

func (e *spoolmanError) Error() string {
	if e.Message == "" {
		return fmt.Sprintf("Spoolman answered HTTP %d.", e.Status)
	}
	return e.Message
}

var errSpoolNotFound = errors.New("Spoolman doesn't know that spool.")

type spoolmanClient struct {
	base   *url.URL
	client *http.Client
}

func spoolmanURL(typed string) (*url.URL, error) {
	typed = strings.TrimSpace(typed)
	if !strings.Contains(typed, "://") {
		typed = "http://" + typed
	}
	u, err := url.Parse(typed)
	if err != nil || u.User != nil || u.RawQuery != "" || u.Fragment != "" {
		return nil, errors.New("Enter Spoolman's address, such as http://192.168.1.20:7912.")
	}
	base, err := hostURL(u.Scheme + "://" + u.Host)
	if err != nil {
		return nil, errors.New("Enter Spoolman's address, such as http://192.168.1.20:7912.")
	}
	p := strings.TrimRight(u.Path, "/")
	p = strings.TrimSuffix(strings.TrimSuffix(p, "/api/v1"), "/")
	base.Path = p
	return base, nil
}

func spoolmanHost(s *Server) (*PrinterConfig, error) {
	if s.cfg.PrinterStore == nil || s.cfg.PrinterStore.hosts == nil {
		return nil, errors.New("Printer connections are turned off on this server, so Spoolman can't be reached either.")
	}
	return &PrinterConfig{Name: "Spoolman", Kind: "spoolman", hosts: s.cfg.PrinterStore.hosts}, nil
}

func newSpoolmanClient(ctx context.Context, s *Server, base *url.URL) (*spoolmanClient, error) {
	p, err := spoolmanHost(s)
	if err != nil {
		return nil, err
	}
	p.URL = base.String()
	ctx, cancel := context.WithTimeout(ctx, 6*time.Second)
	defer cancel()
	client, err := hostClient(ctx, p, &url.URL{Scheme: base.Scheme, Host: base.Host})
	if err != nil {
		return nil, err
	}
	return &spoolmanClient{base: base, client: client}, nil
}

func (c *spoolmanClient) endpoint(path string) string {
	p, query, _ := strings.Cut(path, "?")
	u := c.base.JoinPath("api/v1", p)
	u.RawQuery = query
	return u.String()
}

func (c *spoolmanClient) call(ctx context.Context, method, path string, body, out any) error {
	ctx, cancel := context.WithTimeout(ctx, 15*time.Second)
	defer cancel()
	var reader io.Reader
	if body != nil {
		raw, err := json.Marshal(body)
		if err != nil {
			return err
		}
		reader = bytes.NewReader(raw)
	}
	req, err := http.NewRequestWithContext(ctx, method, c.endpoint(path), reader)
	if err != nil {
		return err
	}
	req.Header.Set("Accept", "application/json")
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	resp, err := c.client.Do(req)
	if err != nil {
		return spoolmanNetError(err)
	}
	defer resp.Body.Close()
	raw, err := io.ReadAll(io.LimitReader(resp.Body, 32<<20))
	if err != nil {
		return spoolmanNetError(err)
	}
	if resp.StatusCode < 200 || resp.StatusCode > 299 {
		return &spoolmanError{Status: resp.StatusCode, Message: spoolmanMessage(raw)}
	}
	if out != nil && len(raw) > 0 {
		if err := json.Unmarshal(raw, out); err != nil {
			return errors.New("Spoolman answered in a format PancakeSlicer doesn't understand.")
		}
	}
	return nil
}

func spoolmanNetError(err error) error {
	var dns *net.DNSError
	var opErr *net.OpError
	switch {
	case errors.Is(err, context.DeadlineExceeded) || os.IsTimeout(err):
		return errors.New("Spoolman didn't answer in time.")
	case errors.As(err, &dns):
		return errors.New("Couldn't find Spoolman's address on the network.")
	case errors.As(err, &opErr) && opErr.Op == "dial":
		return errors.New("Couldn't connect to Spoolman—check that it's running and reachable.")
	}
	return fmt.Errorf("Connection to Spoolman failed: %v", lastClause(err))
}

func spoolmanMessage(raw []byte) string {
	var body struct {
		Message string          `json:"message"`
		Detail  json.RawMessage `json:"detail"`
	}
	if json.Unmarshal(raw, &body) != nil {
		return ""
	}
	text := body.Message
	if text == "" {
		var detail string
		if json.Unmarshal(body.Detail, &detail) == nil {
			text = detail
		}
	}
	if text == "" {
		var list []struct {
			Msg string `json:"msg"`
			Loc []any  `json:"loc"`
		}
		if json.Unmarshal(body.Detail, &list) == nil {
			var parts []string
			for _, d := range list {
				if len(d.Loc) > 0 {
					parts = append(parts, fmt.Sprintf("%v: %s", d.Loc[len(d.Loc)-1], d.Msg))
				} else {
					parts = append(parts, d.Msg)
				}
			}
			text = strings.Join(parts, "; ")
		}
	}
	if len(text) > 300 {
		text = text[:300] + "..."
	}
	return text
}

func spoolmanFromMoonraker(ctx context.Context, p *PrinterConfig) (string, error) {
	secret, err := p.secret()
	if err != nil {
		return "", err
	}
	h, base, err := httpSession(ctx, p, secret)
	if err != nil {
		return "", err
	}
	var reply struct {
		Result struct {
			Config struct {
				Spoolman struct {
					Server string `json:"server"`
				} `json:"spoolman"`
			} `json:"config"`
		} `json:"result"`
	}
	ctx, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	if _, err := h.call(ctx, "GET", base.JoinPath("server/config").String(), nil, &reply); err != nil {
		return "", err
	}
	return strings.TrimSpace(reply.Result.Config.Spoolman.Server), nil
}

const websocketGUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

func spoolmanListen(ctx context.Context, s *Server, base *url.URL, connected func(), event func()) error {
	p, err := spoolmanHost(s)
	if err != nil {
		return err
	}
	target, err := p.hosts.resolve(ctx, base)
	if err != nil {
		return err
	}
	conn, err := (&net.Dialer{Timeout: 5 * time.Second}).DialContext(ctx, "tcp", target.String())
	if err != nil {
		return spoolmanNetError(err)
	}
	if base.Scheme == "https" {
		tc := tls.Client(conn, &tls.Config{ServerName: base.Hostname(), MinVersion: tls.VersionTLS12})
		hctx, cancel := context.WithTimeout(ctx, 10*time.Second)
		err := tc.HandshakeContext(hctx)
		cancel()
		if err != nil {
			conn.Close()
			return err
		}
		conn = tc
	}
	stop := context.AfterFunc(ctx, func() { conn.Close() })
	defer stop()
	defer conn.Close()
	nonce := make([]byte, 16)
	rand.Read(nonce)
	key := base64.StdEncoding.EncodeToString(nonce)
	path := strings.TrimRight(base.EscapedPath(), "/") + "/api/v1/"
	conn.SetDeadline(time.Now().Add(10 * time.Second))
	if _, err := fmt.Fprintf(conn, "GET %s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n", path, base.Host, key); err != nil {
		return err
	}
	br := bufio.NewReader(conn)
	resp, err := http.ReadResponse(br, nil)
	if err != nil {
		return err
	}
	resp.Body.Close()
	sum := sha1.Sum([]byte(key + websocketGUID))
	if resp.StatusCode != 101 || resp.Header.Get("Sec-WebSocket-Accept") != base64.StdEncoding.EncodeToString(sum[:]) {
		return fmt.Errorf("Spoolman refused live updates (HTTP %d).", resp.StatusCode)
	}
	conn.SetDeadline(time.Time{})
	var writeMu sync.Mutex
	send := func(op byte, payload []byte) error {
		writeMu.Lock()
		defer writeMu.Unlock()
		frame := []byte{0x80 | op, 0x80 | byte(len(payload))}
		mask := make([]byte, 4)
		rand.Read(mask)
		frame = append(frame, mask...)
		for i, b := range payload {
			frame = append(frame, b^mask[i%4])
		}
		conn.SetWriteDeadline(time.Now().Add(10 * time.Second))
		_, err := conn.Write(frame)
		return err
	}
	pinger := time.NewTicker(30 * time.Second)
	defer pinger.Stop()
	go func() {
		for {
			select {
			case <-ctx.Done():
				return
			case <-pinger.C:
				if send(0x9, nil) != nil {
					conn.Close()
					return
				}
			}
		}
	}()
	connected()
	for {
		conn.SetReadDeadline(time.Now().Add(95 * time.Second))
		var head [2]byte
		if _, err := io.ReadFull(br, head[:]); err != nil {
			return err
		}
		fin, op, masked, n := head[0]&0x80 != 0, head[0]&0x0f, head[1]&0x80 != 0, uint64(head[1]&0x7f)
		switch n {
		case 126:
			var ext [2]byte
			if _, err := io.ReadFull(br, ext[:]); err != nil {
				return err
			}
			n = uint64(binary.BigEndian.Uint16(ext[:]))
		case 127:
			var ext [8]byte
			if _, err := io.ReadFull(br, ext[:]); err != nil {
				return err
			}
			n = binary.BigEndian.Uint64(ext[:])
		}
		if n > 16<<20 {
			return errors.New("Spoolman sent an oversized live update.")
		}
		var mask [4]byte
		if masked {
			if _, err := io.ReadFull(br, mask[:]); err != nil {
				return err
			}
		}
		payload := make([]byte, n)
		if _, err := io.ReadFull(br, payload); err != nil {
			return err
		}
		if masked {
			for i := range payload {
				payload[i] ^= mask[i%4]
			}
		}
		switch op {
		case 0x8:
			send(0x8, nil)
			return errors.New("Spoolman closed live updates.")
		case 0x9:
			if len(payload) <= 125 {
				send(0xA, payload)
			}
		case 0xA:
		case 0x0, 0x1, 0x2:
			if fin {
				event()
			}
		}
	}
}
