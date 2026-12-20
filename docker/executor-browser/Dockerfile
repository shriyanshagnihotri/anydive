# syntax=docker/dockerfile:1
# AnyDive executor with the browser target and headless Chromium (A-4.6).
# Build from the repo root:
#   docker build -f docker/executor-browser/Dockerfile -t anydive-executor-browser .
#   docker build -f docker/executor-browser/Dockerfile --target test .   # run the target's tests in the image
ARG GO_IMAGE=golang:1.27-trixie
ARG BASE_IMAGE=debian:trixie-slim

FROM ${GO_IMAGE} AS build
WORKDIR /src/executor
COPY executor/go.mod executor/go.sum ./
RUN go mod download
COPY executor/ ./
ARG VERSION=0.0.0-dev
RUN CGO_ENABLED=0 go build -trimpath -ldflags "-s -w -X main.version=${VERSION}" \
      -o /out/anydive-executor ./cmd/anydive-executor \
 && CGO_ENABLED=0 go test -c -o /out/browser.test ./targets/browser

FROM ${BASE_IMAGE} AS runtime
RUN apt-get update \
 && apt-get install -y --no-install-recommends chromium fonts-liberation fonts-dejavu-core ca-certificates tini \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 10001 anydive
COPY --from=build /out/anydive-executor /usr/local/bin/anydive-executor
USER anydive
WORKDIR /home/anydive
EXPOSE 7878
# The Chromium sandbox needs privileges a container rarely has; the container is the sandbox.
ENTRYPOINT ["tini", "--", "anydive-executor"]
CMD ["--target", "browser", "--target-opt", "no-sandbox=true", "--addr", "127.0.0.1:7878"]

# Test stage: the browser target's integration tests against this image's Chromium and the
# local fixtures. Not part of the shipped image.
FROM runtime AS test
COPY --chown=anydive bench/fixtures/web /home/anydive/src/bench/fixtures/web
COPY --from=build /out/browser.test /home/anydive/src/executor/targets/browser/browser.test
WORKDIR /home/anydive/src/executor/targets/browser
ENV ANYDIVE_BROWSER_TESTS=1 ANYDIVE_BROWSER_TESTS_CHROME=/usr/bin/chromium
RUN ./browser.test -test.v -test.count=1
