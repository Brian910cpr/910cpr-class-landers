import copy
import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from scripts.layered_publication_adapter import calculate, publish, project_sources, finalize
from scripts.layered_selector_adapter import aware
from scripts.build_bls_block_schedule_pilot import public_selector_availability_payload, public_layered_landscape, render_html
from scripts.apply_anchor_policy import finalize_selector_payload

ROOT = Path(__file__).resolve().parents[1]


class LayeredPublicationTests(unittest.TestCase):
    def setUp(self):
        self.policy=json.loads((ROOT/'data/config/layered_scheduling_policy.json').read_text())
        self.policy.update(mode='active_local_v2',lead_minutes=0,automatic_travel_buffers=True)
        self.resources=json.loads((ROOT/'data/config/location_resource_map.json').read_text())
        self.page=json.loads((ROOT/'data/config/block_schedule_pages.json').read_text())['pages']['heartsaver']
        self.courses=[dict(course_id=cid,course_family=family,kind=kind,clean_course_name=name,
                          blended_classroom_skills='blended' if kind=='skills' else 'classroom')
            for cid,family,kind,name in [('210549','BLS','skills','AHA HeartCode BLS Skills'),
                ('329495','Heartsaver','skills','Heartsaver Blended Skills'),
                ('209809','Heartsaver','full','Heartsaver Full Classroom'),
                ('359474','BLS','full','BLS Renewal')]]
        self.now=aware('2026-10-05T12:00:00-04:00')
        self.windows=[];self.sources=[];self.coverage=[]
        self.room=self.policy['primary_resource']
        self.window(11)

    def at(self,day,clock): return aware(f'2026-10-{day:02d}T{clock}:00-04:00')

    def window(self,day,start='00:00',end='00:00',name='Brian Ennis',next_day=True):
        row=dict(instructor_name=name,person_id=self.policy['brian_person_id'] if 'Brian' in name else 'other',
            location_name=':: Wilmington; Shipyard Blvd',source_availability_window=f'{name}-{day}-{start}',
            start=self.at(day,start).isoformat(),end=self.at(day+int(next_day),end).isoformat())
        self.windows.append(row)
        self.coverage.append(dict(status='known_complete',instructor=name,location=self.room,
            start=row['start'],end=row['end'],observed_at=self.now.isoformat(),
            valid_until=(self.now+timedelta(minutes=60)).isoformat(),source='explicit_fixture_complete_calendar'))
        return row

    def add(self,day,start,end,cid='210549',name='Brian Ennis',count=None,**extra):
        row=dict(source_event_id=f'fixture-{day}-{start}-{name}',start=self.at(day,start).isoformat(),
            end=self.at(day,end).isoformat(),instructor=name,course_id=cid,resource=self.room,
            location_resolution='location_resource_map',source_file='canonical_class_sessions',
            active_registration_count=count,count_available=count is not None,**extra)
        self.sources.append(row);return row

    def calculation(self):
        return calculate(self.windows,self.sources,self.courses,self.policy,self.resources,self.now,
            lambda w:(w['start'],w['end']),lambda w,c:True,self.coverage,self.policy.get('travel_minutes'))

    def payload(self,seated=()):
        return publish(self.calculation(),self.page,self.courses,self.windows,self.now,
            lambda w,s,c:('fixture-day','fixture-container',f'https://fixture.test/enroll?appointmentDayId=fixture-day&courseId={c}&startTime={s:%H:%M}',None),
            lambda s,c:[],seated)

    def starts(self,cid='209809',day=None):
        return {o['startTime'] for o in self.payload()['offers'] if o['courseId']==cid and (day is None or o['date']==f'2026-10-{day:02d}')}

    def test_known_full_canonical_seat_keeps_occupancy_but_never_join_action(self):
        for count, capacity, full in ((1, 1, True), (12, 12, True), (1, 12, False),
                                      (1, None, False), (1, True, False), (1, "1", False)):
            with self.subTest(count=count, capacity=capacity):
                self.sources.clear()
                source = self.add(11, "09:00", "11:30", cid="209809",
                                  count=count, visibility="public", max_students=capacity,
                                  external_class_id="synthetic-full-alias")
                seat = dict(session_id="synthetic-full-alias", courseId="209809",
                            courseName="Synthetic class", date="2026-10-11", startTime="09:00",
                            offerType="seated_class", instructor="Brian Ennis")
                calc = self.calculation()
                self.assertTrue(any(row["source_event_id"] == source["source_event_id"]
                                    for row in calc["projected_sources"]))
                # Projection may contain several independent windows; all must
                # retain the occupied interval even when no seat can be joined.
                before = copy.deepcopy(calc)
                result = publish(calc, self.page, self.courses, self.windows, self.now,
                                 lambda *args: ("day", "container", "https://example.invalid/request", None),
                                 lambda *args: [], [seat])
                self.assertEqual(before, calc)
                self.assertEqual(any(o["offerType"] == "seated_class" for o in result["offers"]), not full)
                if full:
                    self.assertEqual(result["rejectionReasonCounts"]["known_full_existing_booking_choice_retired"], 1)
                    self.assertNotIn("synthetic-full-alias", json.dumps(public_selector_availability_payload(result)))
                self.assertTrue(all(o["startTime"] != "09:00" for o in result["offers"]
                                    if o["offerType"] == "dynamic_appointment"))

    def test_canonical_capacity_survives_actual_occupancy_producer(self):
        from scripts.block_start_time_selector import build_occupancy
        for count, available, capacity, expected in (
            (1, True, 1, 1), (12, True, 12, 12), (1, True, 12, 12),
            (1, False, 12, None), (None, True, 12, None),
            (True, True, 12, None), (-1, True, 12, None),
            (1, True, True, None), (1, True, "12", None),
            (1, True, 0, None), (1, True, None, None),
        ):
            with self.subTest(count=count, available=available, capacity=capacity):
                raw = dict(session_status="scheduled", canonical_session_id="synthetic-canonical",
                    external_class_id="synthetic-alias", external_course_id="209809",
                    start_at=self.at(11, "09:00").isoformat(),
                    end_at=self.at(11, "11:30").isoformat(),
                    location_name=self.room, lead_instructor_name="Brian Ennis",
                    visibility="public", course_name="Synthetic class",
                    count_available=available, active_registration_count=count,
                    max_students=capacity)
                loaded = dict(canonical_demand={"sessions": [raw]},
                    location_resource_map=self.resources, sessions_current={"sessions": []},
                    schedule_future={"sessions": []}, live_availability_snapshot={})
                self.sources = build_occupancy(loaded, {}, allow_unresolved=True)
                self.assertEqual(1, len(self.sources))
                self.assertEqual(expected, self.sources[0]["max_students"])
                self.assertEqual("synthetic-canonical", self.sources[0]["source_event_id"])
                if expected is None:
                    continue
                seat = dict(session_id="synthetic-alias", courseId="209809",
                    courseName="Synthetic class", date="2026-10-11", startTime="09:00",
                    offerType="seated_class", instructor="Brian Ennis")
                calc = self.calculation()
                self.assertEqual(expected, calc["projected_sources"][0]["max_students"])
                result = self.payload([seat])
                self.assertEqual(count < expected,
                    any(o["offerType"] == "seated_class" for o in result["offers"]))
                self.assertFalse(any(o["startTime"] == "09:00"
                    for o in result["offers"] if o["offerType"] == "dynamic_appointment"))

    def test_explicit_registration_status_denial_survives_occupancy_producer(self):
        from scripts.block_start_time_selector import build_occupancy
        for status, denied in (("open", False), (None, False), ("closed", True),
                               ("full", True), ("unverified", True), (" CLOSED ", True)):
            with self.subTest(status=status):
                raw = dict(session_status="scheduled", canonical_session_id="synthetic-status",
                    external_class_id="synthetic-status-alias", external_course_id="209809",
                    start_at=self.at(11, "09:00").isoformat(),
                    end_at=self.at(11, "11:30").isoformat(), location_name=self.room,
                    lead_instructor_name="Brian Ennis", visibility="public",
                    course_name="Synthetic class", count_available=True,
                    active_registration_count=1, max_students=12, registration_status=status)
                loaded = dict(canonical_demand={"sessions": [raw]},
                    location_resource_map=self.resources, sessions_current={"sessions": []},
                    schedule_future={"sessions": []}, live_availability_snapshot={})
                self.sources = build_occupancy(loaded, {}, allow_unresolved=True)
                self.assertEqual(status, self.sources[0]["registration_status"])
                seat = dict(session_id="synthetic-status-alias", courseId="209809",
                    courseName="Synthetic class", date="2026-10-11", startTime="09:00",
                    offerType="seated_class", instructor="Brian Ennis")
                calc = self.calculation()
                self.assertTrue(calc["reports"])
                self.assertTrue(any(b["kind"] == "paid" for report in calc["reports"]
                                    for b in report["normalized_occupancy"]))
                self.assertEqual(not denied, any(report["seated_offers"] for report in calc["reports"]))
                result = self.payload([seat])
                self.assertEqual(not denied,
                    any(o["offerType"] == "seated_class" for o in result["offers"]))
                self.assertFalse(any(o["startTime"] == "09:00"
                    for o in result["offers"] if o["offerType"] == "dynamic_appointment"))
                if denied:
                    self.assertEqual(1, result["rejectionReasonCounts"]["closed_existing_booking_choice_retired"])
                    self.assertNotIn("synthetic-status-alias",
                        json.dumps(public_selector_availability_payload(result)))

    def test_secondary_exact_identity_cannot_mask_restricted_retained_seat(self):
        for restriction, reason in (
            (dict(visibility="unlisted", max_students=12), "private_occupancy_not_public_anchor"),
            (dict(visibility="public", max_students=1), "known_full_existing_booking_choice_retired"),
            (dict(visibility="public", max_students=12, registration_status="closed"),
             "closed_existing_booking_choice_retired"),
        ):
            for field in ("sourceSessionId", "sourceAvailabilityBlock", "availabilityBlockId"):
                with self.subTest(restriction=restriction, field=field):
                    self.sources.clear()
                    source = self.add(11, "09:00", "11:30", cid="209809", count=1,
                                      external_class_id="restricted-exact-alias", **restriction)
                    seat = dict(session_id="stale-public-alias", courseId="209809",
                                courseName="Synthetic class", date="2026-10-11",
                                startTime="09:00", offerType="seated_class", instructor="Brian Ennis")
                    seat[field] = ({"sessionId": "restricted-exact-alias"}
                                   if field == "sourceAvailabilityBlock" else
                                   "seated:restricted-exact-alias" if field == "availabilityBlockId"
                                   else "restricted-exact-alias")
                    calc = self.calculation()
                    self.assertTrue(any(row["source_event_id"] == source["source_event_id"]
                                        for row in calc["projected_sources"]))
                    result = self.payload([seat])
                    self.assertFalse(any(o["offerType"] == "seated_class" for o in result["offers"]))
                    self.assertEqual(1, result["rejectionReasonCounts"][reason])
                    self.assertNotIn("restricted-exact-alias",
                                     json.dumps(public_selector_availability_payload(result)))

    def test_disputed_legacy_route_withheld_without_changing_source_occupancy(self):
        # Synthetic fixture: explicit public source and a second unresolved
        # occupancy source share a legacy alias. Default-open is not proof.
        from scripts.layered_publication_adapter import disputed_legacy_seated_route
        identity = "synthetic-legacy-alias"
        url = "https://coastalcprtraining.enrollware.com/enroll?id=" + identity
        seat = dict(session_id=identity, availabilityBlockId="seated:" + identity,
                    registrationUrl=url, appointmentUrl=url, offerType="seated_class",
                    date="2026-10-11", startTime="09:00", courseId="209809",
                    courseName="Synthetic class", instructor="Brian Ennis")
        canonical = self.add(11, "09:00", "11:30", cid="209809", count=1,
                             visibility="public", external_class_id=identity)
        self.assertFalse(disputed_legacy_seated_route(seat, [canonical]))
        unknown = dict(canonical, visibility=None, source_file="legacy_projection")
        self.assertTrue(disputed_legacy_seated_route(seat, [canonical, unknown]))
        self.assertTrue(disputed_legacy_seated_route(seat, [unknown]))
        self.assertFalse(disputed_legacy_seated_route(seat, [dict(unknown,
                         source_event_id="other", external_class_id="other")]))
        other = "https://example.invalid/enroll?id=" + identity
        self.assertFalse(disputed_legacy_seated_route(
            dict(seat, registrationUrl=other, appointmentUrl=other), [unknown]))
        calc = self.calculation()
        baseline = copy.deepcopy(calc)
        clean = publish(calc, self.page, self.courses, self.windows, self.now,
                        lambda *args: ("day", "container", "https://example.invalid/request", None),
                        lambda *args: [], [seat])
        self.assertTrue(any(o["offerType"] == "seated_class" for o in clean["offers"]))
        calc["projected_sources"].append(unknown)
        before = copy.deepcopy(calc)
        held = publish(calc, self.page, self.courses, self.windows, self.now,
                       lambda *args: ("day", "container", "https://example.invalid/request", None),
                       lambda *args: [], [seat])
        self.assertEqual(before, calc)
        self.assertEqual(baseline["reports"], calc["reports"])
        self.assertFalse(any(o["offerType"] == "seated_class" for o in held["offers"]))
        self.assertEqual(1, held["rejectionReasonCounts"]["unverified_legacy_seated_route"])
        self.assertIn({"reasons": ["unverified_legacy_seated_route"]},
                      held["rejectedCourseStartTimes"])
        wire = public_selector_availability_payload(held)
        self.assertNotIn(identity, json.dumps(wire))
        self.assertEqual(
            [(o["date"], o["startTime"], o["courseId"]) for o in clean["offers"]
             if o["offerType"] != "seated_class"],
            [(o["date"], o["startTime"], o["courseId"]) for o in held["offers"]
             if o["offerType"] != "seated_class"])

    def test_legacy_seated_wire_ambiguity_and_known_canonical_mismatch(self):
        from scripts.layered_publication_adapter import disputed_legacy_seated_route
        identity = "synthetic-typed-target"
        url = "https://coastalcprtraining.enrollware.com/enroll?id=" + identity
        seat = dict(session_id=identity, availabilityBlockId="seated:" + identity,
                    registrationUrl=url, appointmentUrl=url, offerType="seated_class",
                    date="2026-10-11", startTime="09:00", courseId="209809")
        canonical = self.add(11, "09:00", "11:30", cid="209809", count=1,
                             visibility="public", external_class_id=identity)
        self.assertFalse(disputed_legacy_seated_route(seat, [canonical]))
        for changes in (
            dict(registrationUrl=url + "&id=" + identity),
            dict(appointmentUrl=url + "&classId=other"),
            dict(appointmentUrl=url + "&id="),
            dict(appointmentUrl=url + "#fragment"),
            dict(appointmentUrl=url + "&source=other"),
            dict(appointmentUrl="https://example.invalid/enroll?id=" + identity),
            dict(appointmentUrl=None),
            dict(sourceAvailabilityBlock={"sessionId": "other"}),
            dict(availabilityBlockId="seated:other"),
            dict(startTime="09:30"), dict(date="2026-10-12"), dict(courseId="359474"),
        ):
            with self.subTest(changes=changes):
                self.assertTrue(disputed_legacy_seated_route(dict(seat, **changes), [canonical]))
        unrelated = dict(canonical, source_event_id="other", external_class_id="other",
                         visibility=None)
        self.assertFalse(disputed_legacy_seated_route(seat, [unrelated]))
        nonlegacy = dict(seat, registrationUrl="https://example.invalid/request",
                         appointmentUrl="https://example.invalid/request")
        self.assertFalse(disputed_legacy_seated_route(nonlegacy, [canonical]))

    def test_rejected_public_diagnostics_never_echo_private_source_dtos(self):
        # Both conflict rejections and expired dynamic URLs pass through this
        # finalizer. Neither may serialize a private record into the public
        # repo's diagnostic artifacts, even when a closure adds a rejection.
        sentinel = "PRIVATE-REGISTRATION-IDENTIFIER-NOT-FOR-PUBLICATION"
        payload = self.payload()
        payload.setdefault('rejectedCourseStartTimes', []).append(dict(
            date='2026-10-11', startTime='12:00', courseId='209809',
            courseFamily='Heartsaver', courseName='Heartsaver Full Classroom',
            offerType='seated_class', reasons=['occupied_by_private_class'],
            sessionId=sentinel, customerEmail='private@example.invalid',
            registrationUrl='https://private.invalid/enroll?token=' + sentinel,
            sourceAvailabilityBlock={'private': sentinel},
            sourceSessionIds=[sentinel], edgeIds=[sentinel]))
        payload['offers'].append(dict(
            date='2026-10-11', startTime='13:00', courseId='209809',
            offerType='dynamic_appointment',
            validUntil=(self.now - timedelta(minutes=1)).isoformat(),
            registrationUrl='https://private.invalid/expired?token=' + sentinel,
            sourceSessionIds=[sentinel]))
        public = finalize(payload, self.now)
        self.assertGreaterEqual(len(public['rejectedCourseStartTimes']), 2)
        for rejected in public['rejectedCourseStartTimes']:
            self.assertTrue(set(rejected).issubset({
                'date', 'startTime', 'courseId', 'courseFamily',
                'courseName', 'offerType', 'scheduleRole', 'reasons'}))
        self.assertNotIn(sentinel, json.dumps(public['rejectedCourseStartTimes']))
        self.assertEqual(payload['rejectedCourseStartTimes'][0]['sessionId'], sentinel)

    def test_advanced_publication_requires_both_qualified_person_and_allowed_window(self):
        # Approved availability is not a substitute for qualifications, and
        # a qualified instructor does not override a restricted window.
        # Synthetic names and dates; no real instructor availability implied.
        self.courses = [dict(course_id=cid, course_family=family, kind='full',
                             clean_course_name=family, blended_classroom_skills='classroom')
                        for cid, family in [('241108', 'ACLS'), ('251496', 'PALS')]]
        for qualified, allowed, expected in (
                (True, ['ACLS', 'PALS'], {'241108', '251496'}),
                (True, ['ACLS'], {'241108'}),
                (True, ['PALS'], {'251496'}),
                (False, ['ACLS', 'PALS'], set())):
            with self.subTest(qualified=qualified, allowed=allowed):
                self.windows, self.coverage, self.sources = [], [], []
                window = self.window(11, '13:00', '18:00', name='Synthetic Advanced Instructor',
                                     next_day=False)
                window['allowed_course_families'] = allowed
                calculation = calculate(self.windows, self.sources, self.courses, self.policy,
                    self.resources, self.now, lambda w: (w['start'], w['end']),
                    lambda w, c: qualified, self.coverage, self.policy.get('travel_minutes'))
                with patch.object(self, 'calculation', return_value=calculation):
                    offers = self.payload()['offers']
                self.assertEqual({o['courseId'] for o in offers if o['startTime'] == '14:00'},
                                 expected)

    def test_repeated_skills_growth_and_full_class_enlarges_block(self):
        self.add(11,'12:00','13:00')
        for cid in ['210549','329495']: self.assertEqual(self.starts(cid),{'11:00','13:00'})
        self.add(11,'13:00','14:00','329495')
        for cid in ['210549','329495']: self.assertEqual(self.starts(cid),{'11:00','14:00'})
        self.add(11,'11:00','12:00')
        self.add(11,'14:00','16:30','209809',count=1)
        for cid in ['210549','329495']: self.assertEqual(self.starts(cid),{'10:00','16:30'})
        self.assertEqual(len(self.calculation()['reports'][0]['blocks']),1)

    def test_oct11_13_14_full_heartsaver_from_shared_room_edges(self):
        self.add(11,'17:00','19:00','359474',count=1)
        self.window(13,'07:45','15:00',next_day=False)
        self.window(13,'17:30','00:00')
        self.add(13,'14:00','18:00','359474',name='Amy',count=None)
        self.window(14,'17:30','00:00')
        self.add(14,'17:30','19:30','329495')
        self.assertEqual(self.starts(day=11),{'14:30','19:00'})
        self.assertEqual(self.starts(day=13),{'11:30','18:00'})
        self.assertEqual(self.starts(day=14),{'19:30'})
        self.assertTrue(all(o['schedulerConsumptionMinutes']==150 for o in self.payload()['offers'] if o['courseId']=='209809'))

    def test_oct12_conflicts_eliminate_full_class_edges(self):
        self.windows=[];self.coverage=[];self.window(12)
        self.add(12,'09:00','11:00','359474',name='Michelle')
        self.add(12,'12:00','13:00','210549')
        self.add(12,'17:00','19:00','359474',name='Michelle')
        for a,b in [('06:30','07:45'),('09:00','11:00'),('15:00','17:30'),('17:00','18:00'),('18:00','23:59')]:
            self.add(12,a,b,source_file_override='calendar')
            self.sources[-1]['source_file']='live_availability_snapshot.blocked'
        self.assertEqual(self.starts(),set())
        self.assertTrue(self.calculation()['reports'][0]['rejected'])

    def test_positive_count_changes_keep_occupied_edges_and_zero_does_not_free_room(self):
        row=self.add(11,'12:00','13:00',count=1)
        before=self.starts('329495');row['active_registration_count']=2
        self.assertEqual(self.starts('329495'),before)
        seated=dict(session_id=row['source_event_id'],date='2026-10-11',startTime='12:00',
            courseId='210549',courseName='existing',offerType='seated_class')
        row['active_registration_count']=0
        self.assertFalse(any(o.get('offerType')=='seated_class' for o in self.payload([seated])['offers']))
        # Explicit zero retains the interval but must not force every course to its edges.
        zero = self.payload()
        starts = self.starts('329495')
        self.assertIn('08:00', starts)
        self.assertNotIn('12:00', starts)
        self.assertTrue(before < starts)
        report = zero['layeredDiagnostics']['reports'][0]
        self.assertTrue(any(o['id'] == row['source_event_id'] for o in report['normalized_occupancy']))
        self.assertFalse(any(row['source_event_id'] in b['source_ids'] for b in report['blocks']))
        row['count_available']=False
        self.assertTrue(any(o.get('offerType')=='seated_class' for o in self.payload([seated])['offers']))
        self.assertIsNone(self.calculation()['projected_sources'][0]['active_registration_count'])

    def test_unknown_bounds_are_scoped_and_stale_coverage_fails_closed(self):
        self.window(13)
        bad=self.add(11,'12:00','12:00',cid='unknown')
        bad['uncertainty_scope']=dict(start=self.at(11,'00:00').isoformat(),end=self.at(12,'00:00').isoformat())
        self.assertFalse(self.starts(day=11));self.assertTrue(self.starts(day=13))
        self.coverage[-1]['valid_until']=self.now.isoformat()
        self.assertFalse(self.starts(day=13))
        self.assertTrue(self.calculation()['issues'])

    def test_starred_full_course_consolidates_but_skills_keeps_valid_edges(self):
        for cid in ['210549','209809']:
            with self.subTest(course=cid):
                self.sources=[]
                row=self.add(11,'12:00','13:00',cid=cid)
                self.window(12)
                seated=dict(session_id=row['source_event_id'],date='2026-10-11',startTime='12:00',
                            courseId=cid,courseName='Existing class',offerType='seated_class')
                payload=self.payload([seated])
                day=[o for o in payload['offers'] if o['date']=='2026-10-11' and o['courseId']==cid]
                self.assertEqual(sum(o['offerType']=='seated_class' for o in day),1)
                if cid=='210549':
                    self.assertEqual({o['startTime'] for o in day},{'11:00','12:00','13:00'})
                    self.assertTrue(all(o.get('scheduleRole')=='barnacle' for o in day if o['offerType']!='seated_class'))
                else:
                    self.assertEqual([o['offerType'] for o in day],['seated_class'])
                self.assertTrue(any(o['courseId']!=cid and o['date']=='2026-10-11' for o in payload['offers']))
                self.assertTrue(any(o['courseId']==cid and o['date']=='2026-10-12' for o in payload['offers']))
                self.windows=self.windows[:1];self.coverage=self.coverage[:1]

    def test_oct14_skills_edges_preserve_canonical_two_hour_occupancy(self):
        self.windows=[];self.coverage=[];self.sources=[]
        self.window(14,'15:00','22:00',next_day=False)
        row=self.add(14,'17:30','19:30',cid='329495',count=None)
        seated=dict(session_id=row['source_event_id'],date='2026-10-14',startTime='17:30',
                    courseId='329495',courseName='Existing skills',offerType='seated_class')
        payload=self.payload([seated])
        offers=[o for o in payload['offers'] if o['courseId']=='329495']
        edges=[o for o in offers if o['offerType']!='seated_class']
        self.assertEqual({o['startTime'] for o in edges},{'16:30','19:30'})
        self.assertTrue(all(o['durationMinutes']==45 and o['cleanupBufferMinutes']==15 for o in edges))
        self.assertEqual({o['schedulerConsumptionEnd'] for o in edges},{'17:30','20:30'})
        self.assertEqual(len([o for o in offers if o['offerType']=='seated_class']),1)
        occupied=payload['layeredDiagnostics']['reports'][0]['normalized_occupancy']
        self.assertTrue(any(aware(o['start'])==self.at(14,'17:30') and aware(o['end'])==self.at(14,'19:30') for o in occupied))
        self.windows[0]['start']=self.at(14,'17:30').isoformat()
        self.assertEqual(self.starts('329495',day=14),{'19:30'})

    def test_incomplete_proof_does_not_sterilize_another_instructor(self):
        self.window(11,name='Michelle')
        self.coverage=self.coverage[1:]
        offers=self.payload()['offers']
        self.assertFalse(any(o['instructor']=='Brian Ennis' for o in offers))
        self.assertTrue(any(o['instructor']=='Michelle' for o in offers))

    def test_anchored_day_keeps_edges_but_not_detached_evening_gap(self):
        self.windows=[];self.coverage=[]
        self.window(11,'07:45','14:15',next_day=False)
        self.window(11,'20:00','00:00')
        self.window(11,'20:00','00:00',name='Michelle')
        self.window(12)
        row=self.add(11,'11:45','13:45',cid='209806')
        # The BLS anchor is outside the Heartsaver page's course catalog.
        seated=dict(session_id=row['source_event_id'],date='2026-10-11',startTime='11:45',
                    courseId='209806',courseName='Existing BLS',offerType='seated_class',instructor='Brian Ennis')
        payload=self.payload([seated])
        day=[o for o in payload['offers'] if o['date']=='2026-10-11']
        self.assertTrue(any(o.get('offerType')=='seated_class' for o in day))
        self.assertTrue(any(o.get('scheduleRole')=='barnacle' for o in day))
        self.assertFalse(any(o.get('scheduleRole')=='open_day' and o.get('instructor')=='Brian Ennis' for o in day))
        self.assertTrue(any(o.get('scheduleRole')=='open_day' and o.get('instructor')=='Michelle' for o in day))
        self.assertTrue(any(o.get('scheduleRole')=='open_day' and o['date']=='2026-10-12' for o in payload['offers']))
        self.assertIn('anchored_day_requires_attached_offer',payload['rejectionReasonCounts'])

    def test_verified_source_assignment_prevents_retained_seat_wildcard(self):
        self.windows=[]; self.coverage=[]
        self.window(11, '08:00', '18:00', next_day=False)
        self.window(11, '20:00', '00:00')
        self.window(11, '20:00', '00:00', name='Michelle')
        row=self.add(11, '12:00', '14:30', '209809', count=1)
        seated=dict(session_id=row['source_event_id'], date='2026-10-11',
                    startTime='12:00', courseId='209809', offerType='seated_class')
        for projected_instructor in (None, 'Michelle', 'Brian Ennis'):
            with self.subTest(projected_instructor=projected_instructor):
                payload=self.payload([dict(seated, instructor=projected_instructor)])
                late=[o for o in payload['offers'] if o['date']=='2026-10-11'
                      and o['startTime'] >= '20:00' and o['scheduleRole']=='open_day']
                self.assertFalse(any(o['instructor']=='Brian Ennis' for o in late))
                self.assertTrue(any(o['instructor']=='Michelle' for o in late))
                self.assertTrue(any(o['offerType']=='seated_class' for o in payload['offers']))
                self.assertTrue(any(row['source_event_id'] in b['source_ids']
                                    for b in payload['layeredDiagnostics']['reports'][0]['blocks']))

    def test_private_occupied_interval_creates_nonjoinable_operational_anchor(self):
        self.windows=[]; self.coverage=[]
        self.window(11, '08:00', '18:00', next_day=False)
        self.window(11, '20:00', '00:00')
        row=self.add(11, '12:00', '14:30', '209809', count=2,
                     visibility='private', external_class_id='exact-private-alias')
        # Canonical and legacy projections can both contain the same interval.
        self.sources.append(dict(row, source_file='legacy_projection',
                                 source_event_id='exact-private-alias', visibility=None))
        stale_seated=dict(session_id='exact-private-alias', date='2026-10-11', startTime='12:00',
                          courseId='209809', offerType='seated_class', instructor='Brian Ennis')
        day=[o for o in self.payload([stale_seated])['offers'] if o['courseId']=='209809']
        self.assertFalse(day)  # Same full course is anchored, but not publicly joinable.
        report = self.calculation()['reports'][0]
        self.assertTrue(any(row['source_event_id'] == 'exact-private-alias'
                            for row in self.calculation()['projected_sources']))
        self.assertTrue(any(self.sources[0]['source_event_id'] in b['source_ids']
                            for b in report['blocks']))
        self.assertFalse(any(o['source_id'] == self.sources[0]['source_event_id']
                             for o in report['seated_offers']))
        different = [o for o in self.payload([stale_seated])['offers']
                     if o['courseId'] == '210549' and o['scheduleRole'] == 'barnacle']
        self.assertTrue(any(o['startTime'] in {'11:00','14:30'} for o in different))
        public = public_selector_availability_payload(self.payload([stale_seated]))
        self.assertNotIn(self.sources[0]['source_event_id'], json.dumps(public))
        self.assertNotIn('exact-private-alias', json.dumps(public))
        rejected = [r for r in self.payload([stale_seated])['rejectedCourseStartTimes']
                    if 'private_occupancy_not_public_anchor' in r.get('reasons', [])]
        self.assertEqual(rejected, [{'reasons': ['private_occupancy_not_public_anchor']}])

    def test_restricted_key_only_anchor_keeps_gravity_across_split_windows(self):
        self.windows=[]; self.coverage=[]
        self.window(11, '08:00', '18:00', next_day=False)
        self.window(11, '20:00', '00:00')
        self.window(11, '20:00', '00:00', name='Michelle')
        self.window(12)
        for visibility in ('private', 'unlisted'):
            for count in (1, 0, None):
                with self.subTest(visibility=visibility, count=count):
                    self.sources=[]
                    row=self.add(11, '12:00', '14:30', '', count=count,
                                 visibility=visibility, course_key='fixture-key-only')
                    payload=self.payload()
                    day=[o for o in payload['offers'] if o['date']=='2026-10-11']
                    late=[o for o in day if o['startTime'] >= '20:00'
                          and o['scheduleRole']=='open_day']
                    self.assertEqual(any(o['instructor']=='Brian Ennis' for o in late),
                                     count != 1)
                    self.assertTrue(any(o['instructor']=='Michelle' for o in late))
                    self.assertTrue(any(o['date']=='2026-10-12' for o in payload['offers']))
                    self.assertTrue(any(x['id']==row['source_event_id']
                                        for x in payload['layeredDiagnostics']['reports'][0]['normalized_occupancy']))
                    self.assertFalse(any(o['offerType']=='seated_class' for o in day))
                    self.assertNotIn(row['source_event_id'],
                                     json.dumps(public_selector_availability_payload(payload)))

    def test_cache_scope_cold_warm_preserves_relevant_private_occupancy(self):
        from tempfile import TemporaryDirectory
        from scripts import layered_day_cache as cache

        self.policy.update(automatic_travel_buffers=False, adr_lead_minutes=90)
        outside = self.add(8, '12:00', '13:00', count=1, visibility='private')
        transition = self.add(10, '23:15', '23:30', count=1, visibility='private')
        matching = self.add(11, '12:00', '13:00', count=1, visibility='private')
        original = copy.deepcopy(self.sources)
        ids = {r['source_event_id'] for r in self.sources}
        with TemporaryDirectory() as directory:
            def run():
                return cache.cached_calculate(
                    self.windows, self.sources, self.courses, self.policy,
                    self.resources, self.now, lambda w: (w['start'], w['end']),
                    lambda w, c: True, self.coverage, cache_dir=directory)
            with patch.object(cache, 'calculate', wraps=cache.calculate) as trace:
                cold = run()
                self.assertEqual(trace.call_count, 1)
                scoped = trace.call_args.args[1]
                self.assertEqual({r['source_event_id'] for r in scoped},
                                 {transition['source_event_id'], matching['source_event_id']})
                warm = run()
                self.assertEqual(trace.call_count, 1)
        self.assertEqual(warm['incremental_cache']['hits'], 1)
        self.assertEqual(cold['counts']['evaluated_windows'], 1)
        self.assertEqual(cold['counts']['failed_windows'], 0)
        for key in ('reports', 'issues', 'projected_sources', 'counts', 'selected_windows'):
            self.assertEqual(cache.pack(cold[key]), cache.pack(warm[key]))
        self.assertEqual({r['source_event_id'] for r in cold['projected_sources']}, ids)
        report = cold['reports'][0]
        hard = {r['id'] for r in report['normalized_occupancy']}
        self.assertIn(matching['source_event_id'], hard)
        self.assertNotIn(outside['source_event_id'], hard)
        # Global projection is not proof of admission or of a blocked intersection.
        self.assertTrue(report['accepted'])
        for candidate in report['accepted']:
            self.assertFalse(aware(candidate['start']) < aware(matching['end'])
                             and aware(matching['start']) < aware(candidate['end']))
        def public(result):
            payload = publish(result, self.page, self.courses, self.windows, self.now,
                lambda w,s,c: ('fixture-day','fixture-container',
                    f'https://fixture.test/enroll?appointmentDayId=fixture-day&courseId={c}&startTime={s:%H:%M}',None),
                lambda s,c: [])
            return public_selector_availability_payload(payload)
        public_cold, public_warm = public(cold), public(warm)
        self.assertEqual(public_cold, public_warm)
        for identity in ids:
            self.assertNotIn(identity, json.dumps(public_cold))
        self.assertEqual(self.sources, original)

    def test_restricted_gravity_requires_explicit_positive_canonical_demand(self):
        for visibility in ('private', 'internal', 'unlisted'):
            for count, provenance, expected in ((1, True, True), (0, True, False),
                                               (None, True, False), (1, False, False)):
                with self.subTest(visibility=visibility, count=count, provenance=provenance):
                    self.sources = []
                    row = self.add(11, '12:00', '13:00', count=count, visibility=visibility)
                    if not provenance:
                        del row['source_file']
                    for replay in range(2):
                        report = self.calculation()['reports'][0]
                        self.assertTrue(any(x['id'] == row['source_event_id']
                                            for x in report['normalized_occupancy']))
                        self.assertEqual(any(row['source_event_id'] in b['source_ids']
                                             for b in report['blocks']), expected)
                        self.assertFalse(any(x['source_id'] == row['source_event_id']
                                             for x in report['seated_offers']))

    def test_direct_booking_denial_rejects_exact_stale_alias(self):
        row = self.add(11, '12:00', '14:30', '209809', count=1,
                       visibility='public', public_direct_booking=False,
                       external_class_id='fixture-denied-alias')
        self.sources.append(dict(row, source_file='legacy_projection',
                                 source_event_id='fixture-denied-alias',
                                 visibility='public', public_direct_booking=True))
        stale = dict(session_id='fixture-denied-alias', date='2026-10-11',
                     startTime='12:00', courseId='209809', offerType='seated_class',
                     instructor='Brian Ennis',
                     registrationUrl='https://fixture.test/fixture-denied-alias')
        payload = self.payload([stale])
        self.assertFalse(any(o['offerType'] == 'seated_class' for o in payload['offers']))
        self.assertIn('private_occupancy_not_public_anchor', payload['rejectionReasonCounts'])
        rejected = [r for r in payload['rejectedCourseStartTimes']
                    if 'private_occupancy_not_public_anchor' in r.get('reasons', [])]
        self.assertEqual(rejected, [{'reasons': ['private_occupancy_not_public_anchor']}])
        report = self.calculation()['reports'][0]
        self.assertTrue(any(row['source_event_id'] in b['source_ids'] for b in report['blocks']))
        self.assertNotIn('fixture-denied-alias', json.dumps(public_selector_availability_payload(payload)))

    def test_explicit_provenance_precedes_defaulted_same_geometry_mirror(self):
        row = self.add(11, '12:00', '14:30', '209809', count=1, visibility='private')
        mirror = dict(row, source_event_id='fixture-missing-provenance')
        del mirror['source_file']
        for sources in ([mirror, row], [row, mirror]):
            self.sources = sources
            result = self.calculation()
            self.assertTrue(result['projected_sources'][0]['explicit_canonical_provenance'])
            report = result['reports'][0]
            self.assertTrue(any(row['source_event_id'] in b['source_ids'] for b in report['blocks']))
            self.assertFalse(any(mirror['source_event_id'] in b['source_ids'] for b in report['blocks']))

    def test_repeated_projection_cannot_upgrade_missing_or_denied_provenance(self):
        from scripts.layered_selector_adapter import verified_canonical_demand
        for visibility in ('private', 'unlisted'):
            canonical = self.add(11, '12:00', '14:30', '209809',
                                 count=1, visibility=visibility)
            missing = dict(canonical)
            del missing['source_file']
            explicit_false = dict(canonical, explicit_canonical_provenance=False)
            for unverified in (missing, explicit_false):
                with self.subTest(visibility=visibility, source=unverified):
                    once = project_sources([unverified], {})
                    twice = project_sources(once, {})
                    self.assertEqual(once, twice)
                    self.assertIs(twice[0]['explicit_canonical_provenance'], False)
                    self.assertFalse(verified_canonical_demand(twice[0]))
                    self.sources = twice
                    report = self.calculation()['reports'][0]
                    identity = canonical['source_event_id']
                    self.assertTrue(any(x['id'] == identity
                                        for x in report['normalized_occupancy']))
                    self.assertFalse(any(identity in b['source_ids']
                                         for b in report['blocks']))
                    self.assertFalse(report['seated_offers'])
                    for sources in ([twice[0], canonical], [canonical, twice[0]]):
                        self.sources = sources
                        result = self.calculation()
                        report = result['reports'][0]
                        self.assertTrue(result['projected_sources'][0]['explicit_canonical_provenance'])
                        self.assertEqual(sum(x['id'] == identity
                                             for x in report['normalized_occupancy']), 1)
                        self.assertTrue(any(identity in b['source_ids']
                                            for b in report['blocks']))
                        self.assertFalse(report['seated_offers'])

    def test_contradictory_exact_canonical_count_is_order_independent_hard_hold(self):
        from scripts.layered_selector_adapter import verified_canonical_demand
        for visibility in ('public', 'private', 'unlisted'):
            self.sources = []
            positive = self.add(11, '12:00', '14:30', '209809',
                                count=1, visibility=visibility)
            identity = positive['source_event_id']
            for count in (0, None):
                conflicting = dict(positive, count_available=count is not None,
                                   active_registration_count=count,
                                   native_occupied_lower_bound=False)
                for sources in ([positive, conflicting], [conflicting, positive]):
                    with self.subTest(visibility=visibility, count=count):
                        once = project_sources(sources, {})
                        twice = project_sources(once, {})
                        self.assertEqual(once, twice)
                        self.assertTrue(all(row['canonical_demand_conflict'] for row in twice))
                        self.assertFalse(any(verified_canonical_demand(row) for row in twice))
                        self.assertTrue(all(row['public_direct_booking'] is False for row in twice))
                        self.sources = twice
                        report = self.calculation()['reports'][0]
                        self.assertTrue(any(row['id'] == identity
                                            for row in report['normalized_occupancy']))
                        self.assertFalse(any(identity in block['source_ids']
                                             for block in report['blocks']))
                        self.assertFalse(any(row['source_id'] == identity
                                             for row in report['seated_offers']))

    def test_distinct_verified_canonical_ids_survive_coincident_geometry(self):
        first = self.add(11, '12:00', '14:30', '209809', count=1, visibility='private')
        second = dict(first, source_event_id='fixture-distinct-canonical')
        exact_duplicate = dict(first)
        legacy_mirror = dict(first, source_file='legacy_projection',
                             source_event_id='fixture-legacy-mirror')
        for sources in ([first, second, exact_duplicate, legacy_mirror],
                        [legacy_mirror, second, first, exact_duplicate]):
            with self.subTest(order=[row['source_event_id'] for row in sources]):
                self.sources = sources
                before = copy.deepcopy(sources)
                payload = self.payload()
                report = payload['layeredDiagnostics']['reports'][0]
                hard = [row['id'] for row in report['normalized_occupancy']]
                block_ids = {identity for block in report['blocks']
                             for identity in block['source_ids']}
                for row in (first, second):
                    self.assertEqual(hard.count(row['source_event_id']), 1)
                    self.assertIn(row['source_event_id'], block_ids)
                self.assertNotIn(legacy_mirror['source_event_id'], hard)
                self.assertFalse(any(o['offerType']=='seated_class' for o in payload['offers']))
                self.assertNotIn('12:00', self.starts('329495'))
                public = json.dumps(public_selector_availability_payload(payload))
                for row in sources:
                    self.assertNotIn(row['source_event_id'], public)
                self.assertEqual(self.sources, before)

    def test_instructor_only_occupancy_uses_exact_owner_alias_in_both_directions(self):
        for selected, existing, person_is_owner, expected in (
                ('Brian', 'Brian Ennis', True, True),
                ('Brian Ennis', 'Brian', True, True),
                ('Brian Synthetic', 'Brian', False, False),
                ('Brian', 'Brian Ennis', False, False)):
            with self.subTest(selected=selected, existing=existing, owner=person_is_owner):
                self.windows, self.coverage, self.sources = [], [], []
                window = self.window(11, name=selected)
                if not person_is_owner:
                    window['person_id'] = 'fixture-other-person'
                row = self.add(11, '12:00', '13:00', name=existing,
                               count=1, visibility='private',
                               availability_location_mode='instructor_time_only')
                before = copy.deepcopy(self.sources)
                result = self.payload()
                report = result['layeredDiagnostics']['reports'][0]
                self.assertEqual(any(x['id'] == row['source_event_id']
                                     for x in report['normalized_occupancy']), expected)
                if expected:
                    self.assertNotIn('12:00', self.starts('329495'))
                self.assertNotIn(row['source_event_id'],
                                 json.dumps(public_selector_availability_payload(result)))
                self.assertEqual(self.sources, before)

    def test_unknown_offsite_travel_affects_only_own_instructor(self):
        self.window(11,name='Michelle')
        self.sources.append(dict(source_event_id='offsite',start=self.at(11,'09:00').isoformat(),
            end=self.at(11,'11:00').isoformat(),instructor='Brian Ennis',location='offsite',course_id='210549'))
        offers=self.payload()['offers']
        self.assertFalse(any(o['instructor']=='Brian Ennis' for o in offers))
        self.assertTrue(any(o['instructor']=='Michelle' for o in offers))

    def test_native_venue_alias_keeps_occupied_interval_through_publication(self):
        from scripts.block_start_time_selector import build_occupancy
        label = '4018 Shipyard Blvd, Room B, 910CPR Office'
        for instructor in ('Brian Ennis', 'Michelle'):
            with self.subTest(instructor=instructor):
                demand = dict(canonical_session_id='fixture-native-venue',
                    location_name=label, lead_instructor_name=instructor,
                    session_status='scheduled', external_course_id='359474',
                    start_at=self.at(11, '12:00').isoformat(),
                    end_at=self.at(11, '14:00').isoformat(),
                    count_available=True, active_registration_count=1)
                self.sources = build_occupancy(dict(location_resource_map=self.resources,
                    canonical_demand=dict(sessions=[demand])), {}, allow_unresolved=True)
                self.assertEqual(self.sources[0]['raw_location'], label)
                self.assertEqual(self.sources[0]['resource'], label)
                payload = self.payload()
                self.assertTrue(payload['offers'])
                for offer in payload['offers']:
                    start = aware(offer['date'] + 'T' + offer['startTime'] + ':00-04:00')
                    end = aware(offer['occupiedUntil'])
                    self.assertTrue(end <= self.at(11, '12:00') or start >= self.at(11, '14:00'))
                feed = public_selector_availability_payload(payload)
                self.assertTrue(feed['dates'])
                self.assertIn('fixture.test/enroll', json.dumps(feed))
                html = render_html(payload)
                self.assertTrue('/data/block-selector-availability/heartsaver.json' in html)

    def test_explicit_other_room_is_not_reassigned_to_primary(self):
        self.add(11, '12:00', '14:00', name='Michelle')
        self.sources[0]['resource'] = ':: Wilmington; Shipyard Blvd - A'
        self.assertIn('12:00', self.starts('329495'))

    def test_known_directional_travel_changes_edges_and_actual_room_collision_rejects(self):
        self.sources.append(dict(source_event_id='offsite',start=self.at(11,'09:00').isoformat(),
            end=self.at(11,'11:00').isoformat(),instructor='Brian Ennis',location='offsite',course_id='210549'))
        self.policy['travel_minutes']={self.room+'->offsite':30,'offsite->'+self.room:30}
        self.assertEqual(self.starts('210549'),{'07:30','11:30'})
        self.add(11,'12:00','13:00',name='Michelle')
        self.assertNotIn('11:30',self.starts('210549'))

    def test_paid_full_family_limit_preserves_both_skills_and_other_family(self):
        self.add(11,'12:00','14:30','209809',count=1)
        self.assertFalse(self.starts('209809'))
        self.assertTrue(self.starts('359474'))
        self.assertEqual(self.starts('329495'),{'11:00','14:30'})

    def test_missing_owned_url_rejects_calculated_offer(self):
        self.add(11,'12:00','13:00')
        payload=publish(self.calculation(),self.page,self.courses,self.windows,self.now,
            lambda *args:(None,None,None,'no_matching_appointment_container'),lambda *args:[])
        self.assertFalse(payload['offers'])
        self.assertIn('missing_owned_appointment_url',payload['rejectionReasonCounts'])

    def test_regular_bls_family_anchor_uses_canonical_key_without_legacy_id(self):
        candidate = dict(course='359474', start=self.at(11, '14:30'),
            end=self.at(11, '17:00'), instruction_end=self.at(11, '16:30'),
            duration_minutes=150, instructor='Brian Ennis', location='Shipyard',
            mode='barnacle', source_ids=[], edge_ids=[])
        source = dict(course_id='', course_key='aha-bls-provider',
            source_file='canonical_class_sessions', start=self.at(11, '10:00'),
            end=self.at(11, '12:00'), instructor='Brian Ennis',
            visibility='public', count_available=True, active_registration_count=1,
            source_event_id='fixture-regular-anchor')
        seated = dict(session_id='fixture-regular-anchor', courseId='209806', courseName='Existing BLS Provider',
            date='2026-10-11', startTime='10:00', offerType='seated_class',
            instructor='Brian Ennis')
        for override, expected_block in (
            ({}, True),
            ({'visibility': 'private'}, True),
            ({'visibility': 'unlisted'}, True),
            ({'visibility': 'internal'}, True),
            ({'source_event_id': None}, False),
            ({'count_available': False}, False),
            ({'count_available': False, 'active_registration_count': None,
              'native_occupied_lower_bound': True}, True),
            ({'active_registration_count': 0, 'native_occupied_lower_bound': True}, False),
            ({'explicit_canonical_provenance': False}, False),
            ({'instructor_unassigned': True}, False),
            ({'source_file': 'legacy_projection'}, False),
            ({'instructor': 'Michelle'}, False),
            ({'course_key': 'aha-heartsaver-fa-cpr-aed'}, False),
        ):
            with self.subTest(override=override):
                calculation = dict(reports=[dict(accepted=[candidate],
                    rejected=[], availability_window='one',
                    valid_until=self.now + timedelta(days=2))],
                    projected_sources=[dict(source, **override)], issues=[], counts={})
                result = publish(calculation, self.page, self.courses,
                    [dict(source_availability_window='one', location_name='Shipyard')],
                    self.now, lambda *args: ('fixture-day', 'fixture-room',
                        'https://example.test/request', None), lambda *args: [],
                    seated_offers=[seated])
                self.assertEqual(any(row['offerType'] == 'dynamic_appointment'
                    for row in result['offers']), not expected_block)
                restricted = override.get('visibility') in {'private', 'unlisted', 'internal'}
                # A stale matching seated projection must not expose a restricted commitment.
                # An explicitly empty canonical row is also not a seated choice.
                self.assertEqual(any(row['offerType'] == 'seated_class'
                    for row in result['offers']), not restricted and override.get('active_registration_count') != 0)

    def test_exact_course_consolidation_is_verified_and_instructor_scoped(self):
        source = dict(course_id='209809', source_file='canonical_class_sessions',
            start=self.at(11, '09:00'), end=self.at(11, '11:30'),
            instructor='Brian Ennis', count_available=True,
            active_registration_count=1, source_event_id='fixture-confirmed')
        seated = dict(session_id='fixture-confirmed', date='2026-10-11',
            startTime='09:00', courseId='209809', courseName='Existing',
            offerType='seated_class', instructor='Brian Ennis')
        candidates = [dict(course='209809', start=self.at(11, '14:00'),
            end=self.at(11, '16:30'), instruction_end=self.at(11, '16:00'),
            duration_minutes=150, instructor=name, location='Shipyard',
            mode='barnacle', source_ids=[], edge_ids=[])
            for name in ('Brian Ennis', 'Michelle')]
        for overrides, expected, retained_seat in (
            ({}, {'Michelle'}, True),
            ({'visibility': 'private'}, {'Michelle'}, False),
            ({'visibility': 'unlisted'}, {'Michelle'}, False),
            ({'count_available': False, 'active_registration_count': None},
             {'Brian Ennis', 'Michelle'}, True),
        ):
            with self.subTest(overrides=overrides):
                calculation = dict(reports=[dict(accepted=candidates, rejected=[],
                    availability_window='one', valid_until=self.now+timedelta(days=2))],
                    projected_sources=[dict(source, **overrides)], issues=[], counts={})
                result = publish(calculation, self.page, self.courses,
                    [dict(source_availability_window='one', location_name='Shipyard')],
                    self.now, lambda *args: ('fixture-day', 'fixture-room',
                        'https://example.test/request', None), lambda *args: [],
                    seated_offers=[seated])
                self.assertEqual({o['instructor'] for o in result['offers']
                    if o['offerType']=='dynamic_appointment'}, expected)
                self.assertEqual(any(o['offerType']=='seated_class'
                    for o in result['offers']), retained_seat)

    def test_distinct_regular_bls_bookend_requires_real_attached_edge(self):
        self.courses.append(dict(self.courses[-1], course_id='209806',
                                 clean_course_name='BLS Initial'))
        for visibility in ('public', 'private', 'unlisted'):
            with self.subTest(visibility=visibility):
                self.sources = []
                # Instruction 11:30–13:30, then 30 minutes cleanup.
                row = self.add(11, '11:30', '14:00', '209806', count=1,
                               visibility=visibility)
                payload = self.payload()
                offers = [o for o in payload['offers'] if o['date'] == '2026-10-11']
                renewals = [o for o in offers if o['courseId'] == '359474']
                self.assertIn('14:00', {o['startTime'] for o in renewals})
                self.assertTrue(all(o['scheduleRole'] == 'barnacle' and
                                    row['source_event_id'] in o['sourceSessionIds']
                                    for o in renewals))
                self.assertFalse(any(o['courseId'] == '209806' for o in offers))
                if visibility != 'public':
                    self.assertNotIn(row['source_event_id'],
                                     json.dumps(public_selector_availability_payload(payload)))

    def test_initial_bookend_before_verified_renewal(self):
        self.courses.append(dict(self.courses[-1], course_id='209806',
                                 clean_course_name='BLS Initial'))
        for anchor_start, anchor_end, expected_start in (
                ('12:00', '14:30', '09:30'),
                ('14:00', '16:30', '11:30')):
            for visibility in ('public', 'private', 'unlisted'):
                with self.subTest(visibility=visibility, anchor_start=anchor_start):
                    self.sources = []
                    row = self.add(11, anchor_start, anchor_end, '359474',
                                   count=1, visibility=visibility)
                    payload = self.payload()
                    initial = [o for o in payload['offers']
                               if o['date'] == '2026-10-11' and o['courseId'] == '209806']
                    self.assertIn(expected_start, {o['startTime'] for o in initial})
                    self.assertTrue(all(o['scheduleRole'] == 'barnacle' and
                                        row['source_event_id'] in o['sourceSessionIds']
                                        for o in initial))
                    before = next(o for o in initial if o['startTime'] == expected_start)
                    self.assertLessEqual(aware(before['occupiedUntil']),
                                         self.at(11, anchor_start))
                    if visibility != 'public':
                        self.assertNotIn(row['source_event_id'],
                                         json.dumps(public_selector_availability_payload(payload)))

    def test_regular_bls_exact_course_merge_preserves_attached_proof(self):
        self.courses.append(dict(course_id='209806', course_family='BLS',
            kind='full', clean_course_name='BLS Initial', blended_classroom_skills='classroom'))
        for seated_id, seated_key, other_id in (
                ('209806', 'aha-bls-provider', '359474'),
                ('359474', 'aha-bls-provider-renewal', '209806')):
            for attached in (False, True):
                with self.subTest(seated_id=seated_id, attached=attached):
                    source = dict(course_id='', course_key=seated_key,
                        source_file='canonical_class_sessions', start=self.at(11, '10:00'),
                        end=self.at(11, '12:00'), instructor='Brian Ennis',
                        visibility='public', count_available=True, active_registration_count=1,
                        source_event_id='fixture-merge-anchor')
                    candidates = [dict(course=cid, start=self.at(11, '14:30'),
                        end=self.at(11, '17:00'), instruction_end=self.at(11, '16:30'),
                        duration_minutes=150, instructor='Brian Ennis', location='Shipyard',
                        mode='barnacle',
                        source_ids=['fixture-merge-anchor'] if attached else [],
                        edge_ids=['fixture-merge-edge'] if attached else [])
                        for cid in (seated_id, other_id)]
                    calculation = dict(reports=[dict(accepted=candidates,
                        rejected=[], availability_window='one',
                        valid_until=self.now + timedelta(days=2))],
                        projected_sources=[source], issues=[], counts={})
                    result = publish(calculation, self.page, self.courses,
                        [dict(source_availability_window='one', location_name='Shipyard')],
                        self.now, lambda *args: ('fixture-day', 'fixture-room',
                            'https://example.test/request', None), lambda *args: [])
                    self.assertEqual({row['courseId'] for row in result['offers']},
                                     {other_id} if attached else set())
                    self.assertIn('existing_regular_bls_family_anchor',
                                  result['rejectionReasonCounts'])

    def test_bls_renewal_does_not_overlap_seated_initial(self):
        self.courses.append(dict(self.courses[-1], course_id='209806',
            clean_course_name='BLS Initial'))
        self.add(11, '10:30', '12:30', '209806', count=1,
                 visibility='public', course_key='aha-bls-provider')
        offers = [o for o in self.payload()['offers'] if o['courseId']=='359474']
        self.assertTrue(offers)
        self.assertTrue(all(aware(o['occupiedUntil']) <= self.at(11, '10:30')
                            or o['startTime'] >= '12:30' for o in offers))
        self.assertFalse(self.starts('209806'))

    def test_distinct_full_formats_share_family_without_daywide_suppression(self):
        alternative = dict(self.courses[2], course_id='fixture-distinct-full-format',
                           clean_course_name='Fixture distinct Heartsaver format')
        self.courses.append(alternative)
        for count in (1, None):
            with self.subTest(count=count):
                self.sources=[]
                self.add(11,'12:00','14:30','209809',count=count)
                report=self.calculation()['reports'][0]
                choices=[c for c in report['accepted'] if c['course']==alternative['course_id']]
                self.assertTrue(choices)
                self.assertTrue(all(c['end'] <= self.at(11,'12:00') or
                                    c['start'] >= self.at(11,'14:30') for c in choices))
                self.assertFalse([c for c in report['accepted'] if c['course']=='209809'])
                self.assertEqual(self.sources[0]['active_registration_count'], count)

    def test_zero_length_source_resolves_course_metadata_not_free_time(self):
        row=self.add(11,'12:00','12:00')
        row['duration_minutes']=60
        self.assertEqual(self.starts('329495'),{'11:00','13:00'})

    def test_overnight_full_offer_preserves_next_date_end_and_clear_day_grid(self):
        self.add(11,'20:00','21:30','359474')
        self.windows[0]['end']=self.at(12,'06:00').isoformat()
        self.coverage[0]['end']=self.windows[0]['end']
        full=[o for o in self.payload()['offers'] if o['courseId']=='209809' and o['startTime']=='21:30'][0]
        self.assertTrue(full['occupiedUntil'].startswith('2026-10-12T00:00'))
        self.sources=[]
        self.assertIn('00:00',self.starts('210549'))
        self.assertIn('00:30',self.starts('210549'))
        self.assertIn('23:30',self.starts('210549'))
        self.windows=[];self.coverage=[];self.window(11,'03:00','05:00',next_day=False)
        self.assertEqual(self.starts('210549'),{'03:00','03:30','04:00'})

    def test_feed_trace_and_finalizer_keep_v2_edges_not_legacy_date_gate(self):
        self.add(11,'17:00','19:00','359474')
        payload=self.payload()
        # Finalizer is re-used by landscape. Freeze its clock, not the source evidence.
        with patch('scripts.layered_publication_adapter.finalize',side_effect=lambda p:finalize(p,self.now)):
            result=finalize_selector_payload(payload,[],{'sessions':[]},{'mode':'daily_anchor_stack_v1'})
        self.assertEqual([o['startTime'] for o in result['offers'] if o['courseId']=='209809'],['14:30','19:00'])
        feed=public_selector_availability_payload(result)
        internal_full=[o for o in result['offers'] if o['courseId']=='209809']
        # Preserve source/edge trace inside the calculated payload; only the compact
        # customer-facing selector must omit private provenance after #467.
        self.assertTrue(internal_full)
        self.assertTrue(all(o['sourceSessionIds'] and o['edgeIds'] and o['occupiedUntil']
                            for o in internal_full))
        full=[c for d in feed['dates'] for t in d['startTimes'] for c in t['courses'] if c['courseId']=='209809']
        self.assertEqual(len(full),len(internal_full))
        self.assertTrue(all('sourceSessionIds' not in c and 'edgeIds' not in c
                            and c['occupiedUntil'] and c['registrationUrl'] for c in full))
        html=render_html(result)
        self.assertIn('Heartsaver',html)
        self.assertIn('layered-publication.v2',json.dumps(feed))
        expired=finalize(result,self.now+timedelta(hours=2))
        self.assertFalse(expired['offers'])

    def test_split_availability_on_planted_day_never_reverts_to_free_space_scan(self):
        self.windows=[];self.coverage=[]
        self.window(11,'00:00','12:00',next_day=False)
        self.window(11,'13:00','00:00')
        self.add(11,'12:00','13:00')
        self.assertEqual(self.starts('210549'),{'11:00','13:00'})
        self.assertEqual(self.starts('329495'),{'11:00','13:00'})

    def test_bounded_unknown_interval_closes_only_overlap_within_a_window(self):
        bad=self.add(11,'12:00','12:00',cid='unknown')
        bad['uncertainty_scope']=dict(start=self.at(11,'12:00').isoformat(),end=self.at(11,'13:00').isoformat())
        starts=self.starts('210549')
        self.assertNotIn('12:00',starts)
        self.assertIn('10:00',starts);self.assertIn('14:00',starts)

    def test_unknown_full_family_count_rejects_only_full_family_not_skills(self):
        self.add(11,'12:00','14:30','209809')
        self.assertFalse(self.starts('209809'))
        self.assertEqual(self.starts('329495'),{'11:00','14:30'})
        self.assertTrue(self.starts('359474'))

    def test_old_or_naive_coverage_and_bad_count_are_not_proof(self):
        self.coverage[0]['observed_at']='2026-09-27T12:00:00-04:00'
        self.assertFalse(self.starts())
        self.coverage[0]['observed_at']='2026-10-05T12:00:00'
        self.assertFalse(self.starts())
        projected=project_sources([dict(active_registration_count=True,count_available=True)],{})
        self.assertIsNone(projected[0]['active_registration_count'])

    def test_public_landscape_omits_private_occupied_geometry_but_keeps_internal_blocks(self):
        # A private seated appointment is a real operational blocker. Exact
        # private/unknown start and end times are NOT public selector geometry.
        internal = {
            'projected_sources': [
                dict(source_event_id='SECRET-PRIVATE-ID',visibility='private',
                     course_id='SECRET-PRIVATE-COURSE',kind='paid',
                     operational_has_active_seat=True,count_available=True,
                     active_registration_count=1,start='2026-11-22T15:13:00',
                     end='2026-11-22T17:17:00',resource='SECRET ROOM'),
                dict(source_event_id='SECRET-UNKNOWN-ID',
                     course_id='SECRET-UNKNOWN-COURSE',kind='paid',
                     count_available=True,active_registration_count=2,
                     start='2026-11-23T10:13:00',end='2026-11-23T12:17:00'),
                dict(source_event_id='PUBLIC-CLASS',visibility='public',
                     course_id='209806',kind='paid',count_available=True,
                     active_registration_count=1,
                     start='2026-11-24T10:00:00',end='2026-11-24T12:00:00'),
                dict(source_event_id='SECRET-UNLISTED-ELIGIBILITY',
                     visibility='public',public_direct_booking=False,
                     course_id='SECRET-NONJOINABLE-COURSE',
                     active_registration_count=1,count_available=True,
                     start='2026-11-25T16:13:00',end='2026-11-25T18:17:00'),
            ],
            'reports':[{'blocks':[dict(id='SECRET-BLOCK-ID',
                                       source_ids=['SECRET-PRIVATE-ID'],
                                       start='2026-11-22T15:13:00',
                                       end='2026-11-22T17:17:00')]}],
        }
        before = copy.deepcopy(internal)
        landscape = public_layered_landscape({'layeredDiagnostics':internal})
        self.assertEqual(len(landscape['sources']), 1)
        public = landscape['sources'][0]
        self.assertEqual((public['courseId'],public['role'],public['registeredCount']),
                         ('209806','anchor',1))
        self.assertEqual((public['start'],public['end']),
                         ('2026-11-24T10:00:00','2026-11-24T12:00:00'))
        self.assertNotIn('sourceId',public)
        self.assertEqual(landscape['occupiedBlocks'],[])
        serialized = json.dumps(landscape)
        for secret in ('SECRET-', '2026-11-22T15:13', '2026-11-22T17:17',
                       '2026-11-23T10:13','2026-11-23T12:17',
                       '2026-11-25T16:13','2026-11-25T18:17'):
            self.assertNotIn(secret,serialized)
        self.assertEqual(internal,before)

    def test_compact_public_availability_reports_redact_private_travel_and_room(self):
        # This suite runs in the Anchor policy CI: do not rely on Chrome-only
        # integration tests to gate privacy of public selector JSON.
        private = dict(
            reason='missing directional travel rule: PRIVATE CLIENT LOCATION->PRIVATE ROOM',
            instructor='SECRET STAFF', resource='SECRET ROOM',
            start='2026-12-06T00:00:00-05:00', end='2026-12-06T07:30:00-05:00',
            source_event_id='SECRET SOURCE',
        )
        raw = dict(dates=[], reconciliationIssues=[private, {
            'reason': 'unknown internal PRIVATE VENUE diagnostics',
            'start': '2026-12-10T18:30:00-05:00',
        }], layeredDiagnostics=dict(projected_sources=[dict(
            visibility='private', source_event_id='SECRET SOURCE',
            course_id='SECRET COURSE', resource='SECRET ROOM',
            start=private['start'], end=private['end'],
        )], reports=[]))
        before=copy.deepcopy(raw)
        feed=public_selector_availability_payload(raw)
        self.assertEqual(feed['reconciliationIssues'], [
            dict(reason='missing_directional_travel_rule',start='2026-12-06'),
            dict(reason='availability_coverage_unknown',start='2026-12-10'),
        ])
        self.assertEqual(feed['layeredLandscape']['sources'], [])
        self.assertEqual(feed['layeredLandscape']['occupiedBlocks'], [])
        self.assertNotIn(private['start'], json.dumps(feed))
        self.assertNotIn(private['end'], json.dumps(feed))
        redacted=json.dumps(feed)
        for private_value in ('PRIVATE CLIENT', 'PRIVATE VENUE', 'SECRET STAFF',
                              'SECRET ROOM', 'SECRET SOURCE', 'SECRET COURSE'):
            self.assertNotIn(private_value,redacted)
        # Public occupancy geometry is intentionally preserved; the detailed
        # travel failure is not. Exact source hours must not appear in the
        # public issue entry, but may still block a legitimate overlap.
        self.assertNotIn('end',feed['reconciliationIssues'][0])
        self.assertEqual(feed['reconciliationIssues'][0]['start'],'2026-12-06')
        self.assertEqual(raw,before)

    def test_public_offer_omits_internal_source_and_edge_provenance(self):
        # The full public JSON must not leak identifiers even when private
        # sources are already masked in layeredLandscape. Provenance remains
        # available to the internal calculation, but not the browser.
        raw = {
            'dates': [{'date': '2026-11-22', 'displayDate': 'Sunday, November 22, 2026',
                       'startTimes': [{'startTime': '13:00', 'displayStartTime': '1:00 PM',
                                       'courses': [dict(courseId='209806', courseName='BLS',
                                                        registrationUrl='https://example.com/register',
                                                        sourceSessionIds=['SECRET-PRIVATE-SESSION'],
                                                        edgeIds=['SECRET-PRIVATE-EDGE'],
                                                         attached_to_session_id='SECRET-PRIVATE-SESSION',
                                                         session_id='SECRET-PRIVATE-SESSION')]}]}],
            'layeredDiagnostics': {'projected_sources': [
                dict(source_event_id='SECRET-PRIVATE-SESSION', visibility='private',
                     course_id='SECRET-PRIVATE-COURSE', count_available=True,
                     active_registration_count=1, start='2026-11-22T15:00:00',
                     end='2026-11-22T17:00:00')], 'reports': []},
        }
        before = copy.deepcopy(raw)
        public = public_selector_availability_payload(raw)
        serialized = json.dumps(public)
        for secret in ('SECRET-PRIVATE-SESSION', 'SECRET-PRIVATE-EDGE',
                       'SECRET-PRIVATE-COURSE'):
            self.assertNotIn(secret, serialized)
        shown = public['dates'][0]['startTimes'][0]['courses'][0]
        self.assertEqual(shown['registrationUrl'], 'https://example.com/register')
        self.assertEqual(shown['courseId'], '209806')
        self.assertNotIn('sourceSessionIds', shown)
        self.assertNotIn('edgeIds', shown)
        self.assertNotIn('attached_to_session_id', shown)
        self.assertNotIn('session_id', shown)
        self.assertEqual(raw, before)

    def test_source_records_not_mutated_and_explicit_activation_required(self):
        self.add(11,'12:00','13:00',count=1)
        before=copy.deepcopy(self.sources);self.payload();self.assertEqual(self.sources,before)
        self.policy['mode']='shadow'
        with self.assertRaisesRegex(ValueError,'explicit'):self.calculation()

    def test_fall_back_lease_survives_repeated_hour_then_expires(self):
        self.windows[0].update(start='2026-11-03T09:00:00-05:00',
                               end='2026-11-03T15:00:00-05:00')
        self.now=aware('2026-11-01T01:56:29-04:00')
        self.coverage[0].update(start=self.windows[0]['start'],end=self.windows[0]['end'],
            observed_at='2026-11-01T05:56:28Z',valid_until='2026-11-01T06:11:28Z',
            freshness_minutes=15)
        payload=self.payload()
        self.assertTrue(payload['offers'])
        self.assertEqual(payload['validUntil'],'2026-11-01T06:11:28+00:00')
        # 01:05 EST follows 01:56 EDT despite its smaller wall-clock value.
        self.now=aware('2026-11-01T01:05:00-05:00')
        self.assertTrue(self.payload()['offers'])
        self.assertTrue(finalize(payload,self.now)['offers'])
        # 01:50 EST is later than expiry despite the earlier 01:56 EDT capture.
        self.now=aware('2026-11-01T01:50:00-05:00')
        self.assertFalse(self.payload()['offers'])
        self.assertFalse(finalize(payload,self.now)['offers'])

    def test_spring_forward_lease_uses_elapsed_minutes(self):
        self.windows[0].update(start='2027-03-15T09:00:00-04:00',
                               end='2027-03-15T15:00:00-04:00')
        self.coverage[0].update(start=self.windows[0]['start'],end=self.windows[0]['end'],
            observed_at='2027-03-14T06:55:00Z',valid_until='2027-03-14T07:10:00Z',
            freshness_minutes=15)
        self.now=aware('2027-03-14T03:05:00-04:00')
        self.assertTrue(self.payload()['offers'])
        self.now=aware('2027-03-14T03:10:00-04:00')
        self.assertFalse(self.payload()['offers'])


