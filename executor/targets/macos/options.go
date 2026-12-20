package macos

import (
	"context"
	"os"
	"os/exec"
	"path/filepath"
)

// shimName is the helper binary built from shims/macos.
const shimName = "anydive-shim"

// factory builds the target from --target-opt values. Option "shim" (or the
// ANYDIVE_SHIM environment variable) is the helper path; otherwise the helper
// is looked up next to the executor binary, in the Swift build directory of a
// source checkout, and on PATH.
func factory(ctx context.Context, options map[string]string) (*Target, error) {
	path, err := findShim(options["shim"])
	if err != nil {
		return nil, err
	}
	return New(ctx, helperConfig{Path: path})
}

func findShim(explicit string) (string, error) {
	if explicit != "" {
		return explicit, nil
	}
	if env := os.Getenv("ANYDIVE_SHIM"); env != "" {
		return env, nil
	}
	var candidates []string
	if exe, err := os.Executable(); err == nil {
		dir := filepath.Dir(exe)
		candidates = append(candidates,
			filepath.Join(dir, shimName),
			filepath.Join(dir, "..", "shims", "macos", ".build", "release", shimName),
			filepath.Join(dir, "..", "shims", "macos", ".build", "debug", shimName))
	}
	for _, c := range candidates {
		if info, err := os.Stat(c); err == nil && !info.IsDir() {
			return c, nil
		}
	}
	if p, err := exec.LookPath(shimName); err == nil {
		return p, nil
	}
	return "", errNoShim
}
