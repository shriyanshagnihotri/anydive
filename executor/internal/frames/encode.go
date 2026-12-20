package frames

import (
	"bytes"
	"encoding/base64"
	"fmt"
	"image"
	"image/jpeg"
	"image/png"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
)

// JPEGQuality is the quality used for jpeg frames.
const JPEGQuality = 80

// Formats lists the image formats the executor encodes (hello).
func Formats() []proto.ImageFormat {
	return []proto.ImageFormat{proto.ImageFormatPng, proto.ImageFormatJpeg}
}

// downscale resizes src to w x h with a box filter (area average). It
// returns src itself when the size already matches.
func downscale(src *image.RGBA, w, h int) *image.RGBA {
	sw, sh := src.Rect.Dx(), src.Rect.Dy()
	if sw == w && sh == h {
		return src
	}
	dst := image.NewRGBA(image.Rect(0, 0, w, h))
	xs := spans(sw, w)
	ys := spans(sh, h)
	sums := make([]uint32, 4*w)
	for dy := 0; dy < h; dy++ {
		clear(sums)
		y0, y1 := ys[dy], ys[dy+1]
		for y := y0; y < y1; y++ {
			row := src.Pix[y*src.Stride:]
			for dx := 0; dx < w; dx++ {
				var r, g, b, a uint32
				for x := xs[dx]; x < xs[dx+1]; x++ {
					p := row[4*x : 4*x+4 : 4*x+4]
					r += uint32(p[0])
					g += uint32(p[1])
					b += uint32(p[2])
					a += uint32(p[3])
				}
				sums[4*dx] += r
				sums[4*dx+1] += g
				sums[4*dx+2] += b
				sums[4*dx+3] += a
			}
		}
		out := dst.Pix[dy*dst.Stride:]
		for dx := 0; dx < w; dx++ {
			n := uint32((y1 - y0) * (xs[dx+1] - xs[dx]))
			for c := 0; c < 4; c++ {
				out[4*dx+c] = uint8((sums[4*dx+c] + n/2) / n)
			}
		}
	}
	return dst
}

// spans splits n source pixels into m non-empty consecutive runs and
// returns the m+1 boundaries.
func spans(n, m int) []int {
	b := make([]int, m+1)
	for i := 0; i <= m; i++ {
		b[i] = i * n / m
	}
	for i := 1; i <= m; i++ {
		if b[i] <= b[i-1] {
			b[i] = min(b[i-1]+1, n)
		}
	}
	return b
}

var pngEncoder = png.Encoder{CompressionLevel: png.BestSpeed}

// encode writes img in format (webp falls back to png, which the frame
// says) and returns the wire image.
func encode(img image.Image, format proto.ImageFormat) (proto.Image, error) {
	var buf bytes.Buffer
	var err error
	out := proto.ImageFormatPng
	if format == proto.ImageFormatJpeg {
		out = proto.ImageFormatJpeg
		err = jpeg.Encode(&buf, img, &jpeg.Options{Quality: JPEGQuality})
	} else {
		err = pngEncoder.Encode(&buf, img)
	}
	if err != nil {
		return proto.Image{}, fmt.Errorf("frames: encode %s: %w", out, err)
	}
	return proto.Image{Format: out, Data: base64.StdEncoding.EncodeToString(buf.Bytes())}, nil
}
