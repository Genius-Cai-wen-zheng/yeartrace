// Package issuer belongs on the distributor side only. It bridges a validated
// billing projection to an offline receipt without exposing order or price data.
package issuer

import (
	"crypto"
	"crypto/ed25519"
	"crypto/rand"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"time"

	"yeartrace.local/licensing/billing"
	"yeartrace.local/licensing/internal/pass"
)

// Issue accepts ONLY the result of a successful merchant-side ledger operation.
// Do not bind a request body to projection. A caller should persist each result
// under a unique (installation, revision) and reuse it for redelivery.
// crypto.Signer permits a separate Ed25519 signing service with a non-exportable key.
func Issue(signer crypto.Signer, projection billing.Projection) (string, error) {
	if signer == nil {
		return "", errors.New("缺少签发服务")
	}
	public, ok := signer.Public().(ed25519.PublicKey)
	if !ok || len(public) != ed25519.PublicKeySize {
		return "", errors.New("签发公钥类型不符")
	}
	var ref [16]byte
	if _, err := rand.Read(ref[:]); err != nil {
		return "", err
	}
	claims := pass.Claims{Product: "YearTrace", Major: pass.Major, Entitlement: pass.Entitlement(projection),
		Reference: hex.EncodeToString(ref[:]), Issued: time.Now().UTC().Format(time.RFC3339), KeyID: pass.KeyID(public)}
	if err := claims.Check(public, projection.Install); err != nil {
		return "", err
	}
	data, err := json.Marshal(claims)
	if err != nil {
		return "", err
	}
	b64 := base64.RawURLEncoding
	payload := b64.EncodeToString(data)
	sig, err := signer.Sign(rand.Reader, []byte(pass.Domain+payload), crypto.Hash(0))
	if err != nil {
		return "", err
	}
	token := pass.Prefix + payload + "." + b64.EncodeToString(sig)
	if _, err = pass.Verify(public, projection.Install, token); err != nil {
		return "", err
	}
	return token, nil
}
