package main

import (
	"flag"
	"fmt"
	"net/url"
	"os"

	"github.com/wailsapp/wails/v3/pkg/application"
)

func settingsURL(raw string) (string, error) {
	parsed, err := url.ParseRequestURI(raw)
	if err != nil {
		return "", fmt.Errorf("invalid settings URL: %w", err)
	}
	if parsed.Scheme != "http" || parsed.Hostname() != "127.0.0.1" || parsed.User != nil {
		return "", fmt.Errorf("settings URL must use http on 127.0.0.1")
	}
	return parsed.String(), nil
}

func run() error {
	rawURL := flag.String("url", "", "localhost URL served by neha-captcha")
	flag.Parse()
	if flag.NArg() != 0 {
		return fmt.Errorf("unexpected arguments: %v", flag.Args())
	}
	target, err := settingsURL(*rawURL)
	if err != nil {
		return err
	}

	app := application.New(application.Options{
		Name:        "Neha Captcha",
		Description: "Configure Neha Captcha detection, phone pairing and virtual USB input",
	})
	app.Window.NewWithOptions(application.WebviewWindowOptions{
		Title:     "neha-captcha settings",
		Name:      "settings",
		Width:     1200,
		Height:    800,
		MinWidth:  900,
		MinHeight: 620,
		URL:       target,
	})
	if err := app.Run(); err != nil {
		return fmt.Errorf("run settings window: %w", err)
	}
	return nil
}

func main() {
	if err := run(); err != nil {
		fmt.Fprintln(os.Stderr, "neha-settings:", err)
		os.Exit(1)
	}
}
