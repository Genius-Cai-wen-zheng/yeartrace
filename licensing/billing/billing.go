// Package billing is a merchant-side contract. It contains no gateway, listener,
// credentials, product defaults, receipt signing logic or production database.
// The merchant must authenticate callers and enforce ownership before invoking
// these methods. Never bind Order, Record or VerifiedEvent from client JSON.
package billing

import (
	"context"
	"errors"
	"net/http"
	"regexp"
	"time"
)

// JSON handoff to the offline verifier requires a positive safe integer.
const maxRevision = 1<<53 - 1

var (
	ErrInvalid  = errors.New("billing: invalid order or request")
	ErrConflict = errors.New("billing: inconsistent transaction or state")
	ErrPending  = errors.New("billing: no confirmed provider state yet")

	code = regexp.MustCompile("^YT1-[0-9A-F]{32}$")
	plan = regexp.MustCompile("^[A-Za-z0-9_-]{1,48}$")
	ref  = regexp.MustCompile("^[A-Za-z0-9_.:-]{1,128}$")
	ccy  = regexp.MustCompile("^[A-Z]{3}$")
)

// Policy is an immutable merchant catalog indexed by plan. The zero value
// offers nothing. SKU must identify a specific gateway product and cycle.
// A new price or cycle requires a new SKU. Minor is per settled charge, in
// the currency's smallest unit. Never use floats or prices from a client.
type Policy map[string]Offer

type Offer struct {
	SKU, Currency, Access string
	Minor                 int64
	AllowRenewal          bool
}

// Order is frozen before the first gateway call. Customer must be a verified
// gateway customer ID. ID is a merchant-generated unique idempotency key.
// The local install identifier is intentionally absent from gateway requests.
type Order struct {
	ID, Merchant, Customer, Plan string
	SKU, Currency, Access        string
	Minor                        int64
	Automatic                    bool
}

func (o Order) valid() bool {
	return ref.MatchString(o.ID) && ref.MatchString(o.Merchant) && ref.MatchString(o.Customer) &&
		plan.MatchString(o.Plan) && ref.MatchString(o.SKU) && ccy.MatchString(o.Currency) && o.Minor > 0 &&
		(o.Access == "term" || o.Access == "perpetual" && !o.Automatic)
}

// Snapshot is a full settled state, not a delta. Sequence must be a trustworthy,
// strictly increasing, positive order version across webhook and query paths.
// Arrival times are not versions. Use the gateway-confirmed paid-through UTC
// boundary, never add months locally. Pending or failed invoices confer no
// access. Revocation is terminal and must reflect a confirmed reversal.
type Snapshot struct {
	Order
	Sequence                   int64
	State, Renewal, ValidUntil string
}

type VerifiedEvent struct {
	ID string
	Snapshot
}

type Checkout struct {
	Order
	Reference string // opaque gateway handle, never interpreted as a URL here
}

// Provider must authenticate all responses and bind actual merchant, customer,
// charge amount, currency, cycle and SKU to the result. Do not echo requested
// values into these fields. Query returns ErrPending before confirmed settlement.
// Create uses Order.ID for idempotency. CancelAtPeriodEnd must be idempotent,
// preserve the current paid period and never initiate a charge.
// VerifyWebhook must verify the exact raw body and signed headers with the
// official gateway implementation, enforce freshness, and reject unsupported
// event types before returning a normalized event. A client flag is not proof.
type Provider interface {
	Create(context.Context, Order) (Checkout, error)
	Query(context.Context, Order) (Snapshot, error)
	CancelAtPeriodEnd(context.Context, Order) error
	VerifyWebhook(context.Context, http.Header, []byte) (VerifiedEvent, error)
}

// Record is a single lifetime entitlement stream for an installation.
// Rebinding or replacing orders needs a separate merchant migration.
type Record struct {
	Order
	Install string
	Current Snapshot
	Seen    map[string]Snapshot // provider event IDs scoped to this order
}

// Store must run fn atomically and serializably with a fresh zero record for a
// new id. Commit only on nil. Enforce unique order IDs and unique installations,
// persist event IDs together with the projection source, roll back map edits
// on failure and retain revocations. No network I/O occurs inside fn.
type Store interface {
	Transact(ctx context.Context, orderID string, fn func(*Record) error) error
}

