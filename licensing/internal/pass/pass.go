// Package pass verifies YearTrace entitlements offline. It holds no signing key.
package pass

import (
	"bytes"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"regexp"
	"strings"
	"time"
)

const Prefix = "YT1."
const Major = 1
const Domain = "YearTrace Desktop entitlement v1\x00"

var (
	planID  = regexp.MustCompile("^[A-Za-z0-9_-]{1,48}$")
	invalid = errors.New("无效的本机授权凭证")
	code    = regexp.MustCompile("^YT1-[A-F0-9]{32}$")
	ref     = regexp.MustCompile("^[a-f0-9]{32}$")
)

// Entitlement is produced by an authorized distributor after settlement. Neither
// the price nor the definition of a plan belongs in the offline client.
type Entitlement struct {
	Install    string `json:"install"`
	Plan       string `json:"plan"`
	Access     string `json:"access"`
	ValidUntil string `json:"valid_until"`
	Renewal    string `json:"renewal"`
	Revision   int64  `json:"revision"`
	State      string `json:"state"`
}

type Claims struct {
	Entitlement
	Product   string `json:"product"`
	Major     int    `json:"major"`
	Reference string `json:"receipt"`
	Issued    string `json:"issued"`
	KeyID     string `json:"key_id"`
}

func KeyID(public ed25519.PublicKey) string {
	h := sha256.Sum256(public)
	return hex.EncodeToString(h[:8])
}

func (c Claims) Check(public ed25519.PublicKey, install string) error {
	if len(public) != ed25519.PublicKeySize || c.Product != "YearTrace" || c.Major != Major || c.KeyID != KeyID(public) ||
		!planID.MatchString(c.Plan) || !ref.MatchString(c.Reference) || !code.MatchString(install) || c.Install != install {
		return invalid
	}
	if c.State == "revoked" && c.Renewal == "automatic" {
		return invalid
	}
	if c.Revision < 1 || c.Revision > 9007199254740991 || (c.State != "active" && c.State != "revoked") {
		return invalid
	}
	t, err := time.Parse(time.RFC3339, c.Issued)
	if err != nil || t.UTC().Format(time.RFC3339) != c.Issued {
		return invalid
	}
	switch c.Access {
	case "perpetual":
		if c.ValidUntil != "" || c.Renewal != "none" {
			return invalid
		}
	case "term":
		until, err := time.Parse(time.RFC3339, c.ValidUntil)
		if err != nil || until.UTC().Format(time.RFC3339) != c.ValidUntil || (c.State == "active" && !until.After(t)) {
			return invalid
		}
		if c.Renewal != "none" && c.Renewal != "automatic" && c.Renewal != "cancelled" {
			return invalid
		}
	default:
		return invalid
	}
	return nil
}

func Verify(public ed25519.PublicKey, install, token string) (Claims, error) {
	var empty Claims
	if len(token) > 2048 || len(public) != ed25519.PublicKeySize || !strings.HasPrefix(token, Prefix) {
		return empty, invalid
	}
	payload, sigpart, found := strings.Cut(token[len(Prefix):], ".")
	if !found {
		return empty, invalid
	}
	b64 := base64.RawURLEncoding.Strict()
	sig, err := b64.DecodeString(sigpart)
	if err != nil || b64.EncodeToString(sig) != sigpart || !ed25519.Verify(public, []byte(Domain+payload), sig) {
		return empty, invalid
	}
	data, err := b64.DecodeString(payload)
	if err != nil || b64.EncodeToString(data) != payload {
		return empty, invalid
	}
	var c Claims
	if json.Unmarshal(data, &c) != nil || c.Check(public, install) != nil {
		return empty, invalid
	}
	canonical, err := json.Marshal(c)
	if err != nil || !bytes.Equal(canonical, data) {
		return empty, invalid
	}
	return c, nil
}
