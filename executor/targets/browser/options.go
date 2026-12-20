package browser

import (
	"fmt"
	"strconv"
	"strings"
)

// Option keys accepted by the factory (targets.Factory options map). The
// executor passes them from its command line.
const (
	// OptHeadless runs Chromium without a window: "true" (default) or "false".
	OptHeadless = "headless"
	// OptChrome is the path of the Chromium or Chrome binary. Empty means the
	// usual install locations and PATH.
	OptChrome = "chrome"
	// OptAttach is the DevTools address of a running browser, for example
	// "http://127.0.0.1:9222". The target then opens its own tab in a fresh
	// browser context instead of launching a browser.
	OptAttach = "attach"
	// OptURL is the page the display tab opens first (default about:blank).
	OptURL = "url"
	// OptWidth and OptHeight set the fixed viewport in CSS pixels
	// (default 1280 x 800). The display has scale 1, so frame pixels, display
	// points and CSS pixels coincide.
	OptWidth  = "width"
	OptHeight = "height"
	// OptNoSandbox disables the Chromium sandbox; needed in most containers.
	OptNoSandbox = "no-sandbox"
	// OptUserDataDir is the profile directory. Empty means a fresh temporary
	// profile that is removed on Close.
	OptUserDataDir = "user-data-dir"
	// OptDownloadDir allows downloads into this directory. Empty (default)
	// denies every download.
	OptDownloadDir = "download-dir"
	// OptHumanInput turns human-input detection on or off. It defaults to on
	// when headed and is always off when headless.
	OptHumanInput = "human-input"
	// OptAllowFile lets launch open file:// URLs (default false).
	OptAllowFile = "allow-file"
	// OptCaptureFormat is "png" (default, lossless) or "jpeg" (faster).
	OptCaptureFormat = "capture-format"
)

// Options is the parsed configuration of a browser target.
type Options struct {
	Headless      bool
	Chrome        string
	Attach        string
	URL           string
	Width         int
	Height        int
	NoSandbox     bool
	UserDataDir   string
	DownloadDir   string
	HumanInput    bool
	AllowFile     bool
	CaptureFormat string
}

const (
	defaultWidth  = 1280
	defaultHeight = 800
	minSide       = 200
	maxSide       = 4096
)

// ParseOptions validates the factory options. Unknown keys are an error so a
// typo on the command line does not silently fall back to a default.
func ParseOptions(m map[string]string) (Options, error) {
	o := Options{
		Headless:      true,
		URL:           "about:blank",
		Width:         defaultWidth,
		Height:        defaultHeight,
		CaptureFormat: "png",
	}
	humanSet := false
	for k, v := range m {
		var err error
		switch k {
		case OptHeadless:
			o.Headless, err = parseBool(k, v)
		case OptChrome:
			o.Chrome = v
		case OptAttach:
			o.Attach = v
		case OptURL:
			if v != "" {
				o.URL = v
			}
		case OptWidth:
			o.Width, err = parseSide(k, v)
		case OptHeight:
			o.Height, err = parseSide(k, v)
		case OptNoSandbox:
			o.NoSandbox, err = parseBool(k, v)
		case OptUserDataDir:
			o.UserDataDir = v
		case OptDownloadDir:
			o.DownloadDir = v
		case OptHumanInput:
			o.HumanInput, err = parseBool(k, v)
			humanSet = true
		case OptAllowFile:
			o.AllowFile, err = parseBool(k, v)
		case OptCaptureFormat:
			v = strings.ToLower(v)
			if v != "png" && v != "jpeg" {
				err = fmt.Errorf("browser: option %s must be png or jpeg, got %q", k, v)
			}
			o.CaptureFormat = v
		default:
			err = fmt.Errorf("browser: unknown option %q", k)
		}
		if err != nil {
			return Options{}, err
		}
	}
	if !humanSet {
		o.HumanInput = !o.Headless
	}
	if o.Headless {
		o.HumanInput = false
	}
	return o, nil
}

func parseBool(k, v string) (bool, error) {
	if v == "" {
		return true, nil
	}
	b, err := strconv.ParseBool(v)
	if err != nil {
		return false, fmt.Errorf("browser: option %s must be true or false, got %q", k, v)
	}
	return b, nil
}

func parseSide(k, v string) (int, error) {
	n, err := strconv.Atoi(v)
	if err != nil || n < minSide || n > maxSide {
		return 0, fmt.Errorf("browser: option %s must be an integer from %d to %d, got %q", k, minSide, maxSide, v)
	}
	return n, nil
}
