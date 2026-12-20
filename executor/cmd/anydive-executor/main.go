// Command anydive-executor is the trusted AnyDive executor process (D-6).
//
// It receives commands from the brain over the C-1 wire protocol, enforces
// ordering, freshness and revisions, and drives a target (C-4). This stub is
// replaced by A-2.
package main

import (
	"fmt"
	"os"
)

// version is stamped at build time with -ldflags "-X main.version=...".
var version = "0.0.0-dev"

func main() {
	if len(os.Args) > 1 && os.Args[1] == "--version" {
		fmt.Println(version)
		return
	}
	fmt.Fprintln(os.Stderr, "anydive-executor: not implemented yet (A-2)")
	os.Exit(2)
}
