package main

// Target registrations (C-4, ADR-0007). Each target package registers itself
// by name in an init function with targets.Register; importing it here for
// its side effect makes it available as --target <name>.
//
// A-3 (macos) and A-4 (browser): add exactly one blank-import line for your
// package to this block, keep it sorted, and put any build constraints in your
// own package (for example a darwin-only file plus a stub for other systems).
import (
	_ "github.com/shriyanshagnihotri/anydive/executor/targets/browser"
	_ "github.com/shriyanshagnihotri/anydive/executor/targets/fake"
	_ "github.com/shriyanshagnihotri/anydive/executor/targets/macos"
)