type Ledger struct {
	Merchant string
	Policy   Policy
	Provider Provider
	Store    Store
}

// Projection is the issuer handoff, not a bearer credential. Issue once per
// installation and revision. Before signing active access call ActiveAt with
// the issuer's trusted clock. Expired entries remain available for accounting.
type Projection struct {
	Install    string `json:"install"`
	Plan       string `json:"plan"`
	Access     string `json:"access"`
	ValidUntil string `json:"valid_until"`
	Renewal    string `json:"renewal"`
	Revision   int64  `json:"revision"`
	State      string `json:"state"`
}

func (s Snapshot) project(install string) Projection {
	return Projection{install, s.Plan, s.Access, s.ValidUntil, s.Renewal, s.Sequence, s.State}
}

func utc(value string) (time.Time, bool) {
	t, err := time.Parse(time.RFC3339, value)
	return t, err == nil && t.Year() >= 1 && t.UTC().Format(time.RFC3339) == value
}

// ActiveAt checks an already trusted projection. Expiry is exclusive. Clock
// passage alone never manufactures a new version or overwrites a revocation.
func (p Projection) ActiveAt(now time.Time) bool {
	if now.IsZero() || p.Revision <= 0 || p.Revision > maxRevision ||
		p.State != "active" || !code.MatchString(p.Install) || !plan.MatchString(p.Plan) {
		return false
	}
	if p.Access == "perpetual" {
		return p.Renewal == "none" && p.ValidUntil == ""
	}
	end, ok := utc(p.ValidUntil)
	return p.Access == "term" && ok && now.Before(end) &&
		(p.Renewal == "none" || p.Renewal == "automatic" || p.Renewal == "cancelled")
}

func (s Snapshot) valid() bool {
	if !s.Order.valid() || s.Sequence <= 0 || s.Sequence > maxRevision ||
		s.State != "active" && s.State != "revoked" {
		return false
	}
	if s.Access == "perpetual" {
		return s.Renewal == "none" && s.ValidUntil == ""
	}
	_, ok := utc(s.ValidUntil)
	if !ok || s.State == "revoked" && s.Renewal == "automatic" {
		return false
	}
	if s.Automatic {
		return s.Renewal == "automatic" || s.Renewal == "cancelled"
	}
	return s.Renewal == "none"
}

func (l Ledger) ready() bool {
	return l.Store != nil && l.Provider != nil && ref.MatchString(l.Merchant)
}

// Create takes the plan key from the merchant's authenticated checkout flow.
// automatic may be true only after explicit customer opt-in. A retry after a
// timeout must use the same ID. No access is issued by this operation.
func (l Ledger) Create(ctx context.Context, id, customer, install, key string, automatic bool) (Checkout, error) {
	a, ok := l.Policy[key]
	o := Order{id, l.Merchant, customer, key, a.SKU, a.Currency, a.Access, a.Minor, automatic}
	if !l.ready() || !ok || !code.MatchString(install) || !o.valid() ||
		automatic && !a.AllowRenewal || a.Access == "perpetual" && a.AllowRenewal {
		return Checkout{}, ErrInvalid
	}
	err := l.Store.Transact(ctx, id, func(r *Record) error {
		if r.ID == "" {
			*r = Record{Order: o, Install: install}
		}
		if r.Order != o || r.Install != install || r.Current.Sequence != 0 {
			return ErrConflict
		}
		return nil
	})
	if err != nil {
		return Checkout{}, err
	}
	out, err := l.Provider.Create(ctx, o)
	if err != nil {
		return Checkout{}, err
	}
	if out.Order != o || !ref.MatchString(out.Reference) {
		return Checkout{}, ErrConflict
	}
	return out, nil
}

func (l Ledger) read(ctx context.Context, id, customer string) (Record, error) {
	var out Record
	if !l.ready() || !ref.MatchString(id) || !ref.MatchString(customer) {
		return out, ErrInvalid
	}
	err := l.Store.Transact(ctx, id, func(r *Record) error {
		if r.ID != id || r.Customer != customer || r.Merchant != l.Merchant || !r.Order.valid() ||
			!code.MatchString(r.Install) || (r.Current != (Snapshot{}) && (r.Current.Order != r.Order || !r.Current.valid())) {
			return ErrInvalid
		}
		out = Record{Order: r.Order, Install: r.Install, Current: r.Current}
		return nil
	})
	return out, err
}

