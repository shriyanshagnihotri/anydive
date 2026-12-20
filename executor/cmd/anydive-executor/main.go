// Command anydive-executor is the trusted AnyDive executor process (D-6).
//
// It receives commands from the brain over the C-1 wire protocol, enforces
// ordering, freshness and revisions, and drives a target (C-4).
//
//	anydive-executor --target fake [--fake-script screen.json] [--addr 127.0.0.1:7878]
//	anydive-executor --target macos --target-opt key=value ...
//	anydive-executor --addr 0.0.0.0:7878 --tls-cert c.pem --tls-key k.pem   # needs ANYDIVE_EXECUTOR_TOKEN
//
// The default address is loopback only. A non-loopback address needs TLS and
// a bearer token from ANYDIVE_EXECUTOR_TOKEN (C-1, C-9). All held input is
// released on every exit path: stop, disconnect, takeover, signals, panics.
package main

import (
	"context"
	"crypto/tls"
	"errors"
	"flag"
	"fmt"
	"log/slog"
	"net"
	"net/http"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/internal/session"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

// version is stamped at build time with -ldflags "-X main.version=...".
var version = "0.0.0-dev"

// tokenEnv holds the bearer token (C-9).
const tokenEnv = "ANYDIVE_EXECUTOR_TOKEN"

type options struct {
	addr, target, fakeScript, tlsCert, tlsKey, logLevel string
	targetOpts                                          map[string]string
	origins                                             []string
	freshnessMs, deadlineMs                             int64
	captureFPS                                          float64
	requireToken, quiet, showVersion, listTargets       bool
}

func main() {
	if err := run(os.Args[1:]); err != nil {
		fmt.Fprintln(os.Stderr, "anydive-executor:", err)
		os.Exit(1)
	}
}

func parse(args []string) (*options, error) {
	o := &options{targetOpts: map[string]string{}}
	fs := flag.NewFlagSet("anydive-executor", flag.ContinueOnError)
	fs.StringVar(&o.addr, "addr", "127.0.0.1:7878", "listen address; non-loopback needs --tls-cert, --tls-key and "+tokenEnv)
	fs.StringVar(&o.target, "target", "", "target name (see --list-targets)")
	fs.StringVar(&o.fakeScript, "fake-script", "", "FakeScreen JSON for --target fake (same as --target-opt script=PATH)")
	fs.Func("target-opt", "target option key=value (repeatable)", func(v string) error {
		k, val, ok := strings.Cut(v, "=")
		if !ok || k == "" {
			return errors.New("want key=value")
		}
		o.targetOpts[k] = val
		return nil
	})
	fs.StringVar(&o.tlsCert, "tls-cert", "", "TLS certificate (PEM)")
	fs.StringVar(&o.tlsKey, "tls-key", "", "TLS private key (PEM)")
	fs.BoolVar(&o.requireToken, "require-token", false, "require "+tokenEnv+" even on loopback")
	fs.Func("allow-origin", "browser Origin allowed to connect (repeatable; default none)", func(v string) error {
		o.origins = append(o.origins, v)
		return nil
	})
	fs.Int64Var(&o.freshnessMs, "freshness-ms", 1500, "freshness window for stale_frame")
	fs.Int64Var(&o.deadlineMs, "default-deadline-ms", 30000, "deadline for commands without deadline_ms")
	fs.Float64Var(&o.captureFPS, "capture-fps", 10, "lowest capture rate asked of the target, for change tracking")
	fs.StringVar(&o.logLevel, "log-level", "info", "debug, info, warn or error")
	fs.BoolVar(&o.quiet, "quiet", false, "log errors only")
	fs.BoolVar(&o.showVersion, "version", false, "print the version and exit")
	fs.BoolVar(&o.listTargets, "list-targets", false, "print the registered targets and exit")
	if err := fs.Parse(args); err != nil {
		return nil, err
	}
	if fs.NArg() > 0 {
		return nil, fmt.Errorf("unexpected argument %q", fs.Arg(0))
	}
	if o.fakeScript != "" {
		o.targetOpts["script"] = o.fakeScript
	}
	return o, nil
}

func isLoopback(addr string) (bool, error) {
	host, _, err := net.SplitHostPort(addr)
	if err != nil {
		return false, fmt.Errorf("bad --addr %q: %w", addr, err)
	}
	if host == "localhost" {
		return true, nil
	}
	ip := net.ParseIP(host)
	return ip != nil && ip.IsLoopback(), nil
}

func newLogger(o *options) *slog.Logger {
	var lvl slog.Level
	if err := lvl.UnmarshalText([]byte(o.logLevel)); err != nil {
		lvl = slog.LevelInfo
	}
	if o.quiet {
		lvl = slog.LevelError
	}
	return slog.New(slog.NewTextHandler(os.Stderr, &slog.HandlerOptions{Level: lvl}))
}

func run(args []string) error {
	o, err := parse(args)
	if err != nil {
		if errors.Is(err, flag.ErrHelp) {
			return nil
		}
		return err
	}
	switch {
	case o.showVersion:
		fmt.Println(version)
		return nil
	case o.listTargets:
		fmt.Println(strings.Join(targets.Names(), "\n"))
		return nil
	case o.target == "":
		return fmt.Errorf("--target is required (one of %s)", strings.Join(targets.Names(), ", "))
	}
	loopback, err := isLoopback(o.addr)
	if err != nil {
		return err
	}
	token := os.Getenv(tokenEnv)
	useTLS := o.tlsCert != "" || o.tlsKey != ""
	if useTLS && (o.tlsCert == "" || o.tlsKey == "") {
		return errors.New("--tls-cert and --tls-key go together")
	}
	if !loopback && (!useTLS || token == "") {
		return fmt.Errorf("refusing non-loopback %s without TLS and %s (C-1)", o.addr, tokenEnv)
	}
	if o.requireToken && token == "" {
		return fmt.Errorf("--require-token needs %s", tokenEnv)
	}
	log := newLogger(o)

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM, syscall.SIGHUP)
	defer stop()
	factory, ok := targets.Lookup(o.target)
	if !ok {
		return fmt.Errorf("unknown target %q (have %s)", o.target, strings.Join(targets.Names(), ", "))
	}
	tgt, err := factory(ctx, o.targetOpts)
	if err != nil {
		return fmt.Errorf("target %s: %w", o.target, err)
	}
	defer closeTarget(tgt, log)

	srv, err := session.NewServer(ctx, tgt, session.Config{
		Token: token, RequireToken: o.requireToken || !loopback, AllowedOrigins: o.origins,
		FreshnessMs: o.freshnessMs, DefaultDeadlineMs: o.deadlineMs, CaptureFPS: o.captureFPS,
		ExecutorVersion: version, Log: log,
	})
	if err != nil {
		return err
	}
	return serve(ctx, srv, o, useTLS, log)
}

