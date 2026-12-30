# Public scheduled classes

`/data/public-scheduled-checkout.json` is the common public inventory for Upcoming Classes and preparing dated Google Posts. It is built from the existing canonical operational scheduling snapshot, projecting only future public scheduled/active classes and public display fields. Private, canceled and uncreated open-time offers are not published.

- `online_checkout`: an exact read-only 1-2-3 form accepted the session, positive price and remaining capacity. The row carries a native checkout URL and verified remaining seat count.
- `scheduled_only` / `closed`: already scheduled public class with no currently verified payment route, or closed registration. No checkout URL or number of open seats is claimed.
- Consumers reject expired snapshots. Google Post preparation should use only `online_checkout` rows with fresh exact checkout verification and must not publish rows with null URLs as bookable. No Google posts or settings are updated by the publisher.

The inventory is independent from dynamic-offer checkout coverage. The scheduled refresh fails before writing a replacement when its canonical source is stale, malformed, or unavailable.

The Feb. 15 Earl Jackson Pool pair uses its existing first-party event routes: `free_registration` points to `/pool#register`; `event_registration` points to `/poolbls#register`. They are emitted only for the exact public, registration-open canonical event entries. The pages enforce a shared capacity of 30; neither listing claims standalone seat inventory. Use each exact route in its own Google Post only after fresh event availability and owner publication approval.
