// The distributor compiles *only* this command into the paid client, with a pinned public key.
package main

import (
	"crypto/ed25519"
	"encoding/hex"
	"encoding/json"
	"io"
	"os"
	"strings"

	"yeartrace.local/licensing/internal/pass"
)

var publicKey string // set by the build from the distributor's public key

func main() {
	pub, err := hex.DecodeString(publicKey)
	if err != nil || len(pub) != ed25519.PublicKeySize {
		os.Exit(2)
	}
	in, err := io.ReadAll(io.LimitReader(os.Stdin, 2305))
	if err != nil || len(in) > 2304 {
		os.Exit(1)
	}
	install, token, found := strings.Cut(string(in), "\n")
	if !found {
		os.Exit(1)
	}
	c, err := pass.Verify(pub, install, token)
	if err != nil {
		os.Exit(1)
	}
	// Expose only what the local settings page needs.
	if json.NewEncoder(os.Stdout).Encode(map[string]any{
		"major": c.Major, "plan": c.Plan, "issued": c.Issued, "key_id": c.KeyID,
		"access": c.Access, "valid_until": c.ValidUntil, "renewal": c.Renewal, "revision": c.Revision, "state": c.State,
	}) != nil {
		os.Exit(2)
	}
}