// closeTarget releases all input and closes the target, also after a panic
// in main's goroutine.
func closeTarget(tgt targets.Target, log *slog.Logger) {
	r := recover()
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	func() {
		defer func() { _ = recover() }()
		if err := tgt.ReleaseAll(ctx); err != nil {
			log.Error("release all at exit failed", "err", err)
		}
		_ = tgt.Close()
	}()
	if r != nil {
		panic(r)
	}
}

func serve(ctx context.Context, srv *session.Server, o *options, useTLS bool, log *slog.Logger) error {
	ln, err := net.Listen("tcp", o.addr)
	if err != nil {
		return err
	}
	hs := &http.Server{Handler: srv.Handler(), ReadHeaderTimeout: 5 * time.Second,
		TLSConfig: &tls.Config{MinVersion: tls.VersionTLS12}}
	errc := make(chan error, 1)
	go func() {
		if useTLS {
			errc <- hs.ServeTLS(ln, o.tlsCert, o.tlsKey)
		} else {
			errc <- hs.Serve(ln)
		}
	}()
	scheme := "ws"
	if useTLS {
		scheme = "wss"
	}
	log.Info("listening", "url", fmt.Sprintf("%s://%s%s", scheme, ln.Addr(), session.SessionPath),
		"target", o.target, "version", version)
	runCtx, cancel := context.WithCancel(ctx)
	done := make(chan struct{})
	go func() { srv.Run(runCtx); close(done) }()
	select {
	case <-ctx.Done():
		err = nil
	case err = <-errc:
	}
	cancel()
	<-done // Shutdown: stop the session, release all input
	sctx, scancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer scancel()
	_ = hs.Shutdown(sctx)
	if errors.Is(err, http.ErrServerClosed) {
		err = nil
	}
	return err
}
