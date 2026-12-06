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
