package main

import (
	"bytes"
	"encoding/base64"
	"fmt"
	"hash/fnv"
	"image"
	"image/color"
	"image/draw"
	"image/jpeg"
	"image/png"
	"math"
	"time"

	"github.com/shriyanshagnihotri/anydive/mocks/executor/internal/proto"
)

// keepFrames is how many sent frames stay known for freshness (ADR-0002: at least 64).
const keepFrames = 64

// captureTick is how often the fake screen is captured.
const captureTick = 20 * time.Millisecond

// frameLoop captures the fake screen and sends a frame whenever it changed,
// never faster than max_fps (C-1). The first frame goes out at once.
func (s *session) frameLoop() {
	s.mu.Lock()
	opts := s.capture
	s.mu.Unlock()
	interval := time.Duration(float64(time.Second) / opts.MaxFps)
	disp := s.srv.script.display
	scale := math.Min(1, float64(opts.MaxWidth)/float64(disp.Width))
	w := max(1, int64(math.Round(float64(disp.Width)*scale)))
	h := max(1, int64(math.Round(float64(disp.Height)*scale)))

	sent, last := -1, time.Time{}
	n := 0
	for {
		now := time.Now()
		captured := s.srv.dev.capture(now)
		count, changed := s.srv.dev.changeState()
		due := now.Sub(last) >= interval
		flood := s.breaks("frame_flood") && !last.IsZero()
		if captured && (due && count != sent || flood) {
			n++
			var region *proto.Region
			if sent >= 0 {
				region = changedRegion(s.srv.dev.changesSince(sent), scale)
			}
			s.sendFrame(fmt.Sprintf("f-%06d", n), now, count, w, h, scale, region, opts.Format)
			sent, last = count, now
		}
		wait := captureTick
		if !due && count != sent {
			wait = min(wait, interval-now.Sub(last))
		}
		t := time.NewTimer(wait)
		select {
		case <-s.done:
			t.Stop()
			return
		case <-changed:
		case <-t.C:
		}
		t.Stop()
	}
}

func changedRegion(chs []change, scale float64) *proto.Region {
	if len(chs) == 0 {
		return nil
	}
	r := scaleRegion(chs[0].region, scale)
	for _, c := range chs[1:] {
		r = union(r, scaleRegion(c.region, scale))
	}
	return &r
}

func (s *session) sendFrame(id string, at time.Time, changes int, w, h int64, scale float64,
	region *proto.Region, format proto.ImageFormat) {
	s.mu.Lock()
	s.frames[id] = frameRec{changes: changes, width: w, height: h, scale: scale}
	s.frameOrder = append(s.frameOrder, id)
	if len(s.frameOrder) > keepFrames {
		delete(s.frames, s.frameOrder[0])
		s.frameOrder = s.frameOrder[1:]
	}
	s.mu.Unlock()
	hsh := fnv.New64a()
	fmt.Fprintf(hsh, "%s/%d", s.srv.script.display.ID, changes)
	body := proto.FrameBody{FrameID: id, CapturedAtUs: s.us(at), Display: s.srv.script.display.ID,
		Width: w, Height: h, Hash: fmt.Sprintf("%016x", hsh.Sum64()), ChangedRegion: region,
		Image: proto.Image{Format: proto.ImageFormatPng, Data: render(w, h, s.srv.dev.changesSince(0), scale, format)}}
	if format == proto.ImageFormatJpeg {
		body.Image.Format = proto.ImageFormatJpeg
	}
	s.send(proto.MessageTypeFrame, body)
}

// render paints the fake screen: grey, with every changed region in a shade
// derived from its index. Synthetic pixels only (R-8).
func render(w, h int64, chs []change, scale float64, format proto.ImageFormat) string {
	img := image.NewGray(image.Rect(0, 0, int(w), int(h)))
	draw.Draw(img, img.Bounds(), &image.Uniform{C: color.Gray{Y: 200}}, image.Point{}, draw.Src)
	for i, c := range chs {
		r := scaleRegion(c.region, scale)
		rect := image.Rect(int(r.X), int(r.Y), int(r.X+r.Width), int(r.Y+r.Height))
		draw.Draw(img, rect, &image.Uniform{C: color.Gray{Y: uint8(40 + 37*i%160)}}, image.Point{}, draw.Src)
	}
	var buf bytes.Buffer
	if format == proto.ImageFormatJpeg {
		_ = jpeg.Encode(&buf, img, &jpeg.Options{Quality: 60})
	} else {
		_ = png.Encode(&buf, img)
	}
	return base64.StdEncoding.EncodeToString(buf.Bytes())
}
