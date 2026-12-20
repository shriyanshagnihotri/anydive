//go:build darwin

package macos

import (
	"context"

	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

func init() {
	targets.Register(Name, func(ctx context.Context, options map[string]string) (targets.Target, error) {
		t, err := factory(ctx, options)
		if err != nil {
			return nil, err
		}
		return t, nil
	})
}
