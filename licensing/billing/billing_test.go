package billing

import (
	"context"
	"encoding/json"
	"errors"
	"maps"
	"net/http"
	"strings"
	"sync"
	"testing"
	"time"
)

// Values and amounts below are test fixtures only. No HTTP client or server.
const (
	install = "YT1-0123456789ABCDEF0123456789ABCDEF"
	other   = "YT1-00000000000000000000000000000000"
	until   = "2031-06-01T00:00:00Z"
	later   = "2031-07-01T00:00:00Z"
)

var (
	ctx     = context.Background()
	offline = errors.New("simulated gateway or storage outage")
)

type memory struct {
	sync.Mutex
	rows           map[string]Record
	failAfterWrite bool
}

func (db *memory) Transact(ctx context.Context, id string, fn func(*Record) error) error {
	db.Lock()
	defer db.Unlock()
	if err := ctx.Err(); err != nil {
		return err
	}
	r := db.rows[id]
	r.Seen = maps.Clone(r.Seen)
	if err := fn(&r); err != nil {
		return err
	}
	for otherID, old := range db.rows {
		if otherID != id && old.Install == r.Install {
			return ErrConflict
		}
	}
	if db.failAfterWrite && r.Current != db.rows[id].Current {
		return offline
	}
	db.rows[id] = r
	return nil
}

type gateway struct {
	sync.Mutex
	sales                                 map[string]Checkout
	snapshot                              Snapshot
	event                                 VerifiedEvent
	failCreate, wrongCheckout, slowCancel bool
	cancels, queries                      int
}

func (g *gateway) Create(_ context.Context, o Order) (Checkout, error) {
	g.Lock()
	defer g.Unlock()
	if _, ok := g.sales[o.ID]; !ok {
		g.sales[o.ID] = Checkout{o, "mock-" + o.ID}
	}
	x := g.sales[o.ID]
	if g.failCreate {
		return x, offline
	}
	if g.wrongCheckout {
		x.Customer = "wrong"
	}
	return x, nil
}
func (g *gateway) CancelAtPeriodEnd(_ context.Context, o Order) error {
	g.Lock()
	defer g.Unlock()
	g.cancels++
	if g.slowCancel {
		return nil
	}
	if g.snapshot.Order != o {
		return ErrInvalid
	}
	if g.snapshot.Renewal == "automatic" {
		g.snapshot.Sequence++
		g.snapshot.Renewal = "cancelled"
	}
	return nil
}
func (g *gateway) Query(_ context.Context, _ Order) (Snapshot, error) {
	g.Lock()
	defer g.Unlock()
	g.queries++
	if g.snapshot.Sequence == 0 {
		return Snapshot{}, ErrPending
	}
	return g.snapshot, nil
}
func (g *gateway) VerifyWebhook(_ context.Context, h http.Header, raw []byte) (VerifiedEvent, error) {
	// Fixtures model verified and rejected outcomes. This is not a signature algorithm.
	if h.Get("Test") != "verified" || string(raw) != "unaltered fixture" {
		return g.event, ErrInvalid // even a nonempty event cannot override an error
	}
	return g.event, nil
}

