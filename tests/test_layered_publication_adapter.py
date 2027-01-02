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
        if row.get("strict_canonical_commitment"):
            row.setdefault("instruction_start", self.at(day,start).isoformat())
        self.sources.append(row);return row

    def calculation(self, *, strict_source_identity=False):
        return calculate(self.windows,self.sources,self.courses,self.policy,self.resources,self.now,
            lambda w:(w['start'],w['end']),lambda w,c:True,self.coverage,self.policy.get('travel_minutes'),
            strict_source_identity=strict_source_identity)

    def payload(self,seated=()):
        return publish(self.calculation(),self.page,self.courses,self.windows,self.now,
            lambda w,s,c:('fixture-day','fixture-container',f'https://fixture.test/enroll?appointmentDayId=fixture-day&courseId={c}&startTime={s:%H:%M}',None),
            lambda s,c:[],seated)

    def starts(self,cid='209809',day=None):
        return {o['startTime'] for o in self.payload()['offers'] if o['courseId']==cid and (day is None or o['date']==f'2026-10-{day:02d}')}

    def test_exact_retirement_filters_both_occupancy_projections_without_mutating_inputs(self):
        from scripts.block_start_time_selector import build_occupancy
        retired = dict(session_id="123456", start_at="2026-10-11T15:00:00-04:00",
                       end_at="2026-10-11T16:00:00-04:00",
                       lead_instructor_name="Test Instructor", location_name="Test Room")
        other_start = dict(retired, start_at="2026-10-12T15:00:00-04:00",
                           end_at="2026-10-12T16:00:00-04:00")
        other_id = dict(retired, session_id="654321")
        loaded = {
            "sessions_current": {"sessions": [retired, other_start]},
            "schedule_future": {"sessions": [retired, other_id]},
            "canonical_demand": {"retired_session_sources": [
                {"external_class_id": "123456", "start_at": "2026-10-11T19:00:00Z"}]},
            "live_availability_snapshot": {"availability_blocks": [{
                "availability_status": "blocked",
                "start_datetime": retired["start_at"], "end_datetime": retired["end_at"],
                "instructor_name": "Test Instructor", "location_name": "Test Room",
                "source_event_id": "independent-block"}]},
        }
        original = copy.deepcopy(loaded)
        rows = build_occupancy(loaded, {}, allow_unresolved=True)
        self.assertCountEqual([r["source_event_id"] for r in rows],
                              ["123456", "654321", "independent-block"])
        remaining = next(r for r in rows if r["source_event_id"] == "123456")
        self.assertEqual(remaining["start"].date().isoformat(), "2026-10-12")
        self.assertEqual(loaded, original)
        self.assertEqual(len(build_occupancy(dict(loaded, canonical_demand={}), {},
                                             allow_unresolved=True)), 5)

    def test_scoped_travel_trial_keeps_near_unknown_route_and_global_projection(self):
        source = dict(source_event_id='fixture-offsite', start=self.at(24,'09:00').isoformat(),
                      end=self.at(24,'10:00').isoformat(), instructor='Brian Ennis',
                      location='fixture-unmapped-offsite', resource='fixture-unmapped-offsite',
                      source_file='canonical_class_sessions', visibility='private',
                      count_available=True, active_registration_count=1)
        self.sources.append(source)
        self.policy['probe_scope_distant_travel'] = True
        def strict():
            return calculate(self.windows,self.sources,self.courses,self.policy,self.resources,self.now,
                lambda w:(w['start'],w['end']),lambda w,c:True,self.coverage,
                self.policy.get('travel_minutes'),strict_source_identity=True)
        distant = strict()
        self.assertEqual(distant['counts']['evaluated_windows'], 1)
        self.assertEqual(distant['projected_sources'][0]['active_registration_count'], 1)
        source.update(start=self.at(11,'09:00').isoformat(), end=self.at(11,'10:00').isoformat())
        nearby = strict()
        self.assertEqual(nearby['counts']['failed_windows'], 1)
        self.assertEqual(nearby['closed_windows'][0]['reason'], 'missing_directional_travel_rule')
        source.update(start=self.at(24,'09:00').isoformat(), end=self.at(24,'10:00').isoformat())
        # Ordinary mode cannot use the diagnostic switch even if set.
        self.assertEqual(self.calculation()['counts']['failed_windows'], 1)

    def test_strict_transition_witness_is_internal_and_preserves_closure(self):
        self.sources.append(dict(source_event_id='fixture-private-witness',
            start=self.at(11,'09:00').isoformat(), end=self.at(11,'10:00').isoformat(),
            instructor='Brian Ennis', location='fixture-unmapped-offsite',
            resource='fixture-unmapped-offsite', source_file='canonical_class_sessions',
            visibility='private', count_available=True, active_registration_count=1))
        def calculate_strict(collector=None):
            return calculate(self.windows,self.sources,self.courses,self.policy,self.resources,self.now,
                lambda w:(w['start'],w['end']),lambda w,c:True,self.coverage,
                self.policy.get('travel_minutes'),strict_source_identity=True,
                transition_witness=collector)
        observed = []
        baseline = calculate_strict()
        result = calculate_strict(lambda window, error: observed.append((window,error)))
        self.assertEqual(result, baseline)
        self.assertEqual(result['closed_windows'][0]['reason'], 'missing_directional_travel_rule')
        self.assertEqual(len(observed), 1)
        window, error = observed[0]
        self.assertEqual(window['person_id'], self.policy['brian_person_id'])
        self.assertEqual(error.phase, 'resource_free')
        self.assertIn(error.side, ('before', 'after'))
        self.assertTrue(error.source_ids)
        self.assertTrue(str(error).startswith('missing directional travel assumption: '))
        self.assertNotIn('phase', result['issues'][0])
        self.assertNotIn('transition_witness', result)
        with self.assertRaisesRegex(ValueError, 'requires strict rehearsal'):
            calculate(self.windows,self.sources,self.courses,self.policy,self.resources,self.now,
                lambda w:(w['start'],w['end']),lambda w,c:True,self.coverage,
                transition_witness=lambda window,error: None)

    def test_strict_seated_admission_requires_exact_source_and_independent_route(self):
        row = self.add(11,'12:00','13:00',count=1,visibility='public',
                       public_direct_booking=True,kind='paid',
                       strict_canonical_commitment=True,gravity_disposition='candidate')
        offer = dict(session_id=row['source_event_id'],date='2026-10-11',
                     startTime='12:00',courseId='210549',courseName='fixture',
                     offerType='seated_class',instructor='Brian Ennis',
                     registrationUrl='https://fixture.invalid/verified')
        def verifier(source, choice):
            return (source['source_event_id'] == choice['session_id']
                    and choice['registrationUrl'] == 'https://fixture.invalid/verified')
        def run(source, choice, verify=None):
            return publish(dict(reports=[],projected_sources=source,issues=[],counts={}),self.page,self.courses,
                self.windows,self.now,lambda *args: (None,None,None,None),lambda *args: [],
                [choice],verified_demand_only=True,seated_route_verified=verify)
        cases = [
            ([],offer,verifier,'seated_demand_not_verified'),
            ([dict(row,gravity_disposition='hard_only')],offer,verifier,'seated_demand_not_verified'),
            ([dict(row,visibility='private')],offer,verifier,'nonpublic_occupied_not_joinable'),
            ([dict(row,visibility='')],offer,verifier,'seated_public_joinability_not_verified'),
            ([row],dict(offer,courseId='329495'),verifier,'seated_source_geometry_mismatch'),
            ([row],dict(offer,startTime='12:30'),verifier,'seated_source_geometry_mismatch'),
            ([row],dict(offer,instructor='Other'),verifier,'seated_source_geometry_mismatch'),
            ([row],offer,None,'seated_hosted_route_not_verified'),
            ([row],dict(offer,registrationUrl='https://fixture.invalid/wrong'),verifier,
             'seated_hosted_route_not_verified'),
        ]
        for source,choice,verify,reason in cases:
            with self.subTest(reason=reason,choice=choice):
                result=run(source,choice,verify)
                self.assertFalse(result['offers'])
                self.assertIn(reason,result['rejectionReasonCounts'])
                self.assertEqual(result['rejectedCourseStartTimes'],[{'reasons':[reason]}])
        self.assertEqual(run([row],offer,verifier)['offers'],[offer])

    def test_strict_seated_admission_rejects_distinct_verified_resource_overlap(self):
        from itertools import permutations
        row = self.add(11, '12:00', '13:00', count=1, visibility='public',
                       public_direct_booking=True, kind='paid',
                       strict_canonical_commitment=True, gravity_disposition='candidate',
                       external_class_id='fixture-own-alias')
        offer = dict(session_id=row['source_event_id'], date='2026-10-11',
                     startTime='12:00', courseId='210549', courseName='fixture',
                     offerType='seated_class', instructor='Brian Ennis',
                     registrationUrl='https://fixture.invalid/verified')
        other = dict(row, source_event_id='fixture-other', external_class_id='fixture-other-alias',
                     course_id='209809', visibility='private', public_direct_booking=False)
        bridge = dict(row, source_event_id='fixture-own-alias', external_class_id='fixture-own-tail',
                      strict_canonical_commitment=False)
        def render(rows):
            return publish(dict(reports=[], projected_sources=rows, issues=[], counts={}),
                self.page, self.courses, self.windows, self.now,
                lambda *args: (None,None,None,None), lambda *args: [],
                [offer], verified_demand_only=True, seated_route_verified=lambda *args: True)

        for conflict in (dict(other, resource='Different room'),
                         dict(other, instructor='Other instructor')):
            for rows in permutations([row, bridge, conflict]):
                result = render(list(rows))
                self.assertEqual(result['offers'], [])
                self.assertIn('seated_verified_resource_conflict', result['rejectionReasonCounts'])
                self.assertEqual(result['rejectedCourseStartTimes'],
                                 [{'reasons': ['seated_verified_resource_conflict']}])
                self.assertEqual(len(result['layeredDiagnostics']['projected_sources']), 3)
        adjacent = dict(other, start=self.at(11,'13:00').isoformat(),
                        instruction_start=self.at(11,'13:00').isoformat(),
                        end=self.at(11,'14:00').isoformat())
        independent = dict(other, instructor='Other instructor', resource='Different room')
        for safe in (adjacent, independent):
            self.assertEqual(render([row, bridge, safe])['offers'], [offer])
        self.assertEqual(render([row, bridge])['offers'], [offer])
        # Explicit canonical hard-only commitments reserve capacity, but a
        # known-zero ordinary choice is not itself a verified commitment.
        hard = dict(other, kind='hold', gravity_disposition='stale_external_hard_only',
                    active_registration_count=None, count_available=False)
        for conflict in (dict(hard, resource='Different room'),
                         dict(hard, instructor='Other instructor')):
            for rows in permutations([row, bridge, conflict]):
                result = render(list(rows))
                self.assertEqual(result['offers'], [])
                self.assertEqual(result['rejectedCourseStartTimes'],
                                 [{'reasons': ['seated_verified_resource_conflict']}])
                self.assertEqual(len(result['layeredDiagnostics']['projected_sources']), 3)
        for safe in (dict(adjacent, kind='hold', gravity_disposition='hard_only'),
                     dict(independent, kind='hold', gravity_disposition='hard_only'),
                     dict(other, strict_canonical_commitment=False, kind='planted',
                          count_available=True, active_registration_count=0)):
            self.assertEqual(render([row, bridge, safe])['offers'], [offer])
        # Unresolved hard commitments protect only their applicable time,
        # including a bounded uncertainty scope if actual bounds are invalid.
        unknown_lead = dict(hard, instructor='Unknown', instructor_unassigned=True,
                            resource='Different room')
        unknown_room = dict(hard, instructor='Other instructor',
                            resource_uncertain=True, resource='Different room')
        for conflict in (unknown_lead, unknown_room,
                         dict(unknown_room, start=None, end=None,
                              uncertainty_scope={'start': row['start'], 'end': row['end']})):
            for rows in permutations([row, bridge, conflict]):
                result = render(list(rows))
                self.assertEqual(result['offers'], [])
                self.assertEqual(result['rejectedCourseStartTimes'],
                                 [{'reasons': ['seated_verified_resource_conflict']}])
        for safe in (dict(unknown_lead, start=adjacent['start'], end=adjacent['end']),
                     dict(unknown_room, start=None, end=None,
                          uncertainty_scope={'start': adjacent['start'], 'end': adjacent['end']}),
                     dict(unknown_room, availability_location_mode='instructor_time_only')):
            self.assertEqual(render([row, bridge, safe])['offers'], [offer])
        # Disputed room aliases must not make a real conflicting seat vanish
        # from the protection of an independent seated class.
        disputed = dict(other, source_event_id='fixture-disputed',
                        resource='Different room', instructor='Other instructor')
        conflicting = dict(other, instructor='Other instructor')
        for rows in permutations([row, disputed, conflicting]):
            result = render(list(rows))
            self.assertEqual(result['offers'], [])
            self.assertIn('seated_verified_resource_conflict', result['rejectionReasonCounts'])
            self.assertEqual(len(result['layeredDiagnostics']['projected_sources']), 3)

    def test_strict_seated_publication_vetoes_conflicting_and_transitive_aliases(self):
        from itertools import permutations
        row = self.add(11, '12:00', '13:00', count=1, visibility='public',
                       public_direct_booking=True, kind='paid',
                       strict_canonical_commitment=True, gravity_disposition='candidate',
                       external_class_id='fixture-shared')
        offer = dict(session_id=row['source_event_id'], date='2026-10-11',
                     startTime='12:00', courseId='210549', courseName='fixture',
                     offerType='seated_class', instructor='Brian Ennis',
                     registrationUrl='https://fixture.invalid/verified')
        bridge = dict(row, source_event_id='fixture-shared', external_class_id='fixture-remote',
                      strict_canonical_commitment=False)
        private = dict(bridge, source_event_id='fixture-remote', external_class_id='fixture-final',
                       visibility='unlisted')
        hard = dict(row, source_event_id='fixture-remote', external_class_id='fixture-final',
                    gravity_disposition='hard_only', kind='hold')
        moved = dict(hard, gravity_disposition='candidate', kind='paid',
                     start=self.at(11,'14:00').isoformat(),
                     end=self.at(11,'15:00').isoformat(),
                     instruction_start=self.at(11,'14:00').isoformat())
        def render(rows):
            return publish(dict(reports=[], projected_sources=rows, issues=[], counts={}),
                self.page, self.courses, self.windows, self.now,
                lambda *args: (None,None,None,None), lambda *args: [],
                [offer], verified_demand_only=True, seated_route_verified=lambda *args: True)
        self.assertEqual(render([row, dict(row)])['offers'], [offer])
        different_room = dict(row, source_event_id='fixture-remote',
                              external_class_id='fixture-final', resource='Different room')
        uncertain_room = dict(different_room, resource=row['resource'], resource_uncertain=True)
        for other, reason in ((private, 'nonpublic_occupied_not_joinable'),
                              (hard, 'seated_demand_not_verified'),
                              (moved, 'seated_demand_not_verified'),
                              (different_room, 'seated_demand_not_verified'),
                              (uncertain_room, 'seated_demand_not_verified')):
            for rows in permutations([row, bridge, other]):
                with self.subTest(reason=reason, ordering=[r['source_event_id'] for r in rows]):
                    result = render(rows)
                    self.assertFalse(result['offers'])
                    self.assertIn(reason, result['rejectionReasonCounts'])
                    self.assertEqual(result['rejectedCourseStartTimes'], [{'reasons':[reason]}])

    def test_strict_publication_preserves_legal_open_choices_around_hard_only_mirror(self):
        self.windows=[]; self.coverage=[]; self.sources=[]
        self.window(11, '08:00', '18:00', next_day=False)
        mirror=self.add(11,'12:00','13:00',count=1,external_class_id='shared-fixture',kind='paid')
        self.sources.append(dict(mirror,source_event_id='hard-only-canonical',
            strict_canonical_commitment=True,gravity_disposition='stale_external_hard_only',
            kind='hold',public_direct_booking=False))
        calc=calculate(self.windows,self.sources,self.courses,self.policy,self.resources,self.now,
            lambda w:(w['start'],w['end']),lambda w,c:True,self.coverage,
            self.policy.get('travel_minutes'),strict_source_identity=True)
        def publish_fixture():
            return publish(calc,self.page,self.courses,self.windows,self.now,
                lambda w,s,c:('fixture-day','fixture-container','https://fixture.invalid/test',None),
                lambda s,c:[],verified_demand_only=True)
        result=publish_fixture()
        expected={(self.at(11,'08:00')+timedelta(minutes=30*i)).strftime('%H:%M')
                  for i in range(19)}-{'11:30','12:00','12:30'}
        choices=[o for o in result['offers'] if o['courseId']=='210549']
        self.assertEqual({o['startTime'] for o in choices},expected)
        self.assertTrue(all(o['scheduleRole']=='open_day' for o in choices))
        self.assertNotIn('anchored_day_requires_attached_offer',result['rejectionReasonCounts'])
        self.assertFalse(result['windowGenerationReasonCounts'])
        # A real private seat, in contrast, retains only the engine's legal bookends.
        self.sources=[dict(self.sources[1],kind='paid',gravity_disposition='candidate',
                           instruction_start=self.at(11,'12:00').isoformat(),
                           course_id='329495',visibility='private')]
        calc=calculate(self.windows,self.sources,self.courses,self.policy,self.resources,self.now,
            lambda w:(w['start'],w['end']),lambda w,c:True,self.coverage,
            self.policy.get('travel_minutes'),strict_source_identity=True)
        result=publish_fixture()
        self.assertEqual({o['startTime'] for o in result['offers'] if o['courseId']=='210549'},
                         {'11:00','13:00'})
        self.assertFalse(any(o['offerType']=='seated_class' for o in result['offers']))
        self.assertEqual(result['windowGenerationReasonCounts'], {'anchored_day_requires_attached_offer': 1})

    def test_strict_rehearsal_hard_only_shell_and_hold_do_not_create_day_gravity(self):
        self.windows=[]; self.coverage=[]; self.sources=[]
        self.window(11, '08:00', '18:00', next_day=False)
        def calculate_strict():
            return calculate(self.windows,self.sources,self.courses,self.policy,self.resources,self.now,
                lambda w:(w['start'],w['end']),lambda w,c:True,self.coverage,
                self.policy.get('travel_minutes'),strict_source_identity=True)['reports'][0]
        expected = { (self.at(11, '08:00') + timedelta(minutes=30*i)).strftime('%H:%M')
                     for i in range(19) } - {'11:30','12:00','12:30'}
        for count, kind in ((None, 'planted'), (0, 'planted'), (0, 'hold')):
            with self.subTest(count=count,kind=kind):
                self.sources=[]
                self.add(11,'12:00','13:00',count=count,kind=kind)
                report=calculate_strict()
                choices=[c for c in report['accepted'] if c['course']=='210549']
                self.assertEqual({aware(c['start']).strftime('%H:%M') for c in choices},expected)
                self.assertTrue(all(c['mode']=='free' for c in choices))
                self.assertEqual(len(report['normalized_occupancy']),1)
                self.assertFalse(report['blocks'])
        # The same physical commitment with an attested private seat is a
        # real Anchor; exact legal adjacent skill starts survive.
        self.sources=[]
        self.add(11,'12:00','13:00',count=1,kind='paid',visibility='private',
                 strict_canonical_commitment=True,gravity_disposition='candidate',
                 public_direct_booking=False)
        report=calculate_strict()
        choices=[c for c in report['accepted'] if c['course']=='210549']
        self.assertEqual({aware(c['start']).strftime('%H:%M') for c in choices},{'11:00','13:00'})
        self.assertTrue(all(c['mode']=='barnacle' for c in choices))

    def test_strict_rehearsal_canonical_hard_only_wins_over_paid_mirror(self):
        self.windows=[]; self.coverage=[]; self.sources=[]
        self.window(11,'08:00','18:00',next_day=False)
        mirror=self.add(11,'12:00','13:00',count=1,external_class_id='shared-fixture',kind='paid')
        self.sources.append(dict(mirror,source_event_id='hard-only-canonical',
            strict_canonical_commitment=True,gravity_disposition='stale_external_hard_only',
            kind='hold',public_direct_booking=False))
        result=calculate(self.windows,self.sources,self.courses,self.policy,self.resources,self.now,
            lambda w:(w['start'],w['end']),lambda w,c:True,self.coverage,
            self.policy.get('travel_minutes'),strict_source_identity=True)['reports'][0]
        self.assertEqual([o['id'] for o in result['normalized_occupancy']],['hard-only-canonical'])
        self.assertFalse(result['blocks'])
        choices=[c for c in result['accepted'] if c['course']=='210549']
        self.assertIn('08:00',{aware(c['start']).strftime('%H:%M') for c in choices})
        self.assertTrue(all(c['end'] <= self.at(11,'12:00') or c['start'] >= self.at(11,'13:00')
                            for c in choices))

    def test_strict_rehearsal_rejects_fabricated_and_duplicate_source_window_ids(self):
        from scripts import block_start_time_selector as selector
        first = dict(source_type="google_calendar", source_event_id="fixture-source-1")
        second = dict(first, source_event_id="fixture-source-2")
        with patch.object(selector.generate_dynamic_offers, "availability_windows", return_value=[first, second]) as source, \
             patch.object(selector.generate_dynamic_offers, "valid_available_window", return_value=True), \
             patch.object(selector.generate_dynamic_offers, "normalize_live_availability_window", side_effect=lambda *a: {}):
            windows, _ = selector.selected_public_page_live_windows({}, {}, strict_source_identity=True)
            self.assertEqual([w["source_availability_window"] for w in windows],
                             ["fixture-source-1", "fixture-source-2"])
            source.return_value = [first, dict(first)]
            with self.assertRaisesRegex(selector.BlockSelectorInputError, "duplicate"):
                selector.selected_public_page_live_windows({}, {}, strict_source_identity=True)
            source.return_value = [dict(source_type="google_calendar")]
            with self.assertRaisesRegex(selector.BlockSelectorInputError, "Missing"):
                selector.selected_public_page_live_windows({}, {}, strict_source_identity=True)
            # Ordinary publication retains its existing fallback.
            windows, _ = selector.selected_public_page_live_windows({}, {})
            self.assertEqual(windows[0]["source_availability_window"], "live_availability_snapshot[1]")

    def test_strict_rehearsal_does_not_silently_drop_malformed_eligible_raw_window(self):
        from scripts import block_start_time_selector as selector
        malformed = dict(source_type="google_calendar", availability_status="available",
                         source_event_id="fixture-invalid-bounds")
        payload = {"availability_blocks": [malformed]}
        with self.assertRaisesRegex(selector.BlockSelectorInputError, "Invalid eligible raw"):
            selector.selected_public_page_live_windows(payload, {}, strict_source_identity=True)
        windows, _ = selector.selected_public_page_live_windows(payload, {})
        self.assertEqual(windows, [])
        # A closed block is not a claimed availability window.
        malformed["availability_status"] = "unavailable"
        windows, _ = selector.selected_public_page_live_windows(payload, {}, strict_source_identity=True)
        self.assertEqual(windows, [])

    def test_strict_cache_checks_identity_on_hits_and_rejects_duplicates(self):
        import tempfile
        from scripts.layered_day_cache import cached_calculate
        def run(directory):
            return cached_calculate(self.windows, self.sources, self.courses, self.policy,
                self.resources, self.now, lambda w:(w["start"],w["end"]), lambda w,c:True,
                self.coverage, self.policy.get("travel_minutes"), cache_dir=directory,
                strict_source_identity=True)
        with tempfile.TemporaryDirectory() as directory:
            first = run(directory)
            second = run(directory)
            def witness(result):
                return [(report["availability_window"],
                    sorted((row["course"], aware(row["start"]).timestamp()) for row in report["accepted"]),
                    sorted((row["id"], aware(row["start"]).timestamp(), aware(row["end"]).timestamp())
                           for row in report["normalized_occupancy"]))
                    for report in result["reports"]]
            self.assertEqual(witness(first), witness(second))
            self.assertEqual(second["incremental_cache"]["hits"], 1)
            self.windows.append(dict(self.windows[0]))
            with self.assertRaisesRegex(ValueError, "duplicate"):
                run(directory)
            self.windows.pop()
            self.windows[0].pop("source_availability_window")
            with self.assertRaisesRegex(ValueError, "Missing"):
                run(directory)

    def test_strict_cache_requires_exact_classified_window_closure(self):
        import tempfile
        from scripts import layered_day_cache as cache
        self.sources.append(dict(source_event_id='offsite', start=self.at(11,'09:00').isoformat(),
            end=self.at(11,'11:00').isoformat(), instructor='Brian Ennis', location='offsite',
            course_id='210549'))
        def run(directory):
            return cache.cached_calculate(self.windows, self.sources, self.courses, self.policy,
                self.resources, self.now, lambda w:(w['start'],w['end']), lambda w,c:True,
                self.coverage, self.policy.get('travel_minutes'), cache_dir=directory,
                strict_source_identity=True)
        with tempfile.TemporaryDirectory() as directory:
            first = run(directory)
            second = run(directory)
            self.assertFalse(first['reports'])
            self.assertEqual(first['closed_windows'][0]['reason'], 'missing_directional_travel_rule')
            self.assertEqual(second['closed_windows'][0]['window_id'],
                             self.windows[0]['source_availability_window'])
            self.assertEqual(second['incremental_cache']['hits'], 1)
        with tempfile.TemporaryDirectory() as directory, patch.object(cache, 'calculate',
                return_value=dict(reports=[], issues=[dict(reason='unrelated warning')])):
            with self.assertRaisesRegex(ValueError, 'unique calculation disposition'):
                run(directory)
        bad = copy.deepcopy(first)
        bad['closed_windows'][0]['window_id'] = 'wrong-source-id'
        with tempfile.TemporaryDirectory() as directory, patch.object(cache, 'calculate', return_value=bad):
            with self.assertRaisesRegex(ValueError, 'matching classified evidence'):
                run(directory)

    def test_operational_page_never_calls_legacy_route_or_v1_consolidation(self):
        from scripts import block_start_time_selector as selector
        from scripts import layered_day_cache, layered_publication_adapter, canonical_operational_probe
        config = {"page_key": "fixture", "allowed_course_ids": ["209809"],
                  "include_seated_classes": True}
        course = {"course_id": "209809", "course_family": "Heartsaver"}
        inputs = {"sessions": [], "locations": [], **self.policy}
        calculation = {"selected_windows": [], "projected_sources": [], "reports": [], "closed_windows": []}
        def reject_legacy(*args, **kwargs):
            raise AssertionError("legacy-only input called")
        def read_without_routes(path):
            if path == selector.APPOINTMENT_CONTAINERS_PATH:
                raise AssertionError("legacy container read called")
            return dict(inputs)
        with patch.multiple(selector,
                require_current_live_availability_snapshot=lambda: {},
                load_block_schedule_page_configs=reject_legacy,
                course_consolidation_groups=reject_legacy,
                read_required_json=read_without_routes,
                load_publication_demand=lambda _: {"sessions": []},
                apply_demand_projection=lambda *_: ([], {}),
                course_rules_by_id=lambda _: {"209809": course},
                courses_by_id=lambda _: {"209809": course},
                people_lookup=lambda _: {},
                active_containers=reject_legacy,
                selected_public_page_live_windows=lambda *a, **k: ([], {}),
                build_occupancy=lambda *args, **kwargs: [],
                selector_reference_datetime=lambda: self.now,
                seated_family_anchors=reject_legacy,
                confirmed_calendar_training_anchors=reject_legacy,
                contextual_course=lambda *_: course), \
             patch.object(layered_publication_adapter, "active", return_value=True), \
             patch.object(layered_day_cache, "cached_calculate", side_effect=lambda *a, **k: dict(calculation)), \
             patch.object(layered_publication_adapter, "publish", return_value={"offers": []}) as publish_mock, \
             patch.object(canonical_operational_probe, "hard_block_audit", return_value={}), \
             patch.object(selector, "seated_class_selector_offers",
                          side_effect=AssertionError("legacy route admission called")) as legacy:
            result = selector.build_block_schedule_page(config, canonical_operational_probe=True)
            self.assertEqual([], result["offers"])
            self.assertEqual((), publish_mock.call_args.args[-1])
            legacy.assert_not_called()
            with self.assertRaisesRegex(AssertionError, "legacy container read called"):
                selector.build_block_schedule_page(config)
            with patch.object(selector, "read_required_json", return_value=dict(inputs)), \
                 patch.object(selector, "active_containers", return_value=[object()]):
                with self.assertRaisesRegex(AssertionError, "legacy route admission called"):
                    selector.build_block_schedule_page(config)

    def test_operational_private_anchor_and_adjacent_hold_never_become_public_seats(self):
        from scripts.canonical_operational_probe import bind_commitment, hard_block_audit
        raw = {"canonical_session_id": "private-exact-no-legacy-mirror", "session_status": "active",
               "visibility": "private", "start_at": self.at(11, "12:00").isoformat(),
               "end_at": self.at(11, "14:00").isoformat(),
               "consumption_end_at": self.at(11, "14:30").isoformat(),
               "catalog_course_id": "209809", "lead_instructor_id": "assignment",
               "lead_instructor_identity": {"status": "verified", "catalog_external_id": "lead-1"},
               "operational_commitment_state": "attested_active",
               "canonical_recorded_registration_count": 1, "count_available": False}
        base = dict(source_event_id=raw["canonical_session_id"], resource=self.room,
                    source_file="canonical_class_sessions", location_resolution="location_resource_map")
        people = [{"display_name": "Brian Ennis", "external_ids": {"instructor_id": "lead-1"}}]
        self.sources = [bind_commitment(base, raw, people, {"209809"})]
        self.add(11, "11:30", "12:00", kind="hold")
        calculation = self.calculation(strict_source_identity=True)
        report = calculation["reports"][0]
        audit = hard_block_audit([raw], calculation["projected_sources"], calculation["reports"])
        self.assertEqual(audit["positive_hard_rows"], 1)
        self.assertEqual(audit["positive_gravity_seen_in_evaluated_windows"], 1)
        self.assertFalse(any(c["course"] == "209809" for c in report["accepted"]))
        starts = {c["start"] for c in report["accepted"] if c["course"] == "210549"}
        self.assertIn(self.at(11, "14:30"), starts)
        self.assertNotIn(self.at(11, "11:00"), starts)
        payload = publish(calculation, self.page, self.courses, self.windows, self.now,
                          lambda *_: (None, None, None, "no_routes"), lambda *_: [],
                          verified_demand_only=True)
        self.assertFalse(payload["offers"])
        self.assertNotIn(raw["canonical_session_id"], render_html(payload))
        self.assertNotIn(raw["canonical_session_id"], repr(public_selector_availability_payload(payload)))

    def test_owner_default_reserves_owner_and_verified_room_without_cloning_other_instructor(self):
        from scripts.canonical_operational_probe import bind_commitment, hard_block_audit

        self.window(11, name="Other Qualified Instructor")
        alternate_room = next(resource["resource_name"]
            for location in self.resources["locations"] for resource in location["internal_resources"]
            if resource["resource_name"].endswith("Shipyard Blvd - C"))
        raw = dict(canonical_session_id="attested-class", session_status="active",
            start_at=self.at(11, "12:00").isoformat(), end_at=self.at(11, "14:00").isoformat(),
            consumption_end_at=self.at(11, "14:30").isoformat(), catalog_course_id="209809",
            lead_instructor_id=None, lead_instructor_identity={"status": "unassigned"},
            operational_commitment_state="attested_active", canonical_recorded_registration_count=1)
        base = dict(source_event_id=raw["canonical_session_id"], resource=alternate_room,
            source_file="canonical_class_sessions", location_resolution="location_resource_map")
        owner = dict(person_id=self.policy["brian_person_id"], display_name="Brian Ennis")
        catalog = {course["course_id"]:course for course in self.courses}
        self.sources = [bind_commitment(base.copy(), raw, [owner], catalog, self.policy, lambda *_: True)]
        allocation = self.sources[0]
        self.assertTrue(allocation["source_lead_unassigned"])
        self.assertFalse(allocation["instructor_unassigned"])
        self.assertEqual(allocation["instructor_binding"], "qualified_owner_default")
        actual = self.calculation(strict_source_identity=True)
        self.assertEqual(len(actual["reports"]), 2)
        self.assertTrue(hard_block_audit([raw], actual["projected_sources"], actual["reports"])["audit_complete"])
        owner_report, other_report = actual["reports"]
        (occupied,) = owner_report["normalized_occupancy"]
        self.assertEqual((occupied["instructor"], occupied["location"]), ("Brian Ennis", alternate_room))
        self.assertEqual(other_report["normalized_occupancy"], [])
        self.assertFalse(any(c["start"] == self.at(11, "12:00") for c in owner_report["accepted"]))
        self.assertTrue(any(c["start"] == self.at(11, "12:00") for c in other_report["accepted"]))

        # Sharing the actual room must still block a different instructor.
        self.sources = [dict(allocation, resource=self.room)]
        shared = self.calculation(strict_source_identity=True)
        self.assertFalse(any(c["start"] == self.at(11, "12:00") for c in shared["reports"][1]["accepted"]))
        external = bind_commitment(base.copy(), dict(raw, operational_commitment_state="unverified_external_hard_only"),
                                   [owner], catalog, self.policy, lambda *_: True)
        self.assertTrue(external["instructor_unassigned"])
        self.assertEqual(external["kind"], "hold")

        self.sources = [bind_commitment(base.copy(), raw, [owner], catalog, self.policy, lambda *_: False)]
        self.assertTrue(self.sources[0]["source_lead_unassigned"])
        self.assertTrue(self.sources[0]["instructor_unassigned"])
        self.assertEqual(self.sources[0]["kind"], "hold")
        unresolved = self.calculation(strict_source_identity=True)
        self.assertTrue(any(row["instructor"] == "Other Qualified Instructor" and row["kind"] == "hold"
                            for row in unresolved["reports"][1]["normalized_occupancy"]))
        self.assertFalse(any(c["start"] == self.at(11, "12:00") for c in unresolved["reports"][1]["accepted"]))

    def test_verified_same_venue_intake_does_not_create_a_phantom_travel_pair(self):
        from scripts.canonical_operational_probe import bind_commitment
        from scripts.generate_dynamic_offers import normalize_location_resource

        raw_label = "910CPR,4018 Shipyard Blvd,Room B,Wilmington,NC28403"
        raw = {"location_id": "known-fk", "location_name": raw_label,
               "canonical_location_name": "910CPR Office - Shipyard Blvd",
               "booking_route": "not_authorized", "catalog_course_id": "210549",
               "start_at": self.at(11, "12:00").isoformat(),
               "end_at": self.at(11, "12:45").isoformat(),
               "operational_commitment_state": "empty", "session_status": "scheduled",
               "lead_instructor_id": "assignment",
               "lead_instructor_identity": {"status": "verified", "catalog_external_id": "42"}}
        self.add(11, "10:00", "12:00", "359474", count=1, kind="paid")
        original = dict(source_event_id="intake-case", source_file="canonical_class_sessions",
                        location=raw_label, instructor="Brian Ennis", start=raw["start_at"], end=raw["end_at"])
        self.sources.append(original)
        rejected = self.calculation()
        self.assertFalse(rejected["reports"])
        self.assertTrue(any(issue["reason"].startswith("missing directional travel rule")
                            for issue in rejected["issues"]))
        row = bind_commitment(original.copy(), raw,
                              [{"display_name": "Brian Ennis", "external_ids": {"instructor_id": "42"}}],
                              {"210549": {}})
        name, resource, ok = normalize_location_resource(row["location"], row["location"], self.resources)
        self.assertTrue(ok)
        row.update(location=name, resource=resource, location_resolution="location_resource_map")
        self.sources[-1] = row
        accepted = self.calculation()
        self.assertEqual(len(accepted["reports"]), 1)
        self.assertEqual(accepted["issues"], [])
        self.assertTrue(any(busy["id"] == "intake-case" and busy["kind"] == "hold"
                            and aware(busy["end"]) == self.at(11, "12:45")
                            for busy in accepted["reports"][0]["normalized_occupancy"]))
        self.assertFalse(row["public_direct_booking"])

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

    def test_restricted_canonical_mirror_never_admitted_even_with_public_first_match(self):
        from scripts.layered_publication_adapter import public_rejection_diagnostics
        self.windows=[]; self.coverage=[]; self.sources=[]
        self.window(11, '08:00', '18:00', next_day=False)
        self.add(11, '12:00', '14:30', cid='209809', count=1,
                 external_class_id='shared-fixture', visibility='public')
        private = dict(self.sources[0], source_event_id='restricted-fixture',
                       visibility='private', strict_canonical_commitment=True,
                       kind='paid', gravity_disposition='candidate',
                       public_direct_booking=False)
        self.sources.append(private)
        seated = dict(session_id='shared-fixture', date='2026-10-11',
                      startTime='12:00', courseId='209809', courseName='restricted-fixture',
                      offerType='seated_class', instructor='Brian Ennis')
        for visibility in ('private', 'unlisted', 'internal', 'public'):
            with self.subTest(visibility=visibility):
                private['visibility'] = visibility
                result = self.payload([seated])
                self.assertFalse(any(o['offerType']=='seated_class' for o in result['offers']))
                self.assertTrue(any(o['id']=='restricted-fixture'
                                    for report in result['layeredDiagnostics']['reports']
                                    for o in report['normalized_occupancy']))
                rejected = public_rejection_diagnostics(result['rejectedCourseStartTimes'])
                restricted = [r for r in rejected if 'nonpublic_occupied_not_joinable' in r.get('reasons', [])]
                self.assertEqual(restricted, [{'reasons': ['nonpublic_occupied_not_joinable']}])

    def test_exact_canonical_alias_privacy_preserves_occupancy_and_unrelated_sources(self):
        canonical = dict(source_file="canonical_class_sessions", source_event_id="canonical",
                         external_class_id="shared", visibility="unlisted",
                         course_id="209809", start="2026-10-11T12:00:00-04:00",
                         end="2026-10-11T14:30:00-04:00", count_available=True,
                         active_registration_count=1, gravity_disposition="candidate",
                         strict_canonical_commitment=True)
        mirror = dict(canonical, source_file="calendar", source_event_id="mirror",
                      visibility="public", strict_canonical_commitment=False,
                      public_direct_booking=True)
        unrelated = dict(mirror, source_event_id="unrelated", external_class_id="other")
        rows = [mirror, unrelated, canonical]
        before = copy.deepcopy(rows)
        for visibility in ("private", "unlisted", "internal"):
            canonical["visibility"] = visibility
            before = copy.deepcopy(rows)
            projected = project_sources(rows, {})
            self.assertEqual(rows, before)
            self.assertEqual(projected[0]["visibility"], "private")
            self.assertIs(projected[0]["public_direct_booking"], False)
            self.assertEqual(projected[1]["visibility"], "public")
            self.assertIs(projected[1]["public_direct_booking"], True)
            self.assertEqual(projected[2]["gravity_disposition"], "candidate")
            for source, original in zip(projected, rows):
                self.assertEqual((source["start"], source["end"], source["active_registration_count"]),
                                 (original["start"], original["end"], original["active_registration_count"]))

    def test_transitive_canonical_privacy_before_window_partition(self):
        from itertools import permutations
        canonical = dict(source_file="canonical_class_sessions",
                         source_event_id="canonical", external_class_id="alias-a",
                         visibility="unlisted", strict_canonical_commitment=True,
                         gravity_disposition="candidate", count_available=True,
                         active_registration_count=1)
        bridge = dict(source_file="calendar", source_event_id="alias-a",
                      external_class_id="alias-b", visibility="public",
                      public_direct_booking=True)
        tail = dict(bridge, source_event_id="alias-b", external_class_id="alias-c")
        unrelated = dict(bridge, source_event_id="other", external_class_id="other-2")
        for order in permutations([canonical, bridge, tail, unrelated]):
            before = copy.deepcopy(order)
            projected = project_sources(order, {})
            self.assertEqual(order, before)
            by_id = {row["source_event_id"]: row for row in projected}
            for identity in ("canonical", "alias-a", "alias-b"):
                self.assertIs(by_id[identity]["public_direct_booking"], False)
            self.assertIs(by_id["other"]["public_direct_booking"], True)
            self.assertEqual(by_id["canonical"]["gravity_disposition"], "candidate")

    def test_positive_count_changes_keep_occupied_edges_and_zero_does_not_free_room(self):
        row=self.add(11,'12:00','13:00',count=1)
        before=self.starts('329495');row['active_registration_count']=2
        self.assertEqual(self.starts('329495'),before)
        seated=dict(session_id=row['source_event_id'],date='2026-10-11',startTime='12:00',
            courseId='210549',courseName='existing',offerType='seated_class')
        row['active_registration_count']=0
        self.assertFalse(any(o.get('offerType')=='seated_class' for o in self.payload([seated])['offers']))
        self.assertEqual(self.starts('329495'),before)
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
        self.assertGreater(payload['windowGenerationReasonCounts'].get('anchored_day_requires_attached_offer', 0), 0)
        self.assertNotIn('anchored_day_requires_attached_offer',payload['rejectionReasonCounts'])

    def test_private_occupied_interval_keeps_same_course_available_elsewhere(self):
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
        self.assertTrue(any(o['startTime']<'12:00' for o in day))
        self.assertTrue(any(o['startTime']>='20:00' for o in day))
        self.assertFalse(any(o['offerType']=='seated_class' for o in day))
        self.assertFalse(any('12:00'<=o['startTime']<'14:30' for o in day))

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

    def test_clear_day_offers_all_qualified_courses_at_every_half_hour(self):
        # Owner doctrine #16: an open ten-hour qualified window does not
        # automatically thin a course's valid starts to an hourly cadence.
        self.windows=[]; self.coverage=[]; self.sources=[]
        self.window(11, '08:00', '18:00', next_day=False)
        report = self.calculation()['reports'][0]
        for course in self.courses:
            cid = course['course_id']
            last = 18 if course['kind'] == 'skills' else 15
            expected = {(self.at(11, '08:00') + timedelta(minutes=30*i)).strftime('%H:%M')
                        for i in range(last+1)}
            with self.subTest(cid=cid):
                calculated = {aware(c['start']).strftime('%H:%M') for c in report['accepted'] if c['course'] == cid}
                self.assertEqual(calculated, expected)
                self.assertEqual(self.starts(cid, day=11), expected)
        self.assertTrue(all(x['step_minutes'] == 30
            for report in self.calculation()['reports']
            for x in report['free_intervals']))


    def test_offset_clear_window_preserves_half_hour_route_guards(self):
        # A clear evening may start on a half-hour, not just an hour.
        self.windows=[]; self.coverage=[]; self.sources=[]
        self.window(11, '18:30', '23:30', next_day=False)
        self.policy['slot_minutes'] = 30
        calc = self.calculation()
        candidates = {(c['course'], aware(c['start']).strftime('%H:%M'))
                      for r in calc['reports'] for c in r['accepted']}
        self.assertIn(('329495', '19:00'), candidates)
        self.assertIn(('210549', '19:00'), candidates)
        self.assertIn(('359474', '19:00'), candidates)

        def route(window, start, cid):
            if cid == '329495' and start.strftime('%H:%M') == '19:00':
                return None, None, None, 'no_matching_appointment_container'
            return ('fixture-day', 'fixture-container',
                    f'https://fixture.test/enroll?appointmentDayId=fixture-day&courseId={cid}&startTime={start:%H:%M}', None)

        payload = publish(calc, self.page, self.courses, self.windows, self.now,
                          route, lambda *args: [])
        feed = public_selector_availability_payload(payload)
        rows = {(c['courseId'], t['startTime'])
                for d in feed['dates'] for t in d['startTimes'] for c in t['courses']}
        self.assertNotIn(('329495', '19:00'), rows)
        self.assertIn(('329495', '18:30'), rows)
        self.assertIn(('329495', '19:30'), rows)
        self.assertIn(('210549', '19:00'), rows)
        self.assertIn(('359474', '19:00'), rows)
        self.assertIn('missing_owned_appointment_url', payload['rejectionReasonCounts'])

    def test_overnight_full_offer_preserves_next_date_end_and_free_day_grid(self):
        self.add(11,'20:00','21:30','359474')
        self.windows[0]['end']=self.at(12,'06:00').isoformat()
        self.coverage[0]['end']=self.windows[0]['end']
        full=[o for o in self.payload()['offers'] if o['courseId']=='209809' and o['startTime']=='21:30'][0]
        self.assertTrue(full['occupiedUntil'].startswith('2026-10-12T00:00'))
        self.sources=[]
        self.assertIn('00:00',self.starts('210549'))
        self.assertIn('00:30',self.starts('210549'))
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

    def test_finalizer_isolates_invalid_scoped_leases_and_compares_instants(self):
        now = aware("2026-10-05T16:00:00Z")
        payload = self.payload()
        sample = payload["offers"][0]
        deadlines = ["2026-10-05T16:05:00Z", "2026-10-05T12:10:00-04:00",
                     "invalid", 123, True, "2026-10-05T16:30:00",
                     None, "", "2026-10-05T16:00:00Z", "2026-10-05T15:59:59Z"]
        rows = [dict(sample, date="2026-10-11", startTime=f"{8+i:02d}:00",
                     offerType="dynamic_appointment", validUntil=value)
                for i, value in enumerate(deadlines)]
        seated = dict(sample, date="2026-10-11", startTime="18:00",
                      offerType="seated_class", validUntil=None)
        payload["offers"] = rows + [seated]
        before = copy.deepcopy(payload)
        result = finalize(payload, now)
        self.assertEqual(payload, before)
        self.assertEqual([o["startTime"] for o in result["offers"]],
                         ["08:00", "09:00", "18:00"])
        self.assertEqual(result["validUntil"], "2026-10-05T16:10:00+00:00")
        self.assertEqual(len(result["dates"][0]["startTimes"]), 3)
        self.assertEqual(result["counts"]["publicSelectableOfferCount"], 3)
        self.assertGreaterEqual(len(result["rejectedCourseStartTimes"]), 8)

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

    def test_public_clock_guard_precedes_route_lookup_in_both_modes(self):
        from zoneinfo import ZoneInfo
        zone = ZoneInfo("America/New_York")
        base = self.calculation()
        report = base["reports"][0]
        sample = next(row for row in report["accepted"] if row["course"] == "210549")
        cases = [
            ("fall-first", datetime(2026,11,1,1,0,tzinfo=zone,fold=0), "2026-11-01T02:00:00-05:00", False),
            ("fall-second", datetime(2026,11,1,1,0,tzinfo=zone,fold=1), "2026-11-01T02:00:00-05:00", False),
            ("fall-cross", "2026-11-01T00:30:00-04:00", "2026-11-01T02:30:00-05:00", False),
            ("spring-gap", datetime(2027,3,14,2,0,tzinfo=zone), "2027-03-14T04:00:00-04:00", False),
            ("spring-cross", "2027-03-14T01:30:00-05:00", "2027-03-14T03:30:00-04:00", False),
            ("fall-after", "2026-11-01T03:00:00-05:00", "2026-11-01T04:00:00-05:00", True),
            ("spring-after", "2027-03-14T03:00:00-04:00", "2027-03-14T04:00:00-04:00", True),
        ]
        for strict in (False, True):
            for label, start, end, permitted in cases:
                with self.subTest(strict=strict, case=label):
                    start, end = aware(start), aware(end)
                    calc = copy.deepcopy(base)
                    calc["reports"] = [dict(report, accepted=[dict(sample, start=start,
                        instruction_end=end, end=end)], rejected=[])]
                    route_calls = []
                    def route(w, s, c):
                        route_calls.append((s,c))
                        return "day", "container", "https://fixture.test/enroll", None
                    payload = publish(calc, self.page, self.courses, self.windows, self.now,
                        route, lambda *_: [], verified_demand_only=strict)
                    self.assertEqual(bool(route_calls), permitted)
                    self.assertEqual(bool(payload["offers"]), permitted)
                    if not permitted:
                        self.assertEqual(payload["rejectionReasonCounts"].get(
                            "unrepresentable_public_clock_interval"), 1)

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


if __name__=='__main__':unittest.main()
