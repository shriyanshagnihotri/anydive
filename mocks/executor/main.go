// Command mock-executor is a scripted stand-in for the AnyDive executor (A-1.3).
//
// It serves the C-1 wire protocol over a fake screen driven by a FakeScreen
// script (proto/schemas/testing/fake_screen.schema.json), obeys every C-1
// ordering rule and C-3 error code, and can be told to break any one of them
// with --break so the conformance kit can prove it notices. See ADR-0005.
//
//	mock-executor --addr 127.0.0.1:7878 --script screen.json [--break rule]
package main

import (
	"errors"
	"flag"
	"fmt"
	"log"
	"net"
	"net/http"
	"os"
	"sync"
	"time"

	"github.com/gorilla/websocket"

	"github.com/shriyanshagnihotri/anydive/mocks/executor/internal/proto"
)

const path = "/v0/session"

// server owns the single session slot and the fake device.
type server struct {
	script    *script
	breaks    breakSet
	freshness time.Duration
	dev       *device
	logf      func(string, ...any)

	mu       sync.Mutex
	current  *session
	sessions int
}

var upgrader = websocket.Upgrader{
	// Loopback only (checked at listen time), so any origin on this machine is fine.
	CheckOrigin: func(*http.Request) bool { return true },
}

func (s *server) handle(w http.ResponseWriter, r *http.Request) {
	conn, err := upgrader.Upgrade(w, r, nil)
	if err != nil {
		s.logf("upgrade: %v", err)
		return
	}
	s.mu.Lock()
	busy := s.current != nil && !s.breaks["busy_accept"]
	var sess *session
	if !busy {
		s.sessions++
		sess = newSession(s, conn, fmt.Sprintf("mock-%04d", s.sessions))
		s.current = sess
	}
	s.mu.Unlock()
	if busy {
		refuseBusy(conn)
		return
	}
	sess.serve()
	s.mu.Lock()
	if s.current == sess {
		s.current = nil
	}
	s.mu.Unlock()
}

// refuseBusy answers a second brain with error session_busy and closes (C-1).
func refuseBusy(conn *websocket.Conn) {
	body := proto.ErrorBody{Code: proto.ProtocolErrorCodeSessionBusy, Detail: "another brain holds the session"}
	env := envelope(proto.MessageTypeError, "", 1, 0, body)
	_ = conn.WriteJSON(env)
	_ = conn.WriteMessage(websocket.CloseMessage,
		websocket.FormatCloseMessage(websocket.ClosePolicyViolation, "session_busy"))
	_ = conn.Close()
}

func (s *server) session() *session {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.current
}

func main() {
	addr := flag.String("addr", "127.0.0.1:7878", "listen address; must be loopback")
	scriptPath := flag.String("script", "", "FakeScreen JSON script (default: plain fake screen)")
	breakSpec := flag.String("break", "", "comma-separated rules to break on purpose (see --list-breaks)")
	freshness := flag.Int("freshness-ms", 1500, "freshness window for stale_frame")
	listBreaks := flag.Bool("list-breaks", false, "print the breakable rules and exit")
	quiet := flag.Bool("quiet", false, "no logging")
	version := flag.Bool("version", false, "print the contract version and exit")
	flag.Parse()

	if *version {
		fmt.Println(proto.SchemaVersion)
		return
	}
	if *listBreaks {
		for _, n := range breakNames() {
			fmt.Printf("%-22s %s\n", n, breaks[n])
		}
		return
	}
	if err := run(*addr, *scriptPath, *breakSpec, *freshness, *quiet); err != nil {
		fmt.Fprintln(os.Stderr, "mock-executor:", err)
		os.Exit(1)
	}
}

func run(addr, scriptPath, breakSpec string, freshnessMs int, quiet bool) error {
	bs, err := parseBreaks(breakSpec)
	if err != nil {
		return err
	}
	sc, err := loadScript(scriptPath)
	if err != nil {
		return err
	}
	host, _, err := net.SplitHostPort(addr)
	if err != nil {
		return fmt.Errorf("bad --addr: %w", err)
	}
	if ip := net.ParseIP(host); host != "localhost" && (ip == nil || !ip.IsLoopback()) {
		return errors.New("the mock executor listens on loopback only (no TLS, no token)")
	}
	logf := log.New(os.Stderr, "mock-executor: ", log.Lmicroseconds).Printf
	if quiet {
		logf = func(string, ...any) {}
	}
	srv := &server{script: sc, breaks: bs, freshness: time.Duration(freshnessMs) * time.Millisecond,
		dev: newDevice(), logf: logf}
	mux := http.NewServeMux()
	mux.HandleFunc(path, srv.handle)
	ln, err := net.Listen("tcp", addr)
	if err != nil {
		return err
	}
	logf("listening on ws://%s%s (breaks: %v)", ln.Addr(), path, bs)
	hs := &http.Server{Handler: mux, ReadHeaderTimeout: 5 * time.Second}
	return hs.Serve(ln)
}
