package frames

import (
	"hash/fnv"
	"image"
	"image/draw"
)

// TileSize is the side of a change-detection tile in native pixels.
const TileSize = 8

// grid is the tile layout of one display.
type grid struct{ w, h, tx, ty int }

func newGrid(w, h int) grid {
	return grid{w: w, h: h, tx: (w + TileSize - 1) / TileSize, ty: (h + TileSize - 1) / TileSize}
}

func (g grid) tiles() int { return g.tx * g.ty }

// toRGBA returns img as an *image.RGBA with origin (0,0), converting only
// when it is not already one. *image.NRGBA is read in place: the channel
// values are only averaged and re-encoded, so straight alpha does not matter
// for opaque screen captures.
func toRGBA(img image.Image) *image.RGBA {
	switch m := img.(type) {
	case *image.RGBA:
		if m.Rect.Min == (image.Point{}) {
			return m
		}
	case *image.NRGBA:
		if m.Rect.Min == (image.Point{}) {
			return &image.RGBA{Pix: m.Pix, Stride: m.Stride, Rect: m.Rect}
		}
	}
	b := img.Bounds()
	out := image.NewRGBA(image.Rect(0, 0, b.Dx(), b.Dy()))
	draw.Draw(out, out.Rect, img, b.Min, draw.Src)
	return out
}

// tileMeans computes the perceptual hash of every tile: the mean R, G and B
// of its pixels (a block-mean hash), three bytes per tile, row-major. Every
// pixel is read once, so a one-pixel change in a tile moves its mean.
func tileMeans(img *image.RGBA, g grid, out []uint8) []uint8 {
	n := 3 * g.tiles()
	if cap(out) < n {
		out = make([]uint8, n)
	}
	out = out[:n]
	sums := make([]uint32, 3*g.tx)
	for ty := 0; ty < g.ty; ty++ {
		clear(sums)
		y0, y1 := ty*TileSize, min((ty+1)*TileSize, g.h)
		for y := y0; y < y1; y++ {
			row := img.Pix[y*img.Stride : y*img.Stride+4*g.w]
			for x, tx := 0, 0; x < g.w; tx++ {
				xe := min(x+TileSize, g.w)
				var r, gg, b uint32
				for ; x < xe; x++ {
					p := row[4*x : 4*x+3 : 4*x+3]
					r += uint32(p[0])
					gg += uint32(p[1])
					b += uint32(p[2])
				}
				sums[3*tx] += r
				sums[3*tx+1] += gg
				sums[3*tx+2] += b
			}
		}
		rows := uint32(y1 - y0)
		base := 3 * ty * g.tx
		for tx := 0; tx < g.tx; tx++ {
			cols := uint32(min((tx+1)*TileSize, g.w) - tx*TileSize)
			cnt := rows * cols
			out[base+3*tx] = uint8((sums[3*tx] + cnt/2) / cnt)
			out[base+3*tx+1] = uint8((sums[3*tx+1] + cnt/2) / cnt)
			out[base+3*tx+2] = uint8((sums[3*tx+2] + cnt/2) / cnt)
		}
	}
	return out
}

// tileDiffers reports whether tile t differs between a and b by more than
// tol in any channel.
func tileDiffers(a, b []uint8, t, tol int) bool {
	i := 3 * t
	return absDiff(a[i], b[i]) > tol || absDiff(a[i+1], b[i+1]) > tol || absDiff(a[i+2], b[i+2]) > tol
}

func absDiff(a, b uint8) int {
	if a > b {
		return int(a - b)
	}
	return int(b - a)
}

// frameHash is the hash of a whole frame: FNV-64a over its tile means.
func frameHash(means []uint8) uint64 {
	h := fnv.New64a()
	_, _ = h.Write(means)
	return h.Sum64()
}
