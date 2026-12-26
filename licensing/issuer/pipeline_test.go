package issuer_test

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"encoding/base64"
	"encoding/json"
	"errors"
	"maps"
	"net/http"
	"strconv"
	"strings"
	"testing"
	"time"

	"yeartrace.local/licensing/billing"
	"yeartrace.local/licensing/internal/pass"
	"yeartrace.local/licensing/issuer"
)

// One synthetic subscription, one goroutine, no external calls or files.
type singleOrder struct{ row billing.Record }

func (s *singleOrder) Transact(_ context.Context, id string, fn func(*billing.Record) error) error {
	r := s.row
	if r.ID != "" && r.ID != id {
		return billing.ErrInvalid
	}
	r.Seen = maps.Clone(r.Seen)
	if err := fn(&r); err != nil {
		return err
	}
	s.row = r
	return nil
}

type channel struct {
	current billing.Snapshot
	event   billing.VerifiedEvent
	queries int
}

func (c *channel) Create(_ context.Context, o billing.Order) (billing.Checkout, error) {
	c.current.Order = o
	return billing.Checkout{Order: o, Reference: "gateway-private-handle"}, nil
}

func (c *channel) Query(_ context.Context, o billing.Order) (billing.Snapshot, error) {
	c.queries++
	if c.current.Order != o || c.current.Sequence == 0 {
		return billing.Snapshot{}, billing.ErrPending
	}
	return c.current, nil
}

func (c *channel) CancelAtPeriodEnd(_ context.Context, o billing.Order) error {
	if o != c.current.Order || c.current.Renewal != "automatic" {
		return billing.ErrInvalid
	}
	c.current.Sequence++
	c.current.Renewal = "cancelled"
	return nil
}

// Simulate the gateway's verified outcome for exactly the in-memory fixture.
func (c *channel) VerifyWebhook(_ context.Context, h http.Header, raw []byte) (billing.VerifiedEvent, error) {
	if h.Get("Test-Channel") != c.current.Merchant || string(raw) != c.event.ID {
		return billing.VerifiedEvent{}, billing.ErrInvalid
	}
	return c.event, nil
}

// Check the signed payload independently of the evolving Go Claims type.
// A future field must not silently expand what is handed to desktop users.
func checkDisclosure(t *testing.T, token string, hidden []string) {
	t.Helper()
	payload, _, ok := strings.Cut(strings.TrimPrefix(token, pass.Prefix), ".")
	data, err := base64.RawURLEncoding.Strict().DecodeString(payload)
	if !ok || err != nil {
		t.Fatal("cannot inspect signed payload")
	}
	var fields map[string]json.RawMessage
	if err := json.Unmarshal(data, &fields); err != nil {
		t.Fatal(err)
	}
	for _, name := range []string{
		"install", "plan", "access", "valid_until", "renewal", "revision", "state",
		"product", "major", "receipt", "issued", "key_id",
	} {
		if _, ok := fields[name]; !ok {
			t.Fatalf("missing receipt field %q", name)
		}
		delete(fields, name)
	}
	if len(fields) != 0 {
		t.Fatal("receipt includes unexpected data")
	}
	for _, canary := range hidden {
		if bytes.Contains(data, []byte(canary)) {
			t.Fatal("merchant-only test value leaked into an allowed field")
		}
	}
}

func TestSettlementToOfflineReceipt(t *testing.T) {
	ctx := context.Background()
	public, key, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	const install = "YT1-BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB"
	const plan = "opaque_test_ID"
	// Only this test supplies a synthetic catalog, using a non-monetary currency.
	offer := billing.Offer{SKU: "channel-private-sku", Currency: "XXX", Minor: 7419063528542719,
		Access: "term", AllowRenewal: true}
	ch := &channel{}
	l := billing.Ledger{Merchant: "merchant-private-account", Provider: ch, Store: &singleOrder{},
		Policy: billing.Policy{plan: offer}}
	checkout, err := l.Create(ctx, "merchant-private-order", "customer-private-account", install, plan, true)
	if err != nil {
		t.Fatal(err)
	}
	id, customer := checkout.ID, checkout.Customer
	if _, err = l.Query(ctx, id, customer); !errors.Is(err, billing.ErrPending) {
		t.Fatal("checkout alone should not prove settlement")
	}
	now := time.Now().UTC().Truncate(time.Second)
	first, next := now.Add(48*time.Hour), now.Add(96*time.Hour)
	hidden := []string{id, customer, l.Merchant, checkout.Reference, offer.SKU, offer.Currency,
		strconv.FormatInt(offer.Minor, 10)}
	headers := http.Header{"Test-Channel": {l.Merchant}}
	notify := func(eventID string) billing.Projection {
		t.Helper()
		ch.event = billing.VerifiedEvent{ID: eventID, Snapshot: ch.current}
		hidden = append(hidden, eventID)
		before := ch.queries
		p, err := l.Webhook(ctx, headers, []byte(eventID))
		if err != nil || ch.queries <= before {
			t.Fatalf("expected independently reconciled notification: %v", err)
		}
		return p
	}
	verify := func(p billing.Projection, revision int64, end time.Time, renewal, state string) {
		t.Helper()
		expected := billing.Projection{Install: install, Plan: plan, Access: "term",
			ValidUntil: end.Format(time.RFC3339), Renewal: renewal, Revision: revision, State: state}
		reconciled, err := l.Query(ctx, id, customer)
		if err != nil || reconciled != expected || p != expected {
			t.Fatalf("inconsistent merchant status at revision %d", revision)
		}
		token, err := issuer.Issue(key, reconciled)
		if err != nil {
			t.Fatal(err)
		}
		claims, err := pass.Verify(public, install, token)
		if err != nil || claims.Entitlement != pass.Entitlement(expected) {
			t.Fatalf("offline receipt did not preserve revision %d", revision)
		}
		offline := billing.Projection(claims.Entitlement)
		if offline.ActiveAt(now) != (state == "active") || offline.ActiveAt(end) {
			t.Fatal("offline access disagrees with the paid interval or revocation")
		}
		checkDisclosure(t, token, hidden)
	}

	ch.current = billing.Snapshot{Order: checkout.Order, Sequence: 1, State: "active",
		Renewal: "automatic", ValidUntil: first.Format(time.RFC3339)}
	verify(notify("private-first-charge"), 1, first, "automatic", "active")
	ch.current.Sequence++
	ch.current.ValidUntil = next.Format(time.RFC3339)
	verify(notify("private-renewal-charge"), 2, next, "automatic", "active")
	cancelled, err := l.CancelAtPeriodEnd(ctx, id, customer)
	if err != nil {
		t.Fatal(err)
	}
	verify(cancelled, 3, next, "cancelled", "active")
	ch.current.Sequence++
	ch.current.State = "revoked"
	verify(notify("private-refund"), 4, next, "cancelled", "revoked")
}
