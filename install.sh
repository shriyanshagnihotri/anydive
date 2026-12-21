#!/bin/sh
# AnyDive installer: clone, build, and put `anydive` on your PATH.
#
#   curl -fsSL https://raw.githubusercontent.com/test-zeus-ai/anydive/main/install.sh | sh
#
# What it does, and nothing else:
#   1. checks for git, Go, uv (installs uv for you if it is missing) and, on macOS, the Xcode
#      command-line tools;
#   2. clones the latest release into ~/.anydive/src (or updates that checkout);
#   3. runs `make build` there (the executor, and the Swift helper on macOS);
#   4. installs the `anydive` command with `uv tool install`;
#   5. creates ~/.anydive/env (mode 600) for your API key. If ANTHROPIC_API_KEY is set in your
#      shell, it is written there; otherwise you add it yourself. The key is never printed.
#
# Settings (environment variables):
#   ANYDIVE_DIR   where the checkout goes      (default: ~/.anydive/src)
#   ANYDIVE_REF   tag or branch to install     (default: the newest v* release tag)
#   ANYDIVE_REPO  repository to clone          (default: https://github.com/test-zeus-ai/anydive.git)
#
# The script is wrapped in main() so that a partial download runs nothing.

set -eu

REPO_DEFAULT="https://github.com/test-zeus-ai/anydive.git"

say() { printf '%s\n' "anydive-install: $*"; }
fail() {
	printf '%s\n' "anydive-install: error: $*" >&2
	exit 1
}
have() { command -v "$1" >/dev/null 2>&1; }

need_tools() {
	have git || fail "git is required. On macOS: xcode-select --install"
	have make || fail "make is required. On macOS: xcode-select --install"
	if ! have go; then
		fail "Go is required: https://go.dev/dl/ (on macOS: brew install go). An older Go fetches the version AnyDive needs by itself."
	fi
	if [ "$(uname -s)" = "Darwin" ] && ! have swift; then
		fail "the Xcode command-line tools are required on macOS: xcode-select --install"
	fi
	if ! have uv; then
		say "uv not found; installing it from astral.sh (user-local, no sudo)"
		have curl || fail "curl is required to install uv"
		curl -LsSf https://astral.sh/uv/install.sh | sh
		PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
		export PATH
		have uv || fail "uv was installed but is not on PATH; open a new shell and run this again"
	fi
}

newest_tag() {
	git ls-remote --tags --refs "$1" 'v*' 2>/dev/null |
		sed 's#.*refs/tags/##' |
		sed 's/^v//' |
		sort -t. -k1,1n -k2,2n -k3,3n |
		tail -n 1 |
		sed 's/^/v/'
}

fetch_source() {
	repo=$1 dir=$2 ref=$3
	if [ -d "$dir/.git" ]; then
		say "updating $dir to $ref"
		git -C "$dir" fetch --quiet --tags origin
		git -C "$dir" -c advice.detachedHead=false checkout --quiet "$ref"
		# a branch ref moves; a tag does not
		if git -C "$dir" show-ref --verify --quiet "refs/remotes/origin/$ref"; then
			git -C "$dir" merge --quiet --ff-only "origin/$ref"
		fi
	elif [ -e "$dir" ]; then
		fail "$dir exists and is not a git checkout; move it away or set ANYDIVE_DIR"
	else
		say "cloning $ref into $dir"
		mkdir -p "$(dirname "$dir")"
		git -c advice.detachedHead=false clone --quiet --branch "$ref" "$repo" "$dir"
	fi
}

prepare_env_file() {
	home=$1
	mkdir -p "$home"
	chmod 700 "$home"
	env_file="$home/env"
	if [ ! -f "$env_file" ]; then
		: >"$env_file"
	fi
	chmod 600 "$env_file"
	if [ -n "${ANTHROPIC_API_KEY:-}" ] && ! grep -q '^\(export \)\{0,1\}ANTHROPIC_API_KEY=' "$env_file"; then
		printf 'ANTHROPIC_API_KEY=%s\n' "$ANTHROPIC_API_KEY" >>"$env_file"
		say "saved ANTHROPIC_API_KEY from your shell to $env_file"
	fi
	if grep -q '^\(export \)\{0,1\}ANTHROPIC_API_KEY=.' "$env_file"; then
		KEY_READY=1
	else
		KEY_READY=0
	fi
}

main() {
	repo=${ANYDIVE_REPO:-$REPO_DEFAULT}
	home="$HOME/.anydive"
	dir=${ANYDIVE_DIR:-$home/src}

	need_tools

	ref=${ANYDIVE_REF:-}
	if [ -z "$ref" ]; then
		ref=$(newest_tag "$repo")
		[ -n "$ref" ] || ref=main
	fi

	fetch_source "$repo" "$dir" "$ref"

	say "building (make build)"
	make -C "$dir" build >/dev/null

	say "installing the anydive command (uv tool install)"
	uv tool install --quiet --force --editable "$dir/brain"

	prepare_env_file "$home"

	bin_dir=$(uv tool dir --bin 2>/dev/null || printf '%s' "$HOME/.local/bin")
	say "done: AnyDive $ref is installed in $dir"
	case ":$PATH:" in
	*":$bin_dir:"*) ;;
	*) say "add $bin_dir to your PATH (or run: uv tool update-shell)" ;;
	esac

	printf '\nNext:\n'
	if [ "$KEY_READY" -ne 1 ]; then
		printf '  - Put your key in %s (only you can read it):\n' "$home/env"
		printf '       %s >> %s\n' "printf 'ANTHROPIC_API_KEY=...\\n'" "$home/env"
	fi
	printf '  - Check the machine:   anydive --env-file %s doctor --target browser\n' "$home/env"
	printf '  - Try the browser:     see "Quick start: browser" in %s/README.md\n' "$dir"
	if [ "$(uname -s)" = "Darwin" ]; then
		printf '  - Use it on this Mac:  %s/bin/anydive-shim --setup   (grants Accessibility and Screen Recording)\n' "$dir"
	fi
}

main "$@"
