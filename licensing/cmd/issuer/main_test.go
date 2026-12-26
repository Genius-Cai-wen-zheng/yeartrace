package main

import (
	"crypto/ed25519"
	"crypto/rand"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"yeartrace.local/licensing/billing"
	"yeartrace.local/licensing/internal/pass"
	"yeartrace.local/licensing/issuer"
)

const install = "YT1-10000000000000000000000000000001"

func sample(plan string) billing.Projection {
	return billing.Projection{Install: install, Plan: plan, Access: "perpetual", Renewal: "none", Revision: 1, State: "active"}
}

func TestSubscriptionTerms(t *testing.T) {
	pub, priv, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	cfg := sample("test_Plan-3")
	cfg.Access = "term"
	cfg.ValidUntil = "2099-05-18T02:01:00Z"
	for _, renewal := range []string{"none", "automatic", "cancelled"} {
		cfg.Renewal = renewal
		cfg.Revision++
		token, err := issuer.Issue(priv, cfg)
		if err != nil {
			t.Fatal(err)
		}
		c, err := pass.Verify(pub, install, token)
		if err != nil || c.Entitlement != pass.Entitlement(cfg) {
			t.Fatal("subscription fields changed")
		}
	}
	cfg.State = "revoked"
	token, err := issuer.Issue(priv, cfg)
	if err != nil {
		t.Fatal(err)
	}
	if c, err := pass.Verify(pub, install, token); err != nil || c.State != "revoked" {
		t.Fatal("revocation rejected")
	}
	cfg.State = "active"
	cases := []billing.Projection{cfg, cfg, cfg, cfg, cfg, cfg, cfg, cfg, cfg}
	cases[0].ValidUntil = ""
	cases[1].ValidUntil = "2020-01-01T00:00:00Z"
	cases[2].Renewal = "anything"
	cases[3].Plan = ""
	cases[4].Plan = "invalid plan id"
	cases[5].Access = "perpetual"
	cases[6].Revision = 0
	cases[7].State = "client-asserted"
	cases[8].Revision = 1 << 60
	for i, example := range cases {
		if _, err := issuer.Issue(priv, example); err == nil {
			t.Fatalf("accepted incorrect entitlement %d", i)
		}
	}
}

func TestIsolatedSigningAndValidation(t *testing.T) {
	public, priv, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	wrong, _, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	for _, plan := range []string{"fixture_one", "other-test"} {
		token, err := issuer.Issue(priv, sample(plan))
		if err != nil {
			t.Fatal(err)
		}
		c, err := pass.Verify(public, install, token)
		if err != nil || c.Plan != plan || c.Major != 1 || c.Install != install || c.KeyID != pass.KeyID(public) {
			t.Fatal("valid receipt rejected")
		}
		if _, err = pass.Verify(wrong, install, token); err == nil {
			t.Fatal("untrusted issuer")
		}
		if _, err = pass.Verify(public, install[:len(install)-1]+"2", token); err == nil {
			t.Fatal("wrong installation")
		}
		for _, invalid := range []string{"", token + " ", token[:len(token)-1], "YT0." + token[4:], token[:8] + "!" + token[9:], strings.Repeat("X", 4096), token + "\n"} {
			if _, err = pass.Verify(public, install, invalid); err == nil {
				t.Fatal("damaged receipt accepted")
			}
		}
		// A correctly signed token from a different product line must not be usable here.
		altered := []pass.Claims{c, c, c, c, c, c}
		altered[0].Major++
		altered[1].Product = "Elsewhere"
		altered[2].Issued = "invalid"
		altered[3].Plan = ""
		altered[4].Reference = ""
		altered[5].KeyID = pass.KeyID(wrong)
		for _, bad := range altered {
			raw, _ := json.Marshal(bad)
			body := base64.RawURLEncoding.EncodeToString(raw)
			signature := ed25519.Sign(priv, []byte(pass.Domain+body))
			invalid := pass.Prefix + body + "." + base64.RawURLEncoding.EncodeToString(signature)
			if _, err = pass.Verify(public, install, invalid); err == nil {
				t.Fatal("invalid claims")
			}
		}
	}
	ex := sample("fixture")
	ex.Install = "email@example.invalid"
	if _, err := issuer.Issue(priv, ex); err == nil {
		t.Fatal("accepted unrelated identity")
	}
}
func TestVendorToolPreservesExistingFiles(t *testing.T) {
	root := t.TempDir()
	dir := filepath.Join(root, "测试目录")
	out := filepath.Join(root, "receipt.ytpass")
	initArgs := []string{"init", "-dir", dir}
	if err := run(initArgs); err != nil {
		t.Fatal(err)
	}
	if run(initArgs) == nil {
		t.Fatal("should not overwrite a key")
	}
	issue := []string{"issue", "-dir", dir, "-plan", "test_plan", "-revision", "1", "-access", "perpetual", "-install", install, "-out", out}
	if err := run(issue); err != nil {
		t.Fatal(err)
	}
	if run(issue) == nil {
		t.Fatal("should not overwrite an existing receipt")
	}
	receipt, err := os.ReadFile(out)
	if err != nil {
		t.Fatal(err)
	}
	pin, err := os.ReadFile(filepath.Join(dir, "issuer.pub"))
	if err != nil {
		t.Fatal(err)
	}
	pub, err := hex.DecodeString(strings.TrimSpace(string(pin)))
	if err != nil {
		t.Fatal(err)
	}
	if _, err = pass.Verify(pub, install, strings.TrimSpace(string(receipt))); err != nil {
		t.Fatal(err)
	}
	if err = os.WriteFile(filepath.Join(dir, "issuer.pub"), []byte("not a public key"), 0600); err != nil {
		t.Fatal(err)
	}
	issue[len(issue)-1] = filepath.Join(root, "new.ytpass")
	if run(issue) == nil {
		t.Fatal("key mismatch")
	}
}
