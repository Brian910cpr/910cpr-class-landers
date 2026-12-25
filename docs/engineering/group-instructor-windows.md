# Group Training instructor openings

Exact two-hour example: a 2 p.m. Eastern start requires a continuous,
conflict-free 1–5 p.m. window for one qualified instructor. The public card
shows 2 p.m., not the buffer. Longer programs need their full class duration
plus an hour on either side. Shorter ones retain the four-hour minimum.

Keep the existing on-site and ADR rules private. Check the actual course,
instructor qualification and eligibility, on-site rules (including any longer
lead-in), group capacity, current instructor availability and complete
canonical commitments (including holds) before constructing candidates. A
manual group request can still describe times in the notes. It is not a
reservation and is not evidence of availability.

The pure private producer in scripts/build_group_instructor_windows.py expects
verified candidates, not browser input. Each candidate carries the exact course
or program name the request form sets, duration, proposed start, capacity, one
qualified instructor, that instructor's fresh bounded coverage, and complete
normalized busy intervals relevant to the candidate. The caller must explicitly
establish all five eligibility/completeness gates. A publisher can pass this
data to public_instructor_windows and publish only its returned artifact to
/data/group-instructor-windows.json. Never copy the private input file, event
names, instructor identity or customer data into the web artifact. A stale or
missing file disables dates, without disabling the ordinary group request.

Before deployment, connect this producer to the canonical calendar and demand
observer, verify an approved group course/duration/location/capacity mapping
from the business data, exercise an actual eligible four-hour window and verify
that one real conflict withdraws it. Keep the request-only version in production
until that end-to-end readback succeeds. The existing standalone BLS quote
uses a separate three-hour feed contract and is not changed by this draft.

## Owner-specified group profiles

The private catalog is `data/config/group_scheduling_profiles.json`. It records
the group duration, up to 15 participants at the customer's facility (existing
mobile classroom limit: 8), and the existing quote route as pricing authority.
It does not duplicate prices or use the individual course duration. BLS is
150 minutes, Heartsaver 180, ACLS and PALS 240 each, and Family & Friends 90.
At 2 p.m. that requires, respectively, 1–5:30, 1–6, 1–7, and 1–5 Eastern
(the four-hour minimum remains for Family & Friends). Advanced groups require
Amy-approved time as well as appropriate qualifications. All group openings are
still requests until confirmed. The existing live calculator and standalone BLS
quote are unchanged; >15 keeps the custom quote/request lane.

The deployment proof must bind each candidate to the exact operational course
and group profile. Family & Friends is non-certifying: use an exact operational
native group program mapping, never an unverified imported certificate course.
The client rechecks program, setting, duration, capacity and feed freshness.

## Private source join (draft; no live reader or publisher)

Run `python -m scripts.project_group_availability <trusted-time>` with one
private JSON document on stdin. Do not store that document under `docs/`.
The normalized input is keyed by exact internal instructor identity:

- `proposals`: approved candidate program, group profile key, setting, instructor,
  and exact ISO UTC start. A proposal is not authorization or occupancy evidence.
- `eligibility`: one exact instructor/profile/setting record with explicit
  qualification, an authorized availability source, and the exact canonical
  course or native non-certifying program key.
- `onsite_plans`: one exact instructor/profile/setting/start record with
  site/policy clearance, actual staffed capacity, and any stricter lead/cleanup.
- `sources`: one calendar, one canonical commitment, and one hold record per
  instructor, each with a complete interval list. Any unresolved applicable
  commitment must block its range or make the source incomplete.

Each eligibility, onsite, and source row requires `state: "complete"`,
`observed_at`, `valid_until`, `start`, and `end`; the last two bound the
exact scope read. Readers must independently verify identity, permissions,
overlapping intervals, pagination, and freshness. The projection fails closed
on stale, incomplete, ambiguous, different-instructor, or overlapping evidence.
Separate reads shorten the public lease to the oldest/earliest proof. The output
is the existing request-only feed schema and omits private identities and
source metadata. No arbitrary write path or credentials are introduced.

Next gate: connect verified private readers for each input and a scoped
publication destination, then prove a real eligible start is withdrawn by a
canonical conflicting hold. The current suite is isolated; leave production on
the existing request form until that proof succeeds.