class AdvancedInstructorIdentityTests(unittest.TestCase):
    def test_existing_exact_alias_applies_to_advanced_overlap(self):
        from scripts.layered_publication_adapter import _advanced_session_conflict
        offer = dict(courseFamily='ACLS', date='2027-01-05', startTime='14:00',
                     schedulerConsumptionMinutes=60)
        occupied = dict(source_file='canonical_class_sessions', source_event_id='fixture-other',
                        start='2027-01-05T14:00:00-05:00', end='2027-01-05T15:00:00-05:00',
                        count_available=True, active_registration_count=1)
        cases = (
            ('Brian', 'Brian Ennis', 'advanced_overlap_with_verified_seat'),
            ('Brian Ennis', ' Brian ', 'advanced_overlap_with_verified_seat'),
            ('Brian Ennis', 'Brian Ennis', 'advanced_overlap_with_verified_seat'),
            ('Brian', 'Brian Synthetic', None),
            ('unknown', 'Brian Ennis', None),
            ('Amy Synthetic', 'Brian Ennis', None),
        )
        for selected, existing, expected in cases:
            with self.subTest(selected=selected, existing=existing):
                self.assertEqual(_advanced_session_conflict(
                    dict(offer, instructor=selected), 'fixture-selected',
                    [dict(occupied, instructor=existing)]), expected)
        self.assertIsNone(_advanced_session_conflict(
            dict(offer, instructor='Brian'), 'fixture-selected',
            [dict(occupied, instructor='Brian Ennis', source_event_id='fixture-selected')]))
        self.assertEqual(_advanced_session_conflict(
            dict(offer, instructor='Brian'), 'fixture-selected',
            [dict(occupied, instructor='Brian Ennis', source_event_id='fixture-selected'),
             dict(occupied, instructor='Brian')]), 'multiple_verified_advanced_seats')
        self.assertIsNone(_advanced_session_conflict(
            dict(offer, instructor='Brian'), 'fixture-selected',
            [dict(occupied, instructor='Brian Ennis',
                  start='2027-01-05T13:00:00-05:00', end='2027-01-05T14:00:00-05:00')]))


if __name__=='__main__':unittest.main()