// Query reconciles using an authenticated provider lookup. Removal of an offer
// from the current catalog cannot change historical amounts or block refunds.
func (l Ledger) Query(ctx context.Context, id, customer string) (Projection, error) {
	r, err := l.read(ctx, id, customer)
	if err != nil {
		return Projection{}, err
	}
	return l.reconcile(ctx, r, nil)
}

func (l Ledger) CancelAtPeriodEnd(ctx context.Context, id, customer string) (Projection, error) {
	r, err := l.read(ctx, id, customer)
	if err != nil {
		return Projection{}, err
	}
	if !r.Automatic || r.Current.State != "active" {
		return Projection{}, ErrInvalid
	}
	if r.Current.Renewal == "cancelled" {
		return r.Current.project(r.Install), nil
	}
	if err = l.Provider.CancelAtPeriodEnd(ctx, r.Order); err != nil {
		return Projection{}, err
	}
	out, err := l.reconcile(ctx, r, nil)
	if err == nil && out.Renewal == "automatic" {
		return Projection{}, ErrPending
	}
	return out, err
}

// Webhook never accepts a decoded event from callers. A verified notification
// is still only a signal: a second, authenticated gateway lookup controls the
// entitlement. On any error no projection may be signed or published.
func (l Ledger) Webhook(ctx context.Context, headers http.Header, raw []byte) (Projection, error) {
	if !l.ready() || len(raw) == 0 || len(raw) > 1<<20 {
		return Projection{}, ErrInvalid
	}
	e, err := l.Provider.VerifyWebhook(ctx, headers, raw)
	if err != nil {
		return Projection{}, err
	}
	if !ref.MatchString(e.ID) || !e.Snapshot.valid() || e.Merchant != l.Merchant {
		return Projection{}, ErrInvalid
	}
	r, err := l.read(ctx, e.Order.ID, e.Customer)
	if err != nil {
		return Projection{}, err
	}
	if r.Order != e.Order {
		return Projection{}, ErrConflict
	}
	return l.reconcile(ctx, r, &e)
}

// Progress is compared using provider versions, even when delivery is out of
// order. Cancelling renewal never shortens the already purchased interval.
func consistent(older, newer Snapshot) bool {
	if older.Sequence == 0 {
		return true
	}
	if older.Sequence == newer.Sequence {
		return older == newer
	}
	if older.Sequence > newer.Sequence {
		older, newer = newer, older
	}
	if older.State == "revoked" {
		return newer.State == "revoked"
	}
	if newer.State == "revoked" || older.Access == "perpetual" {
		return true
	}
	before, _ := utc(older.ValidUntil)
	after, _ := utc(newer.ValidUntil)
	if older.Renewal == "cancelled" {
		return newer.Renewal == "cancelled" && after.Equal(before)
	}
	return !after.Before(before)
}

func (l Ledger) reconcile(ctx context.Context, saved Record, event *VerifiedEvent) (Projection, error) {
	s, err := l.Provider.Query(ctx, saved.Order)
	if err != nil {
		return Projection{}, err
	}
	if !s.valid() || s.Order != saved.Order {
		return Projection{}, ErrConflict
	}
	if event != nil {
		if event.Sequence > s.Sequence {
			return Projection{}, ErrPending
		}
		if !consistent(event.Snapshot, s) {
			return Projection{}, ErrConflict
		}
	}
	var out Projection
	err = l.Store.Transact(ctx, saved.ID, func(r *Record) error {
		if r.Order != saved.Order || r.Install != saved.Install {
			return ErrConflict
		}
		if event != nil {
			if prior, ok := r.Seen[event.ID]; ok && prior != event.Snapshot {
				return ErrConflict
			}
			if r.Seen == nil {
				r.Seen = make(map[string]Snapshot)
			}
			r.Seen[event.ID] = event.Snapshot
		}
		if !consistent(r.Current, s) || (event != nil && !consistent(r.Current, event.Snapshot)) {
			return ErrConflict
		}
		if s.Sequence > r.Current.Sequence {
			r.Current = s
		}
		out = r.Current.project(r.Install)
		return nil
	})
	if err != nil {
		return Projection{}, err
	}
	return out, nil
}
