package main

import "testing"

func TestSettingsURL(t *testing.T) {
	tests := []struct {
		name    string
		raw     string
		want    string
		wantErr bool
	}{
		{name: "localhost", raw: "http://127.0.0.1:1234/private/", want: "http://127.0.0.1:1234/private/"},
		{name: "external host", raw: "http://example.com/private/", wantErr: true},
		{name: "https", raw: "https://127.0.0.1:1234/private/", wantErr: true},
		{name: "credentials", raw: "http://user@127.0.0.1:1234/private/", wantErr: true},
		{name: "empty", raw: "", wantErr: true},
		{name: "malformed", raw: "://127.0.0.1", wantErr: true},
	}
	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			got, err := settingsURL(test.raw)
			if (err != nil) != test.wantErr {
				t.Fatalf("settingsURL() error = %v, wantErr %v", err, test.wantErr)
			}
			if got != test.want {
				t.Fatalf("settingsURL() = %q, want %q", got, test.want)
			}
		})
	}
}
