# What the availability refresh does

**Refresh admin availability** pulls current registrations, occupied times and calendar blocks. It rebuilds and validates the class-time choices, class finder, session pages, sitemap, admin dashboard and iCal feed from that information before committing new files. It does **not** take payments, create registrations or change anyone's existing seat.

| What you see | How serious | What to check |
| --- | --- | --- |
| One scheduled `refresh` run fails before publishing | Watch the next run. The failed run did not publish new offers; the last committed snapshot may carry an outdated view until the next successful run, or lose options as its freshness window expires. | Open the failed run, find the first red step, then check the next scheduled run and the affected public course pages. |
| Repeated `refresh` failures, expired availability, or a public course page showing missing or clearly wrong times | Urgent. Customers may stop seeing real options or may see old ones. Treat the public symptom as urgent even if Actions is green. | Check when the last update reached the public site; verify a known open class and its actual booking or request action. Do not bypass the source or freshness checks. |
| Output validation fails | The worker deliberately held back a snapshot it could not validate. | Read the validation error and check the public schedule for freshness. Do not publish the rejected files by hand. |
| Commit/push step fails | Rebuilding alone is not publication. | Check the commit/push error, then confirm a newer snapshot actually made it to the public site. Do not force-push. |
| `v2-release-probe` fails when explicitly requested | Blocks confidence in a proposed release; the probe is read-only and does not publish. | Check the first failing step and the proof artifact if present. A skipped probe on a normal scheduled run is expected. |

A successful refresh means the job passed its checks; it may have found nothing to commit. A new file on `main` still doesn't prove the live site has picked it up. Verify the customer page separately before declaring an incident resolved.

## Example from December 9

[Run 48343586039](https://github.com/Brian910cpr/910cpr-class-landers/actions/runs/48343586039) stopped at **Fetch current canonical registration demand** after an HTTP 500. The publishing step was skipped. That tells us the run didn't publish a new snapshot, not that the site went down or anybody lost a booking. New schedule files appeared on `main` at about 11:06 a.m. Eastern; live customer visibility at that moment was not separately verified.