func config() (Ledger, *gateway, *memory) {
	g := &gateway{sales: map[string]Checkout{}}
	db := &memory{rows: map[string]Record{}}
	return Ledger{"example", Policy{
		"fixture_1": {"synthetic-1", "XXX", "term", 7, true},
		"fixture_2": {"synthetic-2", "XXX", "perpetual", 99, false},
	}, g, db}, g, db
}
func create(l Ledger) (Checkout, error) {
	return l.Create(ctx, "order", "customer", install, "fixture_1", true)
}
func hook(l Ledger) (Projection, error) {
	return l.Webhook(ctx, http.Header{"Test": {"verified"}}, []byte("unaltered fixture"))
}
func setup(t *testing.T) (Ledger, *gateway, *memory) {
	t.Helper()
	l, g, db := config()
	x, err := create(l)
	if err != nil {
		t.Fatal(err)
	}
	g.snapshot = Snapshot{x.Order, 1, "active", "automatic", until}
	g.event = VerifiedEvent{"event-1", g.snapshot}
	return l, g, db
}
func rejected(t *testing.T, p Projection, err error) {
	t.Helper()
	if err == nil || p != (Projection{}) {
		t.Fatalf("unexpected entitlement %+v, %v", p, err)
	}
}
func state(t *testing.T, l Ledger, rev int64) Projection {
	t.Helper()
	p, err := l.Query(ctx, "order", "customer")
	if err != nil || p.Revision != rev {
		t.Fatalf("want rev %d, got %+v %v", rev, p, err)
	}
	return p
}
func TestEmptyPolicyAndInvalidRequests(t *testing.T) {
	l, g, db := config()
	offers := l.Policy
	l.Policy = nil
	if _, err := create(l); err == nil {
		t.Fatal("empty catalog allowed sale")
	}
	offer := offers["fixture_1"]
	for _, change := range []func(*Offer){
		func(a *Offer) { a.Currency = "xxx" },
		func(a *Offer) { a.Minor = -1 },
		func(a *Offer) { a.Minor = 0 },
		func(a *Offer) { a.SKU = "" },
		func(a *Offer) { a.Access = "other" },
		func(a *Offer) { a.Access = "perpetual" },
		func(a *Offer) { a.AllowRenewal = false },
	} {
		a := offer
		change(&a)
		l.Policy = Policy{"fixture_1": a}
		if _, err := create(l); err == nil {
			t.Fatalf("allowed invalid offer %+v", a)
		}
	}
	for _, key := range []string{"", strings.Repeat("a", 49), "a.b", "a/b", "中文", "t\n"} {
		l.Policy = Policy{key: offer}
		if _, err := l.Create(ctx, "order", "customer", install, key, true); err == nil {
			t.Fatalf("plan %q", key)
		}
	}
	l.Policy = offers
	for _, id := range []string{"", strings.ToLower(install), install + "0", install[1:]} {
		if _, err := l.Create(ctx, "order", "customer", id, "fixture_1", true); err == nil {
			t.Fatal("invalid install")
		}
	}
	if len(db.rows) != 0 || len(g.sales) != 0 {
		t.Fatal("invalid inputs reached storage or gateway")
	}
}
func TestReservationTimeoutRetryAndFrozenOffer(t *testing.T) {
	l, g, db := config()
	g.failCreate = true
	if x, err := create(l); !errors.Is(err, offline) || x != (Checkout{}) {
		t.Fatal("exposed failed checkout")
	}
	g.failCreate = false
	g.wrongCheckout = true
	if _, err := create(l); err == nil {
		t.Fatal("cross-customer checkout")
	}
	g.wrongCheckout = false
	x, err := create(l)
	if err != nil {
		t.Fatal(err)
	}
	y, err := create(l)
	if err != nil || x != y || len(g.sales) != 1 {
		t.Fatal("duplicate checkout")
	}
	for _, args := range [][3]string{{"order", "wrong", install}, {"order", "customer", other}, {"another", "customer", install}} {
		if _, err = l.Create(ctx, args[0], args[1], args[2], "fixture_1", true); err == nil {
			t.Fatal("binding changed")
		}
	}
	if len(g.sales) != 1 || db.rows["order"].Current != (Snapshot{}) {
		t.Fatal("checkout granted access")
	}
	p, err := l.Query(ctx, "order", "customer")
	rejected(t, p, err)
	g.snapshot = Snapshot{x.Order, 1, "active", "automatic", until}
	l.Policy = nil // removing or repricing an offer cannot rewrite an active purchase
	state(t, l, 1)
}
func TestBindingAndAuthenticatedSnapshots(t *testing.T) {
	mutations := map[string]func(*Snapshot){
		"merchant": func(s *Snapshot) { s.Merchant = "other" },
		"customer": func(s *Snapshot) { s.Customer = "other" },
		"order":    func(s *Snapshot) { s.ID = "other" },
		"plan":     func(s *Snapshot) { s.Plan = "other" },
		"sku":      func(s *Snapshot) { s.SKU = "other" },
		"currency": func(s *Snapshot) { s.Currency = "YYY" },
		"amount":   func(s *Snapshot) { s.Minor++ },
		"consent":  func(s *Snapshot) { s.Automatic = false; s.Renewal = "none" },
		"access":   func(s *Snapshot) { s.Access = "perpetual"; s.ValidUntil = ""; s.Renewal = "none"; s.Automatic = false },
		"revision": func(s *Snapshot) { s.Sequence = -1 },
		"overflow": func(s *Snapshot) { s.Sequence = maxRevision + 1 },
		"pending":  func(s *Snapshot) { s.State = "pending" },
		"renewal":  func(s *Snapshot) { s.Renewal = "none" },
		"timezone": func(s *Snapshot) { s.ValidUntil = "2031-06-01T00:00:00+00:00" },
		"invalid":  func(s *Snapshot) { s.ValidUntil = "2031-02-29T00:00:00Z" },
		"missing":  func(s *Snapshot) { s.ValidUntil = "" },
		"revoked":  func(s *Snapshot) { s.State = "revoked" },
	}
	for key, mutate := range mutations {
		t.Run(key, func(t *testing.T) {
			l, g, db := setup(t)
			mutate(&g.event.Snapshot)
			p, err := hook(l)
			rejected(t, p, err)
			g.event.Snapshot = g.snapshot
			mutate(&g.snapshot)
			p, err = hook(l)
			rejected(t, p, err)
			p, err = l.Query(ctx, "order", "customer")
			rejected(t, p, err)
			if r := db.rows["order"]; r.Current.Sequence != 0 || len(r.Seen) > 0 {
				t.Fatal("invalid snapshot persisted")
			}
		})
	}
}
func TestVerificationRequiredAndAtomicReplay(t *testing.T) {
	l, g, db := setup(t)
	for _, body := range [][]byte{nil, []byte("unaltered fixture"), []byte("tampered"), make([]byte, 1<<20+1)} {
		p, err := l.Webhook(ctx, nil, body)
		rejected(t, p, err)
	}
	if g.queries != 0 {
		t.Fatal("unverified request reached query")
	}
	g.snapshot = Snapshot{}
	p, err := hook(l)
	rejected(t, p, err)
	g.snapshot = g.event.Snapshot
	db.failAfterWrite = true
	p, err = hook(l)
	rejected(t, p, err)
	if len(db.rows["order"].Seen) != 0 {
		t.Fatal("failed commit consumed event")
	}
	db.failAfterWrite = false
	var wg sync.WaitGroup
	for range 32 {
		wg.Add(1)
		go func() {
			defer wg.Done()
			p, err := hook(l)
			if err != nil || p.Revision != 1 || p.Install != install {
				t.Error("concurrent retry failed")
			}
		}()
	}
	wg.Wait()
	if len(db.rows["order"].Seen) != 1 {
		t.Fatal("not exactly once")
	}
	g.snapshot.Sequence++
	g.snapshot.ValidUntil = later
	g.event.Snapshot = g.snapshot // reuse same ID with different meaning
	p, err = hook(l)
	rejected(t, p, err)
	if db.rows["order"].Current.Sequence != 1 {
		t.Fatal("event collision advanced state")
	}
	g.event.ID = "event-2"
	p, err = hook(l)
	if err != nil || p.Revision != 2 || p.ValidUntil != later {
		t.Fatal("renewal missing")
	}
	if _, err = create(l); err == nil {
		t.Fatal("reopened settled checkout")
	}
}
func TestOutOfOrderAndExpiry(t *testing.T) {
	l, g, db := setup(t)
	old := g.snapshot
	g.snapshot.Sequence = 3
	g.snapshot.ValidUntil = later
	p, err := hook(l) // authenticated lookup supersedes earlier delivery
	if err != nil || p.Revision != 3 {
		t.Fatal(p, err)
	}
	boundary, _ := time.Parse(time.RFC3339, later)
	if !p.ActiveAt(boundary.Add(-time.Nanosecond)) || p.ActiveAt(boundary) ||
		p.ActiveAt(boundary.Add(time.Second)) || p.ActiveAt(time.Time{}) {
		t.Fatal("expiry boundary")
	}
	g.snapshot = old
	if state(t, l, 3) != p {
		t.Fatal("stale lookup rolled status back")
	}
	g.event = VerifiedEvent{"event-4", db.rows["order"].Current}
	g.event.Sequence++
	v, err := hook(l)
	rejected(t, v, err)
	if !errors.Is(err, ErrPending) {
		t.Fatal("ahead of gateway should retry")
	}
	g.snapshot = g.event.Snapshot
	g.snapshot.ValidUntil = until
	v, err = l.Query(ctx, "order", "customer")
	rejected(t, v, err)
	g.snapshot.Sequence = 3 // same version but altered fields
	v, err = l.Query(ctx, "order", "customer")
	rejected(t, v, err)
}
func TestCancellationRetainsAccessAndRefundIsTerminal(t *testing.T) {
	l, g, _ := setup(t)
	before := state(t, l, 1)
	at, _ := time.Parse(time.RFC3339, "2031-05-30T00:00:00Z")
	p, err := l.CancelAtPeriodEnd(ctx, "order", "other")
	rejected(t, p, err)
	if g.cancels != 0 {
		t.Fatal("wrong customer cancelled")
	}
	g.slowCancel = true
	p, err = l.CancelAtPeriodEnd(ctx, "order", "customer")
	rejected(t, p, err)
	if !errors.Is(err, ErrPending) {
		t.Fatal("speculative cancellation")
	}
	g.slowCancel = false
	for range 2 {
		p, err = l.CancelAtPeriodEnd(ctx, "order", "customer")
		if err != nil || p.Renewal != "cancelled" || p.ValidUntil != before.ValidUntil || !p.ActiveAt(at) {
			t.Fatal("lost paid term")
		}
	}
	if g.cancels != 2 {
		t.Fatal("duplicate cancel")
	}
	g.snapshot.Sequence++
	g.snapshot.Renewal = "automatic"
	p, err = l.Query(ctx, "order", "customer")
	rejected(t, p, err)
	g.snapshot.Renewal = "cancelled"
	g.snapshot.ValidUntil = later
	p, err = l.Query(ctx, "order", "customer")
	rejected(t, p, err)
	g.snapshot.ValidUntil = until
	g.snapshot.State = "revoked"
	p = state(t, l, 3)
	if p.ActiveAt(at) {
		t.Fatal("revoked still active")
	}
	g.snapshot.Sequence++
	g.snapshot.State = "active"
	p, err = l.Query(ctx, "order", "customer")
	rejected(t, p, err)
}
func TestOptionalPerpetualAndManualTerm(t *testing.T) {
	for _, key := range []string{"fixture_1", "fixture_2"} {
		l, g, _ := config()
		x, err := l.Create(ctx, "order", "customer", install, key, false)
		if err != nil {
			t.Fatal(err)
		}
		g.snapshot = Snapshot{x.Order, 1, "active", "none", ""}
		if x.Access == "term" {
			g.snapshot.ValidUntil = until
		}
		p := state(t, l, 1)
		now, _ := time.Parse(time.RFC3339, later)
		if p.ActiveAt(now) != (x.Access == "perpetual") {
			t.Fatal("wrong duration")
		}
		raw, err := json.Marshal(p)
		if err != nil {
			t.Fatal(err)
		}
		var fields map[string]any
		if err = json.Unmarshal(raw, &fields); err != nil || len(fields) != 7 {
			t.Fatal("projection contract")
		}
		for _, name := range []string{"install", "plan", "access", "valid_until", "renewal", "revision", "state"} {
			if _, ok := fields[name]; !ok {
				t.Fatal(name)
			}
		}
		p, err = l.CancelAtPeriodEnd(ctx, "order", "customer")
		rejected(t, p, err)
		if g.cancels != 0 {
			t.Fatal("unwanted gateway call")
		}
		g.snapshot.Sequence++
		g.snapshot.Renewal = "automatic"
		p, err = l.Query(ctx, "order", "customer")
		rejected(t, p, err)
	}
}

