from copy import deepcopy
from datetime import datetime, timezone
from unittest import TestCase
from scripts.public_seated_request_feed import add_seated_requests, same_run_binding
from tests.test_public_seated_request_envelope import fixture


class SeatedRequestFeedTest(TestCase):
    now = datetime(2031,1,2,17,29,tzinfo=timezone.utc)
    page = "/bls.html"
    course = {"123":{"page":page,"family":"BLS","name":"Synthetic BLS"}}
    venue = {"fixture-location":"Wilmington; Shipyard Blvd"}

    def baseline(self):
        paid = {"courseId":"321","date":"2031-01-02","startTime":"15:45","durationMinutes":60,
                "availabilityBlockId":"seated:555","location":"Wilmington; Shipyard Blvd",
                "registrationUrl":"https://example.test/register"}
        return {"publicPage":"docs"+self.page,"generatedAt":"2031-01-02T17:25:00Z","validUntil":"2031-01-02T17:35:00Z",
                "dates":[{"date":paid["date"],"startTimes":[{"startTime":paid["startTime"],"courses":[paid]}]}],
                "offers":[paid],"liveAvailabilityGuard":{"enabled":True,"renderedDates":[paid["date"]],
                                                           "sourceBlocksUsed":[paid["availabilityBlockId"]]}}

    def apply(self, base, closures, demand=None):
        demand = fixture() if demand is None else demand
        binding = same_run_binding(base, demand, self.page, self.course, self.venue, closures)
        return add_seated_requests(base,demand,self.now,self.page,self.course,self.venue,closures,binding=binding)

    def test_adds_request_without_disturbing_paid_path_or_expiry(self):
        base=self.baseline()
        saved=deepcopy(base)
        out=self.apply(base,[])
        offers=out["dates"][0]["startTimes"]
        self.assertEqual([s["startTime"] for s in offers],["13:00","15:45"])
        self.assertNotIn("registrationUrl",offers[0]["courses"][0])
        self.assertEqual(offers[1]["courses"][0]["registrationUrl"],saved["offers"][0]["registrationUrl"])
        self.assertEqual(out["validUntil"],"2031-01-02T17:35:00+00:00")
        self.assertEqual(base,saved)

    def test_setup_closure_excludes_request_not_unrelated_paid(self):
        base=self.baseline()
        out=self.apply(base,[{"startsAt":"2031-01-02T17:51:00Z","endsAt":"2031-01-02T17:55:00Z","reason":"private note"}])
        self.assertEqual([s["startTime"] for s in out["dates"][0]["startTimes"]],["15:45"])
        self.assertNotIn("reason",out["registrationClosures"][0])

    def test_refuses_wrong_generation_or_unknown_closure(self):
        self.assertIsNone(self.apply(self.baseline(),None))
        payload=fixture();payload["generated_at"]="2031-01-02T17:28:00Z"
        self.assertIsNone(self.apply(self.baseline(),[],payload))

    def test_fresh_demand_does_not_republish_expired_baseline(self):
        for expiry in ("2031-01-02T17:28:59Z", "2031-01-02T17:29:00Z"):
            with self.subTest(expiry=expiry):
                baseline = self.baseline()
                baseline["validUntil"] = expiry
                self.assertIsNone(self.apply(baseline, []))

    def test_private_job_can_bind_two_real_source_clocks(self):
        base, payload = self.baseline(), fixture()
        base["generatedAt"] = "2031-01-02T17:27:00Z"
        base["validUntil"] = "2031-01-02T17:42:00Z"
        def apply(binding):
            return add_seated_requests(base, payload, self.now, self.page, self.course, self.venue, [], binding=binding)

        self.assertIsNone(apply(None))
        binding = same_run_binding(base, payload, self.page, self.course, self.venue, [])
        merged = apply(binding)
        self.assertEqual(merged["validUntil"], "2031-01-02T17:40:00+00:00")
        self.assertIn("13:00", [r["startTime"] for r in merged["dates"][0]["startTimes"]])
        self.assertIsNone(apply("é" * 64))
        self.assertIsNone(apply("0" * 64))
        changed_closure = [{"startsAt": "2031-01-03T18:21:00Z", "endsAt": "2031-01-03T19:00:00Z"}]
        self.assertIsNone(add_seated_requests(base, payload, self.now, self.page, self.course, self.venue,
                                            changed_closure, binding=binding))
        base["generatedAt"] = "2031-01-02T17:24:00Z"
        self.assertIsNone(apply(same_run_binding(base, payload, self.page, self.course, self.venue, [])))


    def test_expiring_request_does_not_affect_existing_paid_seat(self):
        base=self.baseline()
        future=datetime(2031,1,2,17,30,tzinfo=timezone.utc)
        payload=fixture()
        out=add_seated_requests(base,payload,future,self.page,self.course,self.venue,[],binding=same_run_binding(base,payload,self.page,self.course,self.venue,[]))
        self.assertEqual(out["offers"],base["offers"])

    def test_request_expiry_never_outlives_exact_class_start(self):
        payload = fixture()
        row = payload["sessions"][0]
        timing = {"start_at": "2031-01-02T17:29:30Z",
                  "end_at": "2031-01-02T19:29:30Z",
                  "consumption_start_at": "2031-01-02T17:20:00Z",
                  "consumption_end_at": "2031-01-02T19:59:30Z"}
        # The selector only accepts minute-aligned starts. A class starting
        # at 17:29 is still in the future at the earlier observation.
        timing = {k: v.replace(":30Z", ":00Z") for k, v in timing.items()}
        row.update(timing)
        row["seated_request"].update(timing)
        self.now = datetime(2031, 1, 2, 17, 28, tzinfo=timezone.utc)
        out = self.apply(self.baseline(), [], payload)
        request, = [r for r in out["offers"] if r.get("seatedRequestProof")]
        self.assertEqual(request["requestProofValidUntil"], "2031-01-02T17:29:00+00:00")

    def test_refuses_derived_baseline_in_either_representation(self):
        base = self.baseline()
        derived = self.apply(base, [])
        self.assertIsNone(self.apply(derived, []))
        payload = fixture()
        payload["sessions"][0].pop("seated_request")
        for representation in ("offers", "dates"):
            tainted = deepcopy(base)
            row = dict(base["offers"][0], seatedRequestProof="seated-request-only.v1",
                       requestProofValidUntil="2031-01-02T17:26:00Z")
            if representation == "offers":
                tainted["offers"] = [row]
            else:
                tainted["dates"][0]["startTimes"][0]["courses"] = [row]
            self.assertIsNone(self.apply(tainted, [], payload))

    def test_exact_seated_supersedes_only_an_unlinked_dynamic_choice(self):
        base=self.baseline()
        possible={"courseId":"123","date":"2031-01-02","startTime":"13:00","durationMinutes":60,
                  "availabilityBlockId":"possible-1","location":":: Wilmington; Shipyard Blvd",
                  "offerType":"dynamic_appointment"}
        base["offers"].append(possible)
        base["dates"][0]["startTimes"].append({"startTime":"13:00","courses":[possible]})
        base["liveAvailabilityGuard"]["sourceBlocksUsed"].append("possible-1")
        out=self.apply(base,[])
        self.assertEqual(out["dates"][0]["startTimes"][0]["courses"][0]["offerType"],"seated_class")
        self.assertNotIn("possible-1",out["liveAvailabilityGuard"]["sourceBlocksUsed"])
        self.assertEqual(len(out["offers"]),2)
        possible["registrationUrl"]="https://example.test/native"
        safe=self.apply(base,[])
        self.assertEqual(safe["dates"][0]["startTimes"][0]["courses"][0],possible)
        self.assertEqual(len(safe["offers"]),2)

    def test_equal_clocks_still_require_policy_bound_evidence(self):
        base, payload = self.baseline(), fixture()
        binding = same_run_binding(base, payload, self.page, self.course, self.venue, [])
        self.assertIsNone(add_seated_requests(base,payload,self.now,self.page,self.course,self.venue,[]))
        self.assertIsNotNone(add_seated_requests(base,payload,self.now,self.page,self.course,self.venue,[],binding=binding))
        changed_course = deepcopy(self.course)
        changed_course["123"]["name"] = "Other label"
        changed_venue = {"fixture-location":":: Wilmington; Shipyard Blvd"}
        for courses, venues in ((changed_course,self.venue),(self.course,changed_venue)):
            with self.subTest(courses=courses,venues=venues):
                self.assertIsNone(add_seated_requests(base,payload,self.now,self.page,courses,venues,[],binding=binding))


    def test_seated_suppresses_only_same_venue_unlinked_competing_starts(self):
        base = self.baseline()
        sibling = {"courseId":"123", "date":"2031-01-02", "startTime":"13:30",
                   "durationMinutes":60, "offerType":"dynamic_appointment",
                   "availabilityBlockId":"same-venue", "location":":: Wilmington; Shipyard Blvd",
                   "occupiedFrom":"2031-01-02T18:30:00Z", "occupiedUntil":"2031-01-02T19:30:00Z"}
        other = dict(sibling, location="Other venue", availabilityBlockId="other-venue")
        direct = dict(sibling, registrationUrl="https://example.test/existing", availabilityBlockId="native")
        choices = [sibling, other, direct]
        base["offers"].extend(choices)
        base["dates"][0]["startTimes"].append({"startTime":"13:30", "courses":choices})
        base["liveAvailabilityGuard"]["sourceBlocksUsed"].extend(row["availabilityBlockId"] for row in choices)
        out = self.apply(base, [])
        self.assertEqual({r["availabilityBlockId"] for r in out["offers"] if r["startTime"] == "13:30"},
                         {"other-venue", "native"})
        self.assertNotIn("same-venue", out["liveAvailabilityGuard"]["sourceBlocksUsed"])
        times = {slot["startTime"]:slot["courses"] for slot in out["dates"][0]["startTimes"]}
        self.assertEqual({r["availabilityBlockId"] for r in times["13:30"]}, {"other-venue", "native"})
        self.assertEqual(times["13:00"][0]["offerType"], "seated_class")
        closed = self.apply(base, [{"startsAt":"2031-01-02T17:51:00Z", "endsAt":"2031-01-02T17:55:00Z"}])
        self.assertIn("same-venue", {r["availabilityBlockId"] for r in closed["offers"]})

    def test_counts_match_final_seated_feed_after_sibling_prune(self):
        base = self.baseline()
        sibling = {"courseId": "123", "date": "2031-01-02", "startTime": "14:00",
                   "durationMinutes": 60, "offerType": "dynamic_appointment",
                   "availabilityBlockId": "unlinked-at-same-site",
                   "location": ":: Wilmington; Shipyard Blvd"}
        base["offers"].append(sibling)
        base["dates"][0]["startTimes"].append({"startTime": "14:00", "courses": [sibling]})
        base["liveAvailabilityGuard"]["sourceBlocksUsed"].append(sibling["availabilityBlockId"])
        base["counts"] = {"unrelated": 9}
        out = self.apply(base, [])
        self.assertEqual([slot["startTime"] for slot in out["dates"][0]["startTimes"]],
                         ["13:00", "15:45"])
        self.assertEqual(len(out["offers"]), 2)
        self.assertEqual(out["counts"], {"unrelated": 9, "publicSelectableDateCount": 1,
                                        "publicSelectableStartTimeCount": 2,
                                        "publicSelectableOfferCount": 2})

    def test_legacy_urls_do_not_keep_extra_renewal_starts_when_seated(self):
        base, demand = self.baseline(), fixture()
        day = "2031-01-03"
        course_id = "359474"
        courses = {course_id: {"page": self.page, "family": "BLS", "name": "BLS Renewal"}}
        row = demand["sessions"][0]
        timing = {"start_at": day + "T13:30:00Z", "end_at": day + "T15:30:00Z",
                  "consumption_start_at": day + "T13:30:00Z", "consumption_end_at": day + "T15:30:00Z"}
        row.update(timing, external_course_id=None, public_request_course_id=course_id)
        row["seated_request"].update(timing, course_id=course_id, available_seats=11)

        def legacy(start, block):
            url = "https://coastalcprtraining.enrollware.com/enroll?appointmentDayId=42&courseId=" + course_id
            return {"courseId": course_id, "date": day, "startTime": start,
                    "durationMinutes": 120, "offerType": "dynamic_appointment",
                    "location": "Wilmington; Shipyard Blvd", "availabilityBlockId": block,
                    "registrationUrl": url, "appointmentUrl": url}

        unrelated = dict(legacy("13:00", "initial"), courseId="209806")
        morning = legacy("06:00", "extra-morning")
        exact = legacy("08:30", "old-exact")
        afternoon = legacy("13:00", "extra-afternoon")
        native = dict(legacy("14:30", "native"), registrationUrl="https://example.test/register")
        unknown = dict(legacy("15:00", "unknown"), appointmentUrl="https://other.enrollware.com/enroll")
        status_only = dict(legacy("15:30", "bookable"), onlineBookable=True)
        rows = [morning, exact, afternoon, unrelated, native, unknown, status_only]
        slots = {}
        for item in rows:
            slots.setdefault(item["startTime"], []).append(item)
        base["dates"].append({"date": day, "startTimes":
                              [{"startTime": time, "courses": items} for time, items in slots.items()]})
        base["offers"].extend(rows)
        base["liveAvailabilityGuard"]["sourceBlocksUsed"].extend(item["availabilityBlockId"] for item in rows)
        base["liveAvailabilityGuard"]["renderedDates"].append(day)

        def apply(data):
            binding = same_run_binding(base, data, self.page, courses, self.venue, [])
            return add_seated_requests(base, data, self.now, self.page, courses, self.venue, [], binding=binding)

        out = apply(demand)
        choices = [item for item in out["offers"] if item["date"] == day]
        self.assertEqual({item["availabilityBlockId"] for item in choices if item["offerType"] != "seated_class"},
                         {"initial", "native", "unknown", "bookable"})
        seated, = [item for item in choices if item["offerType"] == "seated_class"]
        self.assertEqual(seated["startTime"], "08:30")
        self.assertNotIn("registrationUrl", seated)
        self.assertEqual(out["counts"]["publicSelectableStartTimeCount"], 6)

        no_proof = deepcopy(demand)
        no_proof["sessions"][0].pop("seated_request")
        self.assertEqual(apply(no_proof)["offers"], base["offers"])

    def test_heartsaver_seated_start_replaces_later_email_option(self):
        """Reproduce the public calendar shape without copying roster data."""
        page = "/heartsaver.html"
        day, course_id = "2026-12-16", "209809"
        courses = {course_id: {"page": page, "family": "HEARTSAVER",
                               "name": "AHA Heartsaver First Aid CPR AED"}}
        observed, checked = "2026-12-11T04:26:00Z", datetime(2026, 12, 11, 4, 30, tzinfo=timezone.utc)
        payload = fixture()
        payload["generated_at"] = observed
        row = payload["sessions"][0]
        times = {"start_at": day + "T15:30:00Z", "end_at": day + "T17:30:00Z",
                 "consumption_start_at": day + "T15:30:00Z",
                 "consumption_end_at": day + "T18:00:00Z"}
        row.update(times, external_course_id=None, public_request_course_id=course_id)
        row["seated_request"].update(times, course_id=course_id, available_seats=11)
        later = {"date": day, "startTime": "13:00", "courseId": course_id,
                 "durationMinutes": 120, "offerType": "dynamic_appointment",
                 "location": "Wilmington; Shipyard Blvd", "availabilityBlockId": "later-request"}
        baseline = {"publicPage": "docs" + page, "generatedAt": observed,
                    "validUntil": "2026-12-11T04:36:00Z",
                    "dates": [{"date": day, "startTimes": [{"startTime": "13:00", "courses": [later]}]}],
                    "offers": [later], "liveAvailabilityGuard": {"enabled": True,
                        "renderedDates": [day], "sourceBlocksUsed": ["later-request"]}}

        def merge(closures):
            binding = same_run_binding(baseline, payload, page, courses, self.venue, closures)
            return add_seated_requests(baseline, payload, checked, page, courses, self.venue,
                                       closures, binding=binding)

        actual = merge([])
        offer, = actual["offers"]
        self.assertEqual([slot["startTime"] for slot in actual["dates"][0]["startTimes"]], ["10:30"])
        self.assertEqual((offer["startTime"], offer["durationMinutes"],
                          offer["schedulerConsumptionMinutes"]), ("10:30", 120, 150))
        self.assertEqual(offer["seatedRequestProof"], "seated-request-only.v1")
        self.assertNotIn("registrationUrl", offer)
        self.assertNotIn("appointmentUrl", offer)
        self.assertNotIn("later-request", actual["liveAvailabilityGuard"]["sourceBlocksUsed"])
        cleanup_closure = [{"startsAt": day + "T17:45:00Z", "endsAt": day + "T18:00:00Z"}]
        self.assertEqual(merge(cleanup_closure)["offers"], [later])

    def test_compact_nested_exact_route_is_preserved(self):
        for extra in ({"registrationUrl": "https://example.test/direct"},
                      {"offerType": "unknown"},
                      {"onlineBookable": True}):
            with self.subTest(extra=extra):
                base = self.baseline()
                del base["offers"]
                possible = {"courseId": "123", "durationMinutes": 60,
                            "availabilityBlockId": "compact-exact",
                            "location": ":: Wilmington; Shipyard Blvd",
                            "offerType": "dynamic_appointment", **extra}
                base["dates"][0]["startTimes"].append(
                    {"startTime": "13:00", "courses": [possible]})
                base["liveAvailabilityGuard"]["sourceBlocksUsed"].append("compact-exact")
                out = self.apply(base, [])
                self.assertNotIn("offers", out)
                self.assertEqual(out["dates"][0]["startTimes"][0]["courses"], [possible])

    def test_compact_nested_unlinked_exact_is_replaced(self):
        base = self.baseline()
        del base["offers"]
        possible = {"courseId": "123", "durationMinutes": 60,
                    "availabilityBlockId": "compact-exact",
                    "location": ":: Wilmington; Shipyard Blvd",
                    "offerType": "dynamic_appointment"}
        base["dates"][0]["startTimes"].append(
            {"startTime": "13:00", "courses": [possible]})
        out = self.apply(base, [])
        self.assertNotIn("offers", out)
        request, = out["dates"][0]["startTimes"][0]["courses"]
        self.assertEqual(request["offerType"], "seated_class")

    def test_contradictory_nested_identity_leaves_baseline_intact(self):
        for extra in ({"date": "2031-01-03"}, {"startTime": "13:30"}):
            base = self.baseline()
            base["dates"][0]["startTimes"][0]["courses"][0].update(extra)
            saved = deepcopy(base)
            self.assertIsNone(self.apply(base, []))
            self.assertEqual(base, saved)

    def test_exact_flat_route_blocks_nested_replacement(self):
        base = self.baseline()
        possible = {"courseId": "123", "date": "2031-01-02",
                    "startTime": "13:00", "durationMinutes": 60,
                    "availabilityBlockId": "same-exact",
                    "location": ":: Wilmington; Shipyard Blvd",
                    "offerType": "dynamic_appointment"}
        base["dates"][0]["startTimes"].append(
            {"startTime": "13:00", "courses": [possible]})
        direct = dict(possible, registrationUrl="https://example.test/direct")
        base["offers"].append(direct)
        out = self.apply(base, [])
        self.assertIn(direct, out["offers"])
        self.assertEqual(out["dates"][0]["startTimes"][0]["courses"], [possible])

    def test_rejects_mismatched_mirror_physical_identity(self):
        for field, different in (("availabilityBlockId", "different-block"),
                                 ("resource", "different-room"),
                                 ("occupiedUntil", "2031-01-02T21:00:00Z")):
            with self.subTest(field=field):
                base = self.baseline()
                row = {"courseId": "123", "date": "2031-01-02", "startTime": "13:00",
                       "durationMinutes": 60, "availabilityBlockId": "matching",
                       "location": "Wilmington; Shipyard Blvd", "offerType": "dynamic_appointment"}
                base["dates"][0]["startTimes"].append({"startTime": "13:00", "courses": [row]})
                base["offers"].append(dict(row, **{field: different}))
                saved = deepcopy(base)
                self.assertIsNone(self.apply(base, []))
                self.assertEqual(base, saved)

    def test_rejects_extra_flat_mirror(self):
        base = self.baseline()
        base["offers"].append(deepcopy(base["offers"][0]))
        self.assertIsNone(self.apply(base, []))

    def test_sibling_route_preserved_in_both_representations(self):
        for protected_side in ("nested", "flat"):
            with self.subTest(protected_side=protected_side):
                base = self.baseline()
                row = {"courseId": "123", "date": "2031-01-02", "startTime": "13:30",
                       "durationMinutes": 60, "availabilityBlockId": "protected-sibling",
                       "location": "Wilmington; Shipyard Blvd", "offerType": "dynamic_appointment"}
                direct = dict(row, registrationUrl="https://example.test/direct")
                base["dates"][0]["startTimes"].append({"startTime": "13:30",
                    "courses": [direct if protected_side == "nested" else row]})
                base["offers"].append(direct if protected_side == "flat" else row)
                out = self.apply(base, [])
                self.assertIn("protected-sibling", {r["availabilityBlockId"] for r in out["offers"]})
                self.assertIn("protected-sibling", {r["availabilityBlockId"] for d in out["dates"]
                    for s in d["startTimes"] for r in s["courses"]})
                self.assertTrue(any(r.get("seatedRequestProof") for r in out["offers"]))

    def test_rejects_shared_closure_flat_nested_divergence(self):
        base = self.baseline()
        row = {"courseId": "321", "date": "2031-01-02", "startTime": "15:45",
               "durationMinutes": 60, "availabilityBlockId": "longer",
               "location": "Wilmington; Shipyard Blvd", "offerType": "seated_class",
               "registrationUrl": "https://example.test/other",
               "occupiedUntil": "2031-01-02T23:00:00Z"}
        base["dates"][0]["startTimes"][0]["courses"].append(row)
        base["offers"].append(row)
        saved = deepcopy(base)
        self.assertIsNone(self.apply(base, [{"startsAt": "2031-01-02T22:00:00Z",
                                           "endsAt": "2031-01-02T22:15:00Z"}]))
        self.assertEqual(base, saved)
