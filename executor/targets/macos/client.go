package macos

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"sync"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

// errHelperGone is returned for calls in flight when the helper exits.
var errHelperGone = &targets.Error{Code: proto.ResultErrorCodeTargetError, Detail: "shim helper exited"}

// rpcError is a JSON-RPC error from the helper. Data carries the C-3 code.
type rpcError struct {
	Code    int    `json:"code"`
	Message string `json:"message"`
	Data    struct {
		Code   string `json:"code"`
		Detail string `json:"detail"`
	} `json:"data"`
}

// asTargetError maps a helper error to the C-4 error type.
func (e *rpcError) asTargetError() error {
	code := proto.ResultErrorCode(e.Data.Code)
	switch code {
	case proto.ResultErrorCodePermissionMissing, proto.ResultErrorCodeUnsupported:
	case proto.ResultErrorCodeTakeover:
		// The core reports takeover itself; the target only says the input stopped.
		code = proto.ResultErrorCodeTargetError
	default:
		code = proto.ResultErrorCodeTargetError
	}
	detail := e.Data.Detail
	if detail == "" {
		detail = e.Message
	}
	return &targets.Error{Code: code, Detail: detail}
}

// message is any line from the helper: a response or a notification.
type message struct {
	ID     *int64          `json:"id"`
	Method string          `json:"method"`
	Params json.RawMessage `json:"params"`
	Result json.RawMessage `json:"result"`
	Error  *rpcError       `json:"error"`
}

type response struct {
	result json.RawMessage
	err    error
}

// process is one running helper. A crashed helper is replaced by a new process.
type process struct {
	cmd     *exec.Cmd
	stdin   io.WriteCloser
	writeMu sync.Mutex

	mu      sync.Mutex
	nextID  int64
	pending map[int64]chan response

	done chan struct{} // closed when the helper exited and every call failed
}

// helperConfig says how to start the helper.
type helperConfig struct {
	Path string
	Args []string
	Env  []string // added to the executor's environment
}

// startProcess starts the helper. notify receives every notification; it runs
// on the reader goroutine and must not block.
func startProcess(cfg helperConfig, notify func(method string, params json.RawMessage)) (*process, error) {
	cmd := exec.Command(cfg.Path, cfg.Args...)
	cmd.Env = append(os.Environ(), cfg.Env...)
	cmd.Stderr = os.Stderr
	stdin, err := cmd.StdinPipe()
	if err != nil {
		return nil, fmt.Errorf("shim stdin: %w", err)
	}
	stdout, err := cmd.StdoutPipe()
	if err != nil {
		return nil, fmt.Errorf("shim stdout: %w", err)
	}
	if err := cmd.Start(); err != nil {
		return nil, fmt.Errorf("start shim %s: %w", cfg.Path, err)
	}
	p := &process{cmd: cmd, stdin: stdin, pending: map[int64]chan response{}, done: make(chan struct{})}
	go p.read(stdout, notify)
	return p, nil
}

func (p *process) read(stdout io.Reader, notify func(string, json.RawMessage)) {
	reader := bufio.NewReaderSize(stdout, 1<<20)
	for {
		line, err := reader.ReadBytes('\n')
		if len(line) > 1 {
			var msg message
			if json.Unmarshal(line, &msg) == nil {
				p.dispatch(msg, notify)
			}
		}
		if err != nil {
			break
		}
	}
	_ = p.cmd.Wait()
	p.mu.Lock()
	for id, ch := range p.pending {
		ch <- response{err: errHelperGone}
		delete(p.pending, id)
	}
	p.mu.Unlock()
	close(p.done)
}

func (p *process) dispatch(msg message, notify func(string, json.RawMessage)) {
	if msg.ID == nil {
		if msg.Method != "" {
			notify(msg.Method, msg.Params)
		}
		return
	}
	p.mu.Lock()
	ch, ok := p.pending[*msg.ID]
	delete(p.pending, *msg.ID)
	p.mu.Unlock()
	if !ok {
		return
	}
	if msg.Error != nil {
		ch <- response{err: msg.Error.asTargetError()}
		return
	}
	ch <- response{result: msg.Result}
}

// send writes a request and returns its id and the channel its response arrives on.
func (p *process) send(method string, params any) (int64, chan response, error) {
	p.mu.Lock()
	p.nextID++
	id := p.nextID
	ch := make(chan response, 1)
	p.pending[id] = ch
	p.mu.Unlock()
	line, err := json.Marshal(map[string]any{"jsonrpc": "2.0", "id": id, "method": method, "params": params})
	if err != nil {
		p.forget(id)
		return 0, nil, fmt.Errorf("encode %s: %w", method, err)
	}
	p.writeMu.Lock()
	_, err = p.stdin.Write(append(line, '\n'))
	p.writeMu.Unlock()
	if err != nil {
		p.forget(id)
		return 0, nil, errHelperGone
	}
	return id, ch, nil
}

func (p *process) forget(id int64) {
	p.mu.Lock()
	delete(p.pending, id)
	p.mu.Unlock()
}

// call sends a request and waits for its response, the helper's exit or ctx.
// onCancel runs (with the request id) when ctx ends first.
func (p *process) call(ctx context.Context, method string, params, result any, onCancel func(id int64)) error {
	id, ch, err := p.send(method, params)
	if err != nil {
		return err
	}
	select {
	case resp := <-ch:
		if resp.err != nil {
			return resp.err
		}
		if result != nil && len(resp.result) > 0 {
			if err := json.Unmarshal(resp.result, result); err != nil {
				return fmt.Errorf("decode %s result: %w", method, err)
			}
		}
		return nil
	case <-ctx.Done():
		p.forget(id)
		if onCancel != nil {
			onCancel(id)
		}
		return ctx.Err()
	}
}

// stop closes stdin, which makes the helper release input and exit, and kills
// it if it has not exited within grace.
func (p *process) stop(grace time.Duration) {
	_ = p.stdin.Close()
	select {
	case <-p.done:
	case <-time.After(grace):
		_ = p.cmd.Process.Kill()
		<-p.done
	}
}

// alive reports whether the helper still runs.
func (p *process) alive() bool {
	select {
	case <-p.done:
		return false
	default:
		return true
	}
}

// isGone reports whether err means the helper exited.
func isGone(err error) bool { return errors.Is(err, errHelperGone) }