// A lookup occurs outside the transaction. A misconfigured backend must not
// let a concurrent reassignment deliver an entitlement to a different device.
type swapDevice struct {
	*gateway
	db *memory
}

func (g swapDevice) Query(ctx context.Context, o Order) (Snapshot, error) {
	s, err := g.gateway.Query(ctx, o)
	g.db.Lock()
	r := g.db.rows[o.ID]
	r.Install = other
	g.db.rows[o.ID] = r
	g.db.Unlock()
	return s, err
}

func TestStaleOwnershipProviderErrorAndConflictingStatus(t *testing.T) {
	l, g, db := setup(t)
	p, err := l.Query(ctx, "", "customer")
	rejected(t, p, err)
	p, err = l.Query(ctx, "order", "unrelated")
	rejected(t, p, err)
	if g.queries != 0 {
		t.Fatal("unauthorized query reached provider")
	}
	g.event.ValidUntil = later
	p, err = hook(l)
	rejected(t, p, err)
	g.event.Snapshot = g.snapshot
	state(t, l, 1)
	g.snapshot.Customer = "wrong"
	p, err = l.CancelAtPeriodEnd(ctx, "order", "customer")
	rejected(t, p, err)
	g.snapshot.Customer = "customer"
	l.Provider = swapDevice{g, db}
	p, err = hook(l)
	rejected(t, p, err)
}

func TestPlanAndRevisionBoundary(t *testing.T) {
	l, g, _ := config()
	key := strings.Repeat("Z", 46) + "-_"
	l.Policy = Policy{key: l.Policy["fixture_1"]}
	x, err := l.Create(ctx, "order", "customer", install, key, false)
	if err != nil {
		t.Fatal(err)
	}
	g.snapshot = Snapshot{x.Order, maxRevision, "active", "none", until}
	p := state(t, l, maxRevision)
	at, _ := utc("2031-05-01T00:00:00Z")
	if !p.ActiveAt(at) {
		t.Fatal("valid boundary rejected")
	}
	p.Revision++
	if p.ActiveAt(at) {
		t.Fatal("unsafe integer handed to offline client")
	}
}
