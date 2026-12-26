# Public scheduled checkout inventory

`/data/public-scheduled-checkout.json` is the common, public feed for the Upcoming Classes page and for preparing date-specific Google Posts. It contains future scheduled sessions that passed an exact native checkout and open-seat readback. It does not contain dynamic open-time alternatives, email-only requests, student data, or instructor records.

Rows use Eastern dates and times and carry a canonical checkout link. Consumers must reject expired snapshots, distinguish partial coverage from a complete empty result, and recheck the exact link and capacity before publishing a Google Post. The availability refresh builds the file from the public selector feed and verifies through the existing read-only checkout form. No Google settings or posts are changed by publishing this file.
