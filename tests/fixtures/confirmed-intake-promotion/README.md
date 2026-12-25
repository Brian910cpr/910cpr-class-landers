# Confirmed intake: separate placement from public visibility

This is an isolated contract, not a deployed change. The existing intake first
reserves a student's place when the minimum booking fields are verified; the
rest of the record may still need reconciliation. Keep that customer commitment
intact. Don't globally change its write-time visibility defaults.

After confirmed placement, a private server can review the exact current
canonical and workspace identity plus separately sourced privacy, instructor,
room, collision and available-seat evidence. Regular classes at an
organization-owned training location can then be requestable while still
seated and not full. A sponsored participant alone does not make an ordinary
class private. Explicitly private or onsite classes are not promoted.

Only wire a transactional adapter that rereads the exact class and locks the
same revision before any visibility change. Keep public request and live
checkout eligibility separate. A successful request is not a confirmation or
payment. Only explicitly selected public information belongs in output; do not
publish notes, proof, student data, contact details or private calendar
intervals. This fixture does not alter intake, any customer or existing route.

The write adapter must compare the exact roster count, capacity, class start and
schedule/authority revision, not just the class row timestamp. Some enrollment
writers do not mutate the class row. If any of these proofs no longer match,
abort rather than opening the date. The paid registration flag stays closed;
an independent email-request grant accompanies the visibility change.
