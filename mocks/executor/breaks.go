package main

import (
	"fmt"
	"sort"
	"strings"
)

// breaks lists every rule the mock can be told to break (--break). Each one
// must make the conformance kit fail; tests/conformance/run.sh proves it.
var breaks = map[string]string{
	"run_announced":         "C-1 rule 1: run announced commands without waiting for ready",
	"ready_order":           "C-1 rule 2: run commands in the order they became ready, not first seen",
	"no_batch_halt":         "C-1 rule 3: keep running a batch after a failure",
	"ignore_takeover":       "C-1 rule 4: keep running queued commands after takeover",
	"no_release":            "C-1 rule 5: keep held keys after stop, disconnect or takeover",
	"no_stale":              "C-3 stale_frame: never reject stale frames",
	"drag_path_unchecked":   "RFC 0009 drag path: accept path points outside the frame",
	"stale_inspect":         "RFC 0010 stale_frame: reject an inspect whose region changed",
	"self_stale":            "RFC 0010 stale_frame: reject a command over a change made by its own batch",
	"no_superseded":         "C-3 superseded: ignore revisions",
	"no_duplicate":          "C-3 duplicate_id: run a reused id again",
	"no_bounds":             "C-3 out_of_bounds: accept coordinates outside the frame",
	"no_hard_rules":         "C-3 not_allowed: ignore the hard rules from ready",
	"no_unsupported":        "C-3 unsupported: pretend unsupported commands succeeded",
	"no_timeout":            "C-3 timeout: ignore deadlines",
	"swallow_failures":      "C-3 permission_missing, target_error: report target failures as success",
	"no_withdraw":           "RFC 0001 withdrawn: ignore withdrawn commands",
	"bad_seq":               "C-1 envelope: skip a seq number",
	"no_hello":              "C-1 hello: never send hello",
	"drop_unknown":          "C-1 unknown types: close the session instead of replying error",
	"frame_flood":           "C-1 frame: send unchanged frames faster than max_fps",
	"readback_after_result": "C-1 readback: send the readback after the result",
	"double_result":         "C-1 result: send two results per command",
	"no_readback_url":       "RFC 0004 readback.url: drop the page URL from readbacks",
	"busy_accept":           "C-1 session_busy: accept a second brain",
	"no_stop_ack":           "C-1 stop: close without answering stop",
	"not_ready_ignored":     "C-1 ready: accept commands before ready",
}

// breakSet holds the rules broken for this process.
type breakSet map[string]bool

func parseBreaks(spec string) (breakSet, error) {
	set := breakSet{}
	for _, b := range strings.Split(spec, ",") {
		b = strings.TrimSpace(b)
		if b == "" {
			continue
		}
		if _, ok := breaks[b]; !ok {
			return nil, fmt.Errorf("unknown --break %q (see --list-breaks)", b)
		}
		set[b] = true
	}
	return set, nil
}

func breakNames() []string {
	names := make([]string, 0, len(breaks))
	for n := range breaks {
		names = append(names, n)
	}
	sort.Strings(names)
	return names
}
