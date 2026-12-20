package main

import (
	"strings"
	"testing"
)

func TestIsLoopback(t *testing.T) {
	for addr, want := range map[string]bool{
		"127.0.0.1:7878": true,
		"localhost:0":    true,
		"[::1]:7878":     true,
		"0.0.0.0:7878":   false,
		":7878":          false,
		"10.0.0.5:7878":  false,
	} {
		got, err := isLoopback(addr)
		if err != nil || got != want {
			t.Errorf("isLoopback(%q) = %v, %v; want %v", addr, got, err, want)
		}
	}
	if _, err := isLoopback("nonsense"); err == nil {
		t.Error("want an error for an address without a port")
	}
}

func TestParseOptions(t *testing.T) {
	o, err := parse([]string{"--target", "fake", "--fake-script", "s.json", "--target-opt", "k=v=w", "--allow-origin", "http://x"})
	if err != nil {
		t.Fatal(err)
	}
	if o.addr != "127.0.0.1:7878" || o.targetOpts["script"] != "s.json" || o.targetOpts["k"] != "v=w" || len(o.origins) != 1 {
		t.Fatalf("options %+v", o)
	}
	if _, err := parse([]string{"--target-opt", "novalue"}); err == nil {
		t.Error("want an error for --target-opt without =")
	}
}

func TestRunRefusesUnsafeSetups(t *testing.T) {
	t.Setenv(tokenEnv, "")
	for name, args := range map[string][]string{
		"no target":            {},
		"unknown target":       {"--target", "nope"},
		"non-loopback no TLS":  {"--target", "fake", "--addr", "0.0.0.0:0"},
		"half TLS":             {"--target", "fake", "--tls-cert", "c.pem"},
		"require token absent": {"--target", "fake", "--require-token"},
	} {
		if err := run(args); err == nil {
			t.Errorf("%s: run succeeded", name)
		}
	}
	t.Setenv(tokenEnv, "x")
	err := run([]string{"--target", "fake", "--addr", "0.0.0.0:0"})
	if err == nil || !strings.Contains(err.Error(), "TLS") {
		t.Errorf("non-loopback with token but no TLS: %v", err)
	}
}
