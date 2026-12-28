import json
import unittest
from datetime import datetime
from pathlib import Path
from scripts.layered_selector_adapter import build_shadow

ROOT = Path(__file__).resolve().parents[1]


class LayeredAdapterTests(unittest.TestCase):
    def setUp(self):
        self.policy = json.loads((ROOT/'data/config/layered_scheduling_policy.json').read_text())
        self.policy['automatic_travel_buffers'] = True  # Explicit legacy-route fixtures.
        self.resources = json.loads((ROOT/'data/config/location_resource_map.json').read_text())
        self.window = dict(instructor_name='Brian Ennis', person_id=self.policy['brian_person_id'],
                           location_name=':: Wilmington; Shipyard Blvd',
                           source_availability_window='real-declared-instructor-window')
        self.courses = [dict(course_id=cid, course_family=family, kind=kind)
                        for cid, family, kind in [('210549','BLS','skills'),('209808','Heartsaver','skills'),
                                                  ('209806','BLS','full'),('209809','Heartsaver','full'),
                                                  ('209818','ACLS','skills')]]
        self.busy = []

    def at(self, clock, day=10):
        return datetime.fromisoformat(f'2026-10-{day:02d}T{clock}:00-04:00')

    def add(self, start, end, cid='210549', **extra):
        self.busy.append(dict(start=self.at(start), end=self.at(end), instructor='Brian',
            course_id=cid, resource=self.policy['primary_resource'],
            location_resolution='location_resource_map', source_file='canonical_class_sessions',
            source_event_id='real-'+start, **extra))

    def report(self, start='00:00', end='00:00', end_day=11):
        return build_shadow([self.window], self.busy, self.courses, self.policy, self.resources,
            self.at('00:00',1), lambda w:(self.at(start),self.at(end,end_day)),
            lambda w,c:False)  # Brian's owner rule applies across skills/full.

    def starts(self, report, cid='210549'):
        return {c['start'].astimezone(self.at('00:00').tzinfo).strftime('%H:%M')
                for c in report['accepted'] if c['course']==cid}

    def test_verified_qualification_is_scoped_to_complete_instructor_window(self):
        windows = [
            dict(self.window, instructor_name='Synthetic Instructor', person_id='synthetic',
                 source_availability_window='qualified', span=(self.at('08:00'), self.at('10:00'))),
            dict(self.window, instructor_name='Synthetic Instructor', person_id='synthetic',
                 source_availability_window='not-qualified', span=(self.at('09:30'), self.at('13:00'))),
        ]
        report = build_shadow(windows, [], self.courses, self.policy, self.resources,
            self.at('00:00', 1), lambda w: w['span'],
            lambda w, c: w['source_availability_window'] == 'qualified' and c['course_id'] == '210549',
            verified_demand_only=True)
        self.assertEqual(self.starts(report), {'08:00', '08:30', '09:00'})
        self.assertTrue(any(c['course'] == '210549' and
            'instructor_not_qualified' in c['reasons'] for c in report['rejected']))
        self.assertFalse(any(c['course'] != '210549' for c in report['accepted']))

    def test_verified_gravity_uses_instruction_date_not_physical_bounds(self):
        from scripts.layered_scheduling_engine import run
        from zoneinfo import ZoneInfo
        zone = ZoneInfo('America/New_York')
        fixture = dict(name='synthetic-instruction-day', now='2026-12-01T00:00:00Z',
            policy=dict(business_timezone='America/New_York', shared_room_edges=False,
                        slot_minutes=30, cleanup_minutes=0,
                        directional_travel_on_relevant_side=True,
                        require_verified_seated_projection=True, location_capacity_one=True),
            courses={'skills': dict(family='BLS', kind='skills', duration_minutes=60)},
            capabilities={'Instructor': ['skills']},
            room_availability=[dict(id='room', location='site', capacity=1,
                start='2026-12-10T21:00:00-05:00', end='2026-12-11T05:00:00-05:00')],
            instructor_availability=[dict(id='instructor', instructor='Instructor',
                locations=['site'], start='2026-12-10T21:00:00-05:00', end='2026-12-11T05:00:00-05:00')],
            sources=[dict(id='occupied', instructor='Instructor', location='site',
                kind='paid', course='skills', headcount=1, capacity=1,
                start='2026-12-10T23:30:00-05:00', end='2026-12-11T01:30:00-05:00',
                instruction_start='2026-12-11T00:00:00-05:00')])
        result = run(fixture)
        observed = {(c['start'].astimezone(zone).strftime('%d %H:%M'), c['mode'])
                    for c in result['accepted']}
        self.assertEqual(observed, {('10 21:00','free'), ('10 21:30','free'),
                                    ('10 22:00','free'), ('10 22:30','free'),
                                    ('11 01:30','barnacle')})
        # Independent instructional gravity must not require a global change
        # to seated admission, and an explicit restriction always wins.
        fixture['policy'].update(require_verified_seated_projection=False,
                                 canonical_instruction_gravity=True)
        fixture['sources'][0].update(capacity=3, seated_projection_eligible=False)
        separate = run(fixture)
        self.assertEqual({(c['start'].astimezone(zone).strftime('%d %H:%M'), c['mode'])
                          for c in separate['accepted']}, observed)
        self.assertFalse(separate['seated_offers'])
        self.assertFalse(any(c['mode'] == 'existing_seated'
                             for c in separate['customer_options']))
        self.assertEqual(separate['normalized_occupancy'][0]['kind'], 'paid')
        # Existing legacy inputs without an explicit restriction retain their
        # prior engine admission semantics; the publisher still guards routes.
        del fixture['sources'][0]['seated_projection_eligible']
        self.assertEqual(len(run(fixture)['seated_offers']), 1)
        fixture['policy'].update(require_verified_seated_projection=True,
                                 canonical_instruction_gravity=False)
        self.assertFalse(run(fixture)['seated_offers'])
        occupied_start = datetime.fromisoformat(fixture['sources'][0]['start'])
        occupied_end = datetime.fromisoformat(fixture['sources'][0]['end'])
        self.assertTrue(all(c['end'] <= occupied_start or c['start'] >= occupied_end
                            for c in result['accepted']))
        # The instruction date still governs a split window that does not
        # intersect the occupied interval; no arbitrary starts later that day.
        for key in ('room_availability','instructor_availability'):
            fixture[key][0].update(start='2026-12-11T02:00:00-05:00',
                                   end='2026-12-11T05:00:00-05:00')
        self.assertEqual(run(fixture)['accepted'], [])

    def test_verified_gravity_midnight_cleanup_and_merged_instruction_days(self):
        from scripts.layered_scheduling_engine import run
        from zoneinfo import ZoneInfo
        zone = ZoneInfo('America/New_York')
        fixture = dict(name='synthetic-cleanup-day', now='2026-12-01T00:00:00Z',
            policy=dict(business_timezone='America/New_York', shared_room_edges=False,
                        slot_minutes=30, cleanup_minutes=0,
                        directional_travel_on_relevant_side=True,
                        require_verified_seated_projection=True, location_capacity_one=True),
            courses={'skills': dict(family='BLS', kind='skills', duration_minutes=60)},
            capabilities={'Instructor': ['skills']},
            room_availability=[dict(id='room', location='site', capacity=1,
                start='2026-12-10T21:00:00-05:00', end='2026-12-11T05:00:00-05:00')],
            instructor_availability=[dict(id='instructor', instructor='Instructor',
                locations=['site'], start='2026-12-10T21:00:00-05:00',
                end='2026-12-11T05:00:00-05:00')],
            sources=[dict(id='first', instructor='Instructor', location='site',
                kind='paid', course='skills', headcount=1, capacity=1,
                start='2026-12-10T22:00:00-05:00', end='2026-12-11T00:30:00-05:00',
                instruction_start='2026-12-10T22:30:00-05:00')])
        def observed(result):
            return {(c['start'].astimezone(zone).strftime('%d %H:%M'), c['mode'])
                    for c in result['accepted']}
        # Cleanup on the next day must still block physical occupancy without
        # making the next instructional day an anchored day.
        self.assertEqual(observed(run(fixture)), {('10 21:00', 'barnacle'),
            ('11 00:30', 'free'), ('11 01:00', 'free'), ('11 01:30', 'free'),
            ('11 02:00', 'free'), ('11 02:30', 'free'), ('11 03:00', 'free'),
            ('11 03:30', 'free'), ('11 04:00', 'free')})
        # Two physically contiguous classes with distinct instructional dates
        # must constrain both dates even though they form one physical block.
        fixture['sources'].append(dict(fixture['sources'][0], id='second',
            start='2026-12-11T00:30:00-05:00', end='2026-12-11T01:30:00-05:00',
            instruction_start='2026-12-11T00:30:00-05:00'))
        self.assertEqual(observed(run(fixture)),
                         {('10 21:00', 'barnacle'), ('11 01:30', 'barnacle')})

    def test_layered_edges_follow_business_day_not_intersection_utc_date(self):
        from scripts.layered_scheduling_engine import run
        def fixture(start, end, anchor_start, anchor_end):
            return dict(name='synthetic-local-day', now='2026-12-01T00:00:00Z',
                policy=dict(business_timezone='America/New_York', shared_room_edges=True,
                            slot_minutes=30, cleanup_minutes=0,
                            directional_travel_on_relevant_side=True),
                courses={'skills': dict(family='BLS', kind='skills', duration_minutes=60)},
                capabilities={'Instructor': ['skills']},
                room_availability=[dict(id='room', location='site', capacity=1,
                                        start=start, end=end)],
                instructor_availability=[dict(id='instructor', instructor='Instructor',
                                              locations=['site'], start=start, end=end)],
                sources=[dict(id='occupied', instructor='Instructor', location='site',
                              kind='seated', course='skills', headcount=1, capacity=1,
                              start=anchor_start, end=anchor_end)])
        # 19:00 Eastern is midnight UTC, but is on the same business day.
        same = run(fixture('2026-12-10T09:00:00-05:00', '2026-12-10T19:00:00-05:00',
                           '2026-12-10T19:00:00-05:00', '2026-12-10T20:00:00-05:00'))
        self.assertEqual([(row['mode'], row['start'].isoformat()) for row in same['accepted']],
                         [('barnacle', '2026-12-10T23:00:00+00:00')])
        # The next local day shares a UTC date with this window, but has no gravity here.
        following = run(fixture('2026-12-10T18:00:00-05:00', '2026-12-10T23:00:00-05:00',
                                '2026-12-11T00:00:00-05:00', '2026-12-11T01:00:00-05:00'))
        self.assertEqual(len(following['accepted']), 9)
        self.assertTrue(all(row['mode'] == 'free' for row in following['accepted']))
        self.assertEqual(following['accepted'][-1]['start'].isoformat(), '2026-12-11T03:00:00+00:00')

    def test_single_layered_window_gravity_is_local_start_day(self):
        from scripts.layered_scheduling_engine import run
        from zoneinfo import ZoneInfo
        zone = ZoneInfo('America/New_York')
        def local(day, clock):
            return f'2026-12-{day:02d}T{clock}:00-05:00'
        def fixture(start, end, anchor_start, anchor_end, shared):
            return dict(name='synthetic-overnight-local-start-day',
                now='2026-12-01T00:00:00Z',
                policy=dict(business_timezone='America/New_York',
                            shared_room_edges=shared, slot_minutes=30,
                            cleanup_minutes=0, directional_travel_on_relevant_side=True,
                            location_capacity_one=True),
                courses={'skills': dict(family='BLS', kind='skills', duration_minutes=60)},
                capabilities={'Instructor': ['skills']},
                room_availability=[dict(id='room', location='site', capacity=1,
                                        start=start, end=end)],
                instructor_availability=[dict(id='instructor', instructor='Instructor',
                                              locations=['site'], start=start, end=end)],
                sources=[dict(id='occupied', instructor='Instructor', location='site',
                              kind='seated', course='skills', headcount=1, capacity=1,
                              start=anchor_start, end=anchor_end)])
        clear_next = [(f'11 {h:02d}:{m:02d}', 'free')
                      for h, m in [(0,0),(0,30),(1,0),(1,30),(2,0),(2,30),(3,0),(3,30),(4,0)]]
        clear_prior = [(f'10 {clock}', 'free') for clock in ('22:00','22:30','23:00','23:30')]
        scenarios = [
            ('prior-anchor', local(10,'18:00'), local(11,'05:00'),
             local(10,'19:00'), local(10,'20:00'),
             [('10 18:00','barnacle'),('10 20:00','barnacle')] + clear_next),
            ('following-anchor', local(10,'22:00'), local(11,'05:00'),
             local(11,'02:00'), local(11,'03:00'),
             clear_prior + [('11 01:00','barnacle'),('11 03:00','barnacle')]),
            ('clear-day-touching-edge', local(10,'22:00'), local(11,'05:00'),
             local(11,'00:30'), local(11,'01:30'),
             clear_prior + [('11 01:30','barnacle')]),
            ('straddling-anchor', local(10,'21:00'), local(11,'03:00'),
             local(10,'23:30'), local(11,'00:30'),
             [('10 22:30','barnacle'),('11 00:30','barnacle')]),
        ]
        for shared in (False, True):
            for name, start, end, anchor_start, anchor_end, expected in scenarios:
                with self.subTest(shared_room_edges=shared, scenario=name):
                    report = run(fixture(start, end, anchor_start, anchor_end, shared))
                    actual = [(row['start'].astimezone(zone).strftime('%d %H:%M'),
                               row['mode']) for row in report['accepted']]
                    self.assertEqual(actual, expected)
                    self.assertEqual(len(report['layered_windows']), 1)
                    for row in report['accepted']:
                        self.assertEqual((row['end']-row['start']).total_seconds(), 3600)
                        self.assertTrue(row['end'] <= datetime.fromisoformat(anchor_start)
                                        or row['start'] >= datetime.fromisoformat(anchor_end))
                        self.assertEqual(row['source_ids'], ['occupied'] if row['mode']=='barnacle' else [])

        # Fall-back repeats the 01:00 hour; compare UTC instants, not ambiguous
        # wall-clock labels. The clear day remains physically continuous.
        for shared in (False, True):
            with self.subTest(shared_room_edges=shared, scenario='fall-back'):
                data = fixture('2026-10-31T22:00:00-04:00', '2026-11-01T04:00:00-05:00',
                               '2026-10-31T22:30:00-04:00', '2026-10-31T23:30:00-04:00', shared)
                data['now'] = '2026-10-01T00:00:00Z'
                report = run(data)
                actual = [(row['start'].isoformat(), row['mode']) for row in report['accepted']]
                expected = [('2026-11-01T03:30:00+00:00','barnacle')] + [
                    (f'2026-11-01T{h:02d}:{m:02d}:00+00:00','free')
                    for h, m in [(4,0),(4,30),(5,0),(5,30),(6,0),(6,30),(7,0),(7,30),(8,0)]]
                self.assertEqual(actual, expected)

    def test_strict_transition_origin_tracks_actual_unassigned_copy(self):
        from scripts.layered_scheduling_engine import MissingDirectionalTravel
        self.add('12:00','13:00', strict_canonical_commitment=True,
                 gravity_disposition='unresolved_instructor', instructor_unassigned=True)
        self.busy[0].update(instructor='Unknown', resource=None,
                            location_resolution='unresolved', location='synthetic offsite',
                            kind='hold')
        with self.assertRaises(MissingDirectionalTravel) as caught:
            build_shadow([self.window], self.busy, self.courses, self.policy, self.resources,
                         self.at('00:00',1), lambda w:(self.at('08:00'),self.at('18:00')),
                         lambda w,c:True, verified_demand_only=True)
        self.assertEqual(caught.exception.origin_categories,
                         (('canonical_hard_only', 'physical_label_unresolved', 'unassigned_copy'),))
        # An explicit time-only blocker still reserves its interval, without a physical trip.
        self.busy[0]['availability_location_mode'] = 'instructor_time_only'
        result = build_shadow([self.window], self.busy, self.courses, self.policy, self.resources,
                              self.at('00:00',1), lambda w:(self.at('08:00'),self.at('18:00')),
                              lambda w,c:True, verified_demand_only=True)
        self.assertTrue(result['normalized_occupancy'])
        self.assertFalse(any(c['start'] < self.at('13:00') and c['end'] > self.at('12:00')
                             for c in result['accepted']))

    def test_actual_source_identity_and_growth_both_skills_at_each_edge(self):
        self.add('12:00','13:00')
        for cid in ['210549','209808']:
            self.assertEqual(self.starts(self.report(),cid),{'11:00','13:00'})
        self.add('13:00','14:00','209808')
        self.assertEqual(self.starts(self.report()),{'11:00','14:00'})
        self.add('11:00','12:00')
        self.assertEqual(self.starts(self.report()),{'10:00','14:00'})
        self.add('14:00','16:30','209809')
        self.assertEqual(self.starts(self.report()),{'10:00','16:30'})

    def test_equivalent_utc_and_local_booking_has_one_anchor_and_real_edges(self):
        from scripts.generate_dynamic_offers import parse_dt
        self.add('12:00', '13:00', active_registration_count=1)
        mirrored = dict(self.busy[0], source_event_id='enrollware:real-12:00',
                        start=parse_dt('2026-10-10T16:00:00Z'),
                        end=parse_dt('2026-10-10T17:00:00Z'))
        self.busy.append(mirrored)
        report = self.report()
        self.assertEqual(len(report['normalized_occupancy']), 1)
        self.assertEqual(len(report['seated_offers']), 1)
        self.assertEqual(self.starts(report), {'11:00', '13:00'})
        for offer in report['accepted']:
            self.assertEqual(offer['source_ids'], ['real-12:00'])

    def test_utc_conversion_preserves_eastern_winter_and_dst_clock(self):
        from scripts.generate_dynamic_offers import parse_dt
        for utc, local in [('2026-01-10T17:00:00Z', '2026-01-10T12:00:00'),
                           ('2026-07-10T16:00:00Z', '2026-07-10T12:00:00')]:
            self.assertEqual(parse_dt(utc), datetime.fromisoformat(local))
        self.assertEqual(parse_dt('2026-10-10T12:00:00'), self.at('12:00').replace(tzinfo=None))

    def test_oct10_actual_full_interval_and_edges(self):
        self.add('14:00','16:30','209809',active_registration_count=1)
        for cid in ['210549','209808']:
            self.assertEqual(self.starts(self.report(),cid),{'13:00','16:30'})
        self.assertEqual(self.starts(self.report(),'209818'),{'13:00','16:30'})

    def test_brian_all_skills_keeps_advanced_full_courses_excluded(self):
        self.courses.extend([dict(course_id='advanced-full',course_family='PALS',kind='full'),
                             dict(course_id='pals-skills',course_family='PALS',kind='skills')])
        self.add('12:00','13:00',active_registration_count=1)
        self.assertEqual(self.starts(self.report(),'pals-skills'),{'11:00','13:00'})
        self.assertFalse(self.starts(self.report(),'advanced-full'))

    def test_synthetic_advanced_qualification_and_duration_on_clear_day(self):
        # Test-only course durations and instructor identity; no production
        # authorization, availability or duration policy is inferred here.
        ids = [(family + '-' + variant, family, kind)
               for family in ('ACLS', 'PALS')
               for variant, kind in (('initial', 'full'), ('renewal', 'full'),
                                     ('heartcode', 'skills'), ('skills-only', 'skills'))]
        courses = [dict(course_id=cid, course_family=family, kind=kind)
                   for cid, family, kind in ids]
        policy = dict(self.policy, course_duration_overrides={
            cid: dict(instruction_minutes=240 if kind == 'full' else 90,
                      cleanup_minutes=30 if kind == 'full' else 15,
                      evidence='synthetic test fixture only')
            for cid, _, kind in ids})
        window = dict(self.window, instructor_name='Synthetic advanced instructor',
                      person_id='synthetic-advanced', source_availability_window='synthetic')
        def report(end, qualified):
            return build_shadow([window], [], courses, policy, self.resources,
                self.at('00:00', 1), lambda w: (self.at('08:00'), self.at(end)),
                qualified, verified_demand_only=True)
        full = report('18:00', lambda w, c: True)
        for cid, _, kind in ids:
            with self.subTest(course=cid):
                expected_last = '13:30' if kind == 'full' else '16:00'
                expected_count = 12 if kind == 'full' else 17
                starts = self.starts(full, cid)
                self.assertEqual(len(starts), expected_count)
                self.assertEqual(min(starts), '08:00')
                self.assertEqual(max(starts), expected_last)
        short = report('10:00', lambda w, c: True)
        for cid, _, kind in ids:
            self.assertEqual(self.starts(short, cid), set() if kind == 'full' else {'08:00'})
        wrong = report('18:00', lambda w, c: False)
        self.assertEqual(wrong['accepted'], [])
        self.assertTrue(wrong['rejected'])
        self.assertTrue(all('instructor_not_qualified' in c['reasons']
                            for c in wrong['rejected']))
        scoped = report('18:00', lambda w, c: c['course_family'] == 'ACLS')
        for cid, family, _ in ids:
            self.assertEqual(bool(self.starts(scoped, cid)), family == 'ACLS')

    def test_missing_advanced_window_retains_private_occupancy(self):
        # All windows and course durations here are synthetic. Absence of
        # declared availability must not become a fabricated course offer.
        courses = [dict(course_id='synthetic-acls', course_family='ACLS', kind='full'),
                   dict(course_id='synthetic-pals', course_family='PALS', kind='full'),
                   dict(course_id='210549', course_family='BLS', kind='skills')]
        policy = dict(self.policy, course_duration_overrides={
            cid: dict(instruction_minutes=240, cleanup_minutes=30,
                      evidence='synthetic fixture only')
            for cid in ('synthetic-acls', 'synthetic-pals')})
        advanced = dict(self.window, instructor_name='Synthetic advanced instructor',
                        person_id='synthetic-advanced',
                        source_availability_window='advanced-window')
        basic = dict(self.window, instructor_name='Synthetic basic instructor',
                     person_id='synthetic-basic',
                     source_availability_window='basic-window')
        occupied = [dict(start=self.at('12:00'), end=self.at('16:30'),
            instructor=advanced['instructor_name'], course_id='synthetic-acls',
            kind='paid', resource=policy['primary_resource'],
            location_resolution='location_resource_map',
            source_event_id='synthetic-private-advanced', visibility='unlisted',
            operational_has_active_seat=True, public_direct_booking=False)]
        def calculate(windows, busy):
            return build_shadow(windows, busy, courses, policy, self.resources,
                self.at('00:00', 1), lambda w: (self.at('08:00'), self.at('18:00')),
                lambda w,c: c['course_family'] == 'BLS' or w is advanced,
                verified_demand_only=True)
        # No intersections is the engine's explicit fail-closed contract;
        # there is no report to inspect when all availability is absent.
        with self.assertRaisesRegex(ValueError, 'no room/instructor intersections; no offers'):
            calculate([], occupied)
        # An unrelated available instructor makes the report observable without
        # inventing an advanced instructor window. The shared room remains busy.
        missing = calculate([basic], occupied)
        self.assertFalse(self.starts(missing, 'synthetic-acls'))
        self.assertFalse(self.starts(missing, 'synthetic-pals'))
        self.assertEqual(missing['seated_offers'], [])
        self.assertEqual(len(missing['normalized_occupancy']), 1)
        self.assertEqual(missing['normalized_occupancy'][0]['kind'], 'paid')
        self.assertEqual(missing['normalized_occupancy'][0]['end'], self.at('16:30'))
        self.assertTrue(all(c['end'] <= self.at('12:00') or
                            c['start'] >= self.at('16:30')
                            for c in missing['accepted']))
        unrelated = calculate([basic], [])
        self.assertTrue(self.starts(unrelated, '210549'))
        self.assertFalse(self.starts(unrelated, 'synthetic-acls'))
        self.assertFalse(self.starts(unrelated, 'synthetic-pals'))
        positive = calculate([advanced], [])
        self.assertTrue(self.starts(positive, 'synthetic-acls'))
        self.assertTrue(self.starts(positive, 'synthetic-pals'))
        blocked = calculate([advanced], occupied)
        self.assertEqual(blocked['seated_offers'], [])
        self.assertTrue(all(c['end'] <= self.at('12:00') or
                            c['start'] >= self.at('16:30')
                            for c in blocked['accepted']))

    def test_strict_advanced_duration_gate_preserves_occupancy_and_other_courses(self):
        catalog = json.loads((ROOT/'data/config/course_catalog.json').read_text())['courses']
        advanced = [row for row in catalog if row.get('family') in {'ACLS', 'PALS'}]
        ids = {str(row['course_id']) for row in advanced}
        courses = advanced + [dict(course_id='210549', course_family='BLS', kind='skills')]
        window = dict(self.window, instructor_name='Synthetic Instructor', person_id='synthetic')
        def report(busy, overrides):
            policy = dict(self.policy, course_duration_overrides=overrides)
            return build_shadow([window], busy, courses, policy, self.resources,
                self.at('00:00',1), lambda w:(self.at('08:00'),self.at('18:00')),
                lambda w,c:True, verified_demand_only=True)
        clear = report([], {})
        self.assertEqual(set(clear['withheld_prospective_duration_courses']), ids)
        self.assertTrue(clear['accepted'])
        self.assertEqual({c['course'] for c in clear['candidates']}, {'210549'})
        self.assertIn('prospective_duration_unverified', clear['window_generation_reasons'])
        occupied = [dict(start=self.at('12:00'), end=self.at('16:30'),
            instructor='Synthetic Instructor', course_id='209818', kind='paid',
            resource=self.policy['primary_resource'], location_resolution='location_resource_map',
            source_event_id='synthetic-private', visibility='private',
            operational_has_active_seat=True, public_direct_booking=False)]
        anchored = report(occupied, {'209818': dict(instruction_minutes=120,
            cleanup_minutes=0, evidence='   ')})
        self.assertEqual(set(anchored['withheld_prospective_duration_courses']), ids)
        self.assertEqual(anchored['normalized_occupancy'][0]['end'], self.at('16:30'))
        self.assertEqual(anchored['normalized_occupancy'][0]['kind'], 'paid')
        self.assertFalse(anchored['seated_offers'])
        self.assertEqual({c['course'] for c in anchored['candidates']}, {'210549'})
        self.assertTrue(anchored['accepted'])
        self.assertTrue(all(c['mode']=='barnacle' and
            (c['end'] <= self.at('12:00') or c['start'] >= self.at('16:30'))
            for c in anchored['accepted']))
        allowed = report([], {'209818': dict(instruction_minutes=240,
            cleanup_minutes=30, evidence='synthetic exact profile only')})
        self.assertEqual(set(allowed['withheld_prospective_duration_courses']), ids-{'209818'})
        self.assertEqual(max(self.starts(allowed,'209818')), '13:30')

    def test_strict_advanced_full_uses_explicit_consumption_rules_not_bls_default(self):
        from scripts.layered_selector_adapter import advanced_full_rule_profile
        catalog = {str(c["course_id"]): c for c in
                   json.loads((ROOT/'data/config/course_catalog.json').read_text())['courses']}
        rules = {str(c["course_id"]): c for c in
                 json.loads((ROOT/'data/inventory/course_consumption_rules.json').read_text())['rules']}
        ids = {'241108', '209818', '209805', '251496'}
        courses = [{**catalog[cid], **rules[cid]} for cid in sorted(ids)]
        window = dict(self.window, instructor_name='Synthetic advanced instructor',
                      person_id='synthetic-advanced', source_availability_window='strict-rule-fixture')
        def report(rows, busy=(), overrides=None):
            return build_shadow([window], list(busy), rows,
                dict(self.policy, course_duration_overrides=overrides or {}),
                self.resources, self.at('00:00', 1),
                lambda w: (self.at('13:00'), self.at('18:00')),
                lambda w,c: True, verified_demand_only=True)
        clear = report(courses)
        self.assertEqual(clear['withheld_prospective_duration_courses'], [])
        for course in courses:
            cid = str(course['course_id'])
            with self.subTest(course=cid):
                profile = advanced_full_rule_profile(course)
                self.assertEqual(profile['instruction_minutes'], 240)
                self.assertEqual(self.starts(clear, cid), {'13:00','13:30','14:00'})
                self.assertTrue(all(c['duration_minutes'] == 240
                                    for c in clear['accepted'] if c['course'] == cid))
                for change in (
                    dict(duration_minutes=150),
                    dict(minimum_reservation_block_minutes=239),
                    dict(minimum_reservation_block_minutes=255),
                    dict(requires_contiguous_block=False),
                    dict(overlapping_allowed=True),
                    dict(maximum_parallel_sessions=2),
                    dict(blended_classroom_skills='blended'),
                    dict(delivery_type='BL'),
                    dict(course_family='BLS'),
                ):
                    self.assertIsNone(advanced_full_rule_profile(dict(course, **change)))
                for minutes in (120, 150, 239):
                    denied = report([course], overrides={cid: dict(
                        instruction_minutes=minutes, cleanup_minutes=0,
                        evidence='synthetic undersized override')})
                    self.assertIn(cid, denied['withheld_prospective_duration_courses'])
                    self.assertFalse(self.starts(denied, cid))
        # A late, independent hard interval must veto the entire 240-minute
        # choice, including the part beyond the old 150-minute fallback.
        busy = dict(start=self.at('16:45'), end=self.at('17:15'),
                    instructor=window['instructor_name'], kind='commitment',
                    resource=self.policy['primary_resource'],
                    location_resolution='location_resource_map',
                    source_file='synthetic_calendar_block', source_event_id='late-block')
        blocked = report(courses, [busy])
        self.assertFalse(blocked['accepted'])
        self.assertEqual(len(blocked['normalized_occupancy']), 1)

    def test_empty_day_includes_midnight_and_tight_intervals(self):
        self.assertIn('00:00',self.starts(self.report()))
        self.assertIn('23:00',self.starts(self.report()))
        self.assertEqual(self.starts(self.report('03:30','04:30',10)),{'03:30'})

    def test_heartsaver_cpr_aed_uses_90_plus_15_at_real_edges(self):
        self.courses.append(dict(course_id='344085', course_family='Heartsaver', kind='full'))
        self.add('12:00','13:00')
        offers=[c for c in self.report()['accepted'] if c['course']=='344085']
        self.assertEqual(self.starts(self.report(),'344085'), {'10:15','13:00'})
        self.assertTrue(all(c['duration_minutes']==105 for c in offers))
        self.assertEqual(self.starts(self.report(),'209806'), {'09:30','13:00'})

    def test_real_room_reservation_blocks_and_no_automatic_room_c(self):
        self.add('12:00','13:00')
        self.add('13:00','14:00',source_file_override='calendar')
        self.busy[-1]['source_file']='live_availability_snapshot.blocked[1]'
        self.busy[-1]['instructor']='another instructor'
        self.assertEqual(self.starts(self.report()),{'11:00'})
        self.assertTrue(all(c['location']==self.policy['primary_resource'] for c in self.report()['accepted']))

    def test_manual_travel_reserves_calendar_blocks_without_requiring_routes(self):
        production = json.loads((ROOT/'data/config/layered_scheduling_policy.json').read_text())
        self.assertIs(production['automatic_travel_buffers'], False)
        self.policy['automatic_travel_buffers'] = False
        self.busy = [dict(start=self.at('09:00'), end=self.at('11:00'), instructor='Brian',
                          location='unknown physical venue', kind='commitment', source_file='canonical_class_sessions'),
                     dict(start=self.at('11:00'), end=self.at('12:00'), instructor='Brian',
                          location='manually blocked travel', source_file='live_availability_snapshot.blocked[1]',
                          availability_location_mode='instructor_time_only')]
        report = self.report('08:00','16:00',10)
        self.assertTrue(self.starts(report,'209806'))
        self.assertTrue(all(start >= '12:00' for start in self.starts(report, '209806')))
        self.assertEqual(len(report['normalized_occupancy']), 2)

    def test_adr_retains_only_the_explicit_90_minute_lead(self):
        self.policy.update(automatic_travel_buffers=False, adr_lead_minutes=90)
        self.busy = [dict(start=self.at('18:00'), end=self.at('20:00'), instructor='Brian',
                          location='ADR physical venue', kind='commitment', course_title='Shift: ADR',
                          source_file='live_availability_snapshot.blocked[1]')]
        report = self.report('08:00','23:00',10)
        self.assertTrue(all(c['end'] <= self.at('16:30') or c['start'] >= self.at('20:00')
                            for c in report['accepted']))
        self.assertIn('20:00',self.starts(report,'209806'))

    def test_strict_manual_mode_keeps_private_anchor_and_explicit_overnight_adr(self):
        self.policy.update(automatic_travel_buffers=False, adr_lead_minutes=90)
        room = self.policy['primary_resource']
        self.busy = [dict(start=self.at('12:00'), end=self.at('13:00'),
            instructor='Brian', resource=room, location_resolution='location_resource_map',
            course_id='210549', kind='paid', visibility='private', count_available=True,
            active_registration_count=1, strict_canonical_commitment=True,
            instruction_start=self.at('12:00'),
            gravity_disposition='candidate', source_event_id='fixture-private-anchor'),
            dict(start=self.at('13:00'), end=self.at('14:00'), instructor='Brian',
            location='explicit travel', kind='commitment', availability_location_mode='instructor_time_only',
            source_event_id='fixture-manual-travel'),
            dict(start=self.at('23:30'), end=self.at('02:00',11), instructor='Brian',
            location='fixture ADR venue', kind='commitment', course_title='Shift: ADR',
            source_event_id='fixture-adr')]
        report = build_shadow([self.window], self.busy, self.courses, self.policy, self.resources,
            self.at('00:00',1), lambda w:(self.at('08:00'),self.at('12:00',11)),
            lambda w,c:False, verified_demand_only=True, shared_room_edges=True)
        self.assertFalse(report['seated_offers'])
        self.assertFalse(any(c['mode'] == 'existing_seated' for c in report['customer_options']))
        occupied = {row['id']: row for row in report['normalized_occupancy']}
        self.assertEqual(occupied['fixture-private-anchor']['start'], self.at('12:00'))
        self.assertEqual(occupied['fixture-private-anchor']['end'], self.at('13:00'))
        self.assertEqual(occupied['fixture-adr']['start'], self.at('22:00'))
        self.assertEqual(occupied['fixture-adr']['end'], self.at('09:00',11))
        self.assertTrue(report['accepted'])
        for candidate in report['accepted']:
            for left,right in [(self.at('12:00'),self.at('14:00')),
                               (self.at('22:00'),self.at('09:00',11))]:
                self.assertTrue(candidate['end'] <= left or candidate['start'] >= right)

    def test_legacy_shadow_restricted_class_retains_occupancy_without_public_seat(self):
        # Compatibility during rollout: strict canonical mode has separate
        # operational gravity; the legacy shadow must never expose these seats.
        for visibility, direct in [('private', True), ('internal', True),
                                   ('unlisted', True), ('public', False)]:
            with self.subTest(visibility=visibility, direct=direct):
                self.busy = []
                self.add('12:00', '14:30', '209806', active_registration_count=1,
                         visibility=visibility, public_direct_booking=direct)
                report = self.report('08:00', '18:00', 10)
                self.assertFalse(report['seated_offers'])
                self.assertEqual(report['normalized_occupancy'][0]['kind'], 'commitment')
                self.assertIn('08:00', self.starts(report, '209806'))
                self.assertIn('14:30', self.starts(report, '209806'))
                self.assertNotIn('12:00', self.starts(report, '209806'))
        self.busy[0].update(visibility='public', public_direct_booking=True)
        self.assertEqual(len(self.report('08:00', '18:00', 10)['seated_offers']), 1)

    def test_strict_seated_projection_separates_eligibility_from_anchor_gravity(self):
        self.policy['automatic_travel_buffers'] = False
        base = dict(start=self.at('12:00'), end=self.at('13:00'), instructor='Brian',
                    resource=self.policy['primary_resource'], location_resolution='location_resource_map',
                    course_id='210549', kind='paid', count_available=True, active_registration_count=1,
                    strict_canonical_commitment=True, gravity_disposition='candidate',
                    instruction_start=self.at('12:00'),
                    source_event_id='fixture-anchor', external_class_id='fixture-shared')
        def calculate(rows):
            return build_shadow([self.window], rows, self.courses, self.policy, self.resources,
                self.at('00:00',1), lambda w:(self.at('08:00'),self.at('18:00')),
                lambda w,c:False, verified_demand_only=True, shared_room_edges=True)
        for visibility, direct, expected in [('public',True,True), ('private',True,False),
                ('unlisted',True,False), ('internal',True,False), ('public',False,False),
                ('public',None,False), (None,True,False)]:
            with self.subTest(visibility=visibility,direct=direct):
                result = calculate([dict(base, visibility=visibility, public_direct_booking=direct)])
                self.assertEqual(bool(result['seated_offers']),expected)
                self.assertEqual(any(c['mode']=='existing_seated' for c in result['customer_options']),expected)
                self.assertEqual(result['normalized_occupancy'][0]['kind'],'paid')
                self.assertEqual(self.starts(result),{'11:00','13:00'})
        public = dict(base, visibility='public', public_direct_booking=True)
        mirror = dict(public, source_event_id='fixture-mirror', visibility='private',
                      strict_canonical_commitment=False)
        result = calculate([public,mirror])
        self.assertFalse(result['seated_offers'])
        self.assertEqual(self.starts(result),{'11:00','13:00'})
        self.assertEqual(len(result['normalized_occupancy']),1)
        self.assertFalse(calculate([dict(public, instructor_unassigned=True)])['seated_offers'])

        # A restriction can be two alias hops away from a canonical public row.
        bridge = dict(public, source_event_id='fixture-shared',
                      external_class_id='fixture-next', strict_canonical_commitment=False)
        remote = dict(mirror, source_event_id='fixture-next',
                      external_class_id='fixture-remote', visibility='unlisted')
        from itertools import permutations
        for rows in permutations([public, bridge, remote]):
            with self.subTest(alias_order=[r['source_event_id'] for r in rows]):
                result = calculate(rows)
                self.assertFalse(result['seated_offers'])
                self.assertEqual(self.starts(result), {'11:00','13:00'})
                self.assertEqual(len(result['normalized_occupancy']), 1)

        # A mirror with the same identity but different physical bounds must
        # restrict visibility without erasing the extra occupied interval.
        later = dict(remote, start=self.at('14:00'), end=self.at('15:00'))
        for rows in permutations([public, bridge, later]):
            with self.subTest(disjoint_alias_order=[r['source_event_id'] for r in rows]):
                result = calculate(rows)
                self.assertFalse(result['seated_offers'])
                self.assertFalse(any(c['mode']=='existing_seated'
                    for c in result['customer_options']))
                occupancy = result['normalized_occupancy']
                self.assertTrue(any(row['id'] == public['source_event_id']
                    and row['kind'] == 'paid' for row in occupancy))
                self.assertTrue(any(row['id'] == later['source_event_id']
                    and row['start'] == self.at('14:00')
                    and row['end'] == self.at('15:00')
                    and row['kind'] == 'commitment' for row in occupancy))
                self.assertNotIn('14:00', self.starts(result))

    def test_strict_private_demand_survives_same_geometry_generic_blocker(self):
        self.policy['automatic_travel_buffers'] = False
        base = dict(start=self.at('12:00'), end=self.at('13:00'),
                    instructor='Brian', resource=self.policy['primary_resource'],
                    location_resolution='location_resource_map')
        blocker = dict(base, kind='commitment', source_event_id='generic-blocker')
        private = dict(base, kind='paid', course_id='210549', visibility='private',
                       active_registration_count=1, count_available=True,
                       source_event_id='independent-confirmed-seat')
        def calculate(rows):
            return build_shadow([self.window], rows, self.courses, self.policy,
                self.resources, self.at('00:00',1),
                lambda w:(self.at('08:00'),self.at('18:00')),
                lambda w,c:False, verified_demand_only=True)
        for rows in ([blocker, private], [private, blocker]):
            with self.subTest(order=rows[0]['source_event_id']):
                result = calculate(rows)
                self.assertEqual(self.starts(result), {'11:00','13:00'})
                self.assertFalse(result['seated_offers'])
                self.assertTrue(any(row['id'] == private['source_event_id']
                    and row['kind'] == 'paid' for row in result['normalized_occupancy']))
        # Equal geometry plus an unverified row is not demand.
        unverified = dict(private, count_available=False)
        result = calculate([blocker, unverified])
        self.assertIn('08:00', self.starts(result))
        self.assertFalse(result['seated_offers'])

    def test_strict_public_demand_and_distinct_private_demand_survive_equal_geometry(self):
        from itertools import permutations
        self.policy['automatic_travel_buffers'] = False
        base = dict(start=self.at('12:00'), end=self.at('13:00'),
                    instructor='Brian', resource=self.policy['primary_resource'],
                    location_resolution='location_resource_map')
        generic = dict(base, kind='commitment', source_event_id='generic-blocker')
        public = dict(base, kind='paid', course_id='210549', visibility='public',
                      public_direct_booking=True, active_registration_count=1,
                      count_available=True, source_event_id='public-seat',
                      external_class_id='public-class')
        alias = dict(public, source_event_id='public-mirror')
        private = dict(public, source_event_id='other-seat',
                       external_class_id='other-class', visibility='private',
                       public_direct_booking=False)
        def calculate(rows):
            return build_shadow([self.window], rows, self.courses, self.policy,
                self.resources, self.at('00:00', 1),
                lambda w:(self.at('08:00'),self.at('18:00')),
                lambda w,c:False, verified_demand_only=True)
        for rows in permutations([generic, public, alias, private]):
            with self.subTest(order=[r['source_event_id'] for r in rows]):
                result = calculate(rows)
                paid = [r for r in result['normalized_occupancy'] if r['kind'] == 'paid']
                self.assertEqual(len(paid), 2)
                self.assertIn('other-seat', {r['id'] for r in paid})
                self.assertEqual(len(result['seated_offers']), 1)
                self.assertIn(result['seated_offers'][0]['source_id'],
                              {'public-seat', 'public-mirror'})
                self.assertEqual(self.starts(result), {'11:00', '13:00'})
        restricted_alias = dict(alias, visibility='unlisted', public_direct_booking=False)
        for rows in permutations([generic, public, restricted_alias]):
            result = calculate(rows)
            self.assertFalse(result['seated_offers'])
            self.assertEqual(len([r for r in result['normalized_occupancy']
                                  if r['kind'] == 'paid']), 1)
            self.assertEqual(self.starts(result), {'11:00', '13:00'})

    def test_strict_other_family_private_demand_survives_generic_blocker(self):
        self.policy['automatic_travel_buffers'] = False
        base = dict(start=self.at('12:00'), end=self.at('13:00'),
                    instructor='Brian', resource=self.policy['primary_resource'],
                    location_resolution='location_resource_map')
        blocker = dict(base, kind='commitment', source_event_id='generic-blocker')
        private = dict(base, kind='paid', course_id='synthetic-other-family',
                       visibility='private', active_registration_count=1,
                       count_available=True, source_event_id='other-family-seat')
        for rows in ([blocker, private], [private, blocker]):
            with self.subTest(order=rows[0]['source_event_id']):
                result = build_shadow([self.window], rows, self.courses, self.policy,
                    self.resources, self.at('00:00', 1),
                    lambda w:(self.at('08:00'),self.at('18:00')),
                    lambda w,c:False, verified_demand_only=True)
                self.assertEqual(self.starts(result), {'11:00', '13:00'})
                self.assertFalse(result['seated_offers'])
                self.assertTrue(any(row['id'] == 'other-family-seat'
                    and row['kind'] == 'paid' and row['course'] is None
                    for row in result['normalized_occupancy']))
                self.assertTrue(any('other-family-seat' in block['source_ids']
                    for block in result['blocks']))
        unverified = dict(private, count_available=False)
        result = build_shadow([self.window], [blocker, unverified],
            self.courses, self.policy, self.resources, self.at('00:00', 1),
            lambda w:(self.at('08:00'),self.at('18:00')),
            lambda w,c:False, verified_demand_only=True)
        self.assertIn('08:00', self.starts(result))
        self.assertFalse(result['seated_offers'])

    def test_strict_same_geometry_preserves_distinct_hard_effects(self):
        self.policy['automatic_travel_buffers'] = False
        second = dict(self.window, instructor_name='Synthetic Instructor',
                      person_id='synthetic',
                      source_availability_window='synthetic-second-instructor-window')
        base = dict(start=self.at('12:00'), end=self.at('13:00'),
                    instructor='Brian', resource=self.policy['primary_resource'],
                    location_resolution='location_resource_map')
        private = dict(base, kind='paid', course_id='210549', visibility='private',
                       active_registration_count=1, count_available=True,
                       source_event_id='independent-confirmed-seat')
        hard = dict(base, kind='commitment', source_event_id='distinct-hard-source',
                    instructor_unassigned=True, resource_uncertain=True,
                    course_title='ADR shift')
        for rows in ([private, hard], [hard, private]):
            with self.subTest(order=rows[0]['source_event_id']):
                result = build_shadow([self.window, second], rows, self.courses,
                    self.policy, self.resources, self.at('00:00',1),
                    lambda w:(self.at('08:00'),self.at('18:00')),
                    lambda w,c:True, verified_demand_only=True)
                occupancy = result['normalized_occupancy']
                self.assertTrue(any(row['id'] == private['source_event_id']
                    and row['kind'] == 'paid' for row in occupancy))
                self.assertTrue(any(row['id'] == hard['source_event_id']
                    and row['resource_uncertain'] and row['adr_shift']
                    and row['start'] < self.at('12:00') for row in occupancy))
                self.assertTrue(any(row['instructor'] == 'Synthetic Instructor'
                    and row['kind'] == 'hold' and row['resource_uncertain']
                    for row in occupancy))
                self.assertFalse(result['seated_offers'])

    def test_missing_travel_fails_closed_not_no_travel_assumption(self):
        self.busy=[dict(start=self.at('09:00'),end=self.at('11:00'),instructor='Brian',
                        location='offsite',source_file='canonical_class_sessions')]
        with self.assertRaisesRegex(ValueError,'missing directional travel'):
            self.report()

    def test_proven_native_venue_label_reserves_primary_without_claiming_room(self):
        from scripts.generate_dynamic_offers import normalize_location_resource
        label = '4018 Shipyard Blvd, Room B, 910CPR Office'
        location, resource, resolved = normalize_location_resource(label, label, self.resources)
        self.assertTrue(resolved)
        self.assertEqual(location, ':: Wilmington; Shipyard Blvd')
        # Authenticated session FK proves the venue, but resource_id is null.
        # Keep this a venue alias, never an invented explicit Room B assignment.
        self.assertEqual(resource, label)
        self.busy = [dict(start=self.at('12:00'), end=self.at('13:00'),
            instructor='another instructor', location=location, resource=resource,
            location_resolution='location_resource_map', source_file='canonical_class_sessions')]
        report = self.report()
        self.assertEqual(len(report['normalized_occupancy']), 1)
        self.assertNotIn('12:00', self.starts(report))
        self.assertTrue(all(c['location'] == self.policy['primary_resource']
                            for c in report['accepted']))
        # The same physical reservation must still block Brian himself.
        self.busy[0]['instructor'] = 'Brian'
        self.assertNotIn('12:00', self.starts(self.report()))

    def test_room_worded_shipyard_venue_is_occupied_without_offsite_travel_guess(self):
        from scripts.generate_dynamic_offers import normalize_location_resource
        label = '910CPR Office - Shipyard Blvd, Room B'
        venue, resource, verified_venue = normalize_location_resource(label, label, self.resources)
        self.assertTrue(verified_venue)
        self.assertEqual(resource, label)  # No room FK: don't manufacture a Room B allocation.
        self.busy = [dict(start=self.at('12:00'), end=self.at('13:00'),
            instructor='Brian Ennis', location=venue, resource=resource,
            location_resolution='location_resource_map',
            source_file='canonical_class_sessions')]
        report = self.report()
        self.assertEqual(len(report['normalized_occupancy']), 1)
        self.assertNotIn('12:00', self.starts(report))
        self.assertEqual(self.starts(report), {'11:00', '13:00'})

    def test_room_hours_do_not_resolve_unknown_occupied_duration(self):
        self.add('12:00','12:00')
        with self.assertRaisesRegex(ValueError,'zero-duration'):
            self.report()

    def test_unassigned_instructor_does_not_become_free_at_another_room(self):
        self.add('12:00','13:00',instructor_unassigned=True)
        self.busy[-1]['instructor']=''
        self.busy[-1]['resource']=':: Wilmington; Shipyard Blvd - A'
        self.assertNotIn('12:00',self.starts(self.report()))

    def test_two_blocks_have_both_edges_and_no_interior_space_scan(self):
        self.add('09:00','10:00')
        self.add('17:00','18:00','209808')
        self.assertEqual(self.starts(self.report()),{'08:00','10:00','16:00','18:00'})
        self.assertNotIn('13:00',self.starts(self.report()))

    def test_source_backed_fixture_both_heartsaver_variants_at_oct10_edges(self):
        data=json.loads((ROOT/'tests/fixtures/layered_native_oct10.json').read_text())
        report=build_shadow(data['windows'],data['occupancy'],data['courses'],self.policy,self.resources,
            datetime.fromisoformat(data['now'].replace('Z','+00:00')),
            lambda w:(datetime.fromisoformat(w['start']),datetime.fromisoformat(w['end'])),
            lambda w,c:False)
        for cid in ['210549','209808','329495']:
            self.assertEqual(self.starts(report,cid),{'13:00','16:30'})

    def test_strict_repeat_gap_crosses_dates_in_both_directions(self):
        for busy_day, offer_day, expected_blocked, expected_allowed in [
                (9, 10, '11:30', '12:00'),
                (11, 10, '12:30', '12:00')]:
            with self.subTest(busy_day=busy_day):
                self.busy = [dict(start=self.at('12:00', busy_day),
                    end=self.at('14:30', busy_day), instructor='Brian',
                    course_id='209806', resource=self.policy['primary_resource'],
                    location_resolution='location_resource_map',
                    source_event_id='confirmed-full', active_registration_count=1,
                    count_available=True, kind='paid')]
                def calc(strict):
                    return build_shadow([self.window], self.busy, self.courses,
                        self.policy, self.resources, self.at('00:00', 1),
                        lambda w: (self.at('08:00', offer_day), self.at('18:00', offer_day)),
                        lambda w,c: False, verified_demand_only=strict)
                report = calc(True)
                self.assertNotIn(expected_blocked, self.starts(report, '209806'))
                self.assertIn(expected_allowed, self.starts(report, '209806'))
                self.assertIn(expected_blocked, self.starts(report, '210549'))
                self.assertIn(expected_blocked, self.starts(report, '209809'))
                self.assertIn(expected_blocked, self.starts(calc(False), '209806'))
                self.assertTrue(any('full_course_repeat_gap' in c['reasons']
                                    for c in report['rejected']))
                self.busy[0].update(kind='planted', active_registration_count=0)
                self.assertIn(expected_blocked, self.starts(calc(True), '209806'))

    def test_strict_occupancy_preserves_distinct_fall_back_instants(self):
        # Same displayed clock time, different elapsed instants; both commitments remain.
        def calc(intervals):
            self.busy = [dict(start=datetime.fromisoformat(start), end=datetime.fromisoformat(end),
                instructor='Brian', course_id='210549', resource=self.policy['primary_resource'],
                location_resolution='location_resource_map', source_event_id='fold-'+str(i),
                active_registration_count=1, count_available=True, kind='paid')
                for i, (start, end) in enumerate(intervals)]
            return build_shadow([self.window], self.busy, self.courses, self.policy, self.resources,
                self.at('00:00', 1), lambda w: (
                    datetime.fromisoformat('2026-11-01T00:00:00-04:00'),
                    datetime.fromisoformat('2026-11-01T04:00:00-05:00')),
                lambda w,c: False, verified_demand_only=True)
        result = calc([('2026-11-01T01:15:00-04:00', '2026-11-01T01:45:00-04:00'),
                       ('2026-11-01T01:15:00-05:00', '2026-11-01T01:45:00-05:00')])
        self.assertEqual(len(result['normalized_occupancy']), 2)
        result = calc([('2026-11-01T01:45:00-04:00', '2026-11-01T01:15:00-05:00')])
        row = result['normalized_occupancy'][0]
        self.assertEqual((row['end'] - row['start']).total_seconds(), 1800)

    def test_strict_travel_uses_only_relevant_side_and_preserves_occupancy(self):
        room = self.policy['primary_resource']
        def calc(rules, strict=True):
            return build_shadow([self.window], self.busy, self.courses,
                self.policy, self.resources, self.at('00:00', 1),
                lambda w: (self.at('08:00'), self.at('18:00')),
                lambda w,c: False, travel_minutes=rules, verified_demand_only=strict)
        for start, end, rule, expected in [
                ('06:00', '08:00', 'offsite->'+room, '09:00'),
                ('18:00', '20:00', room+'->offsite', '16:00')]:
            with self.subTest(rule=rule):
                self.busy = [dict(start=self.at(start), end=self.at(end),
                    instructor='Brian', location='offsite', kind='commitment',
                    source_event_id='occupied-offsite')]
                report = calc({rule:60})
                self.assertEqual(len(report['normalized_occupancy']), 1)
                self.assertIn(expected, self.starts(report))
                self.assertNotIn('08:00' if start=='06:00' else '17:00', self.starts(report))
                with self.assertRaisesRegex(ValueError, 'missing directional travel'):
                    calc({})
                with self.assertRaisesRegex(ValueError, 'missing directional travel'):
                    calc({rule:60}, strict=False)

        self.busy[0].update(start=self.at('12:00'), end=self.at('13:00'))
        with self.assertRaisesRegex(ValueError, 'missing directional travel'):
            calc({'offsite->'+room:60})
        report = calc({'offsite->'+room:60, room+'->offsite':30})
        self.assertNotIn('12:00', self.starts(report))
        self.assertNotIn('11:00', self.starts(report))
        self.assertIn('14:00', self.starts(report))
        # Another instructor at an unrelated venue does not require our commute.
        self.busy[0].update(instructor='another instructor')
        self.assertIn('12:00', self.starts(calc({})))

    def test_strict_travel_ignores_impossible_bookend_not_required_direction(self):
        room = self.policy['primary_resource']
        self.busy = [dict(start=self.at('06:00'), end=self.at('08:00'),
            instructor='Brian', location='offsite', kind='paid', count_available=True,
            active_registration_count=1, course_id='210549', source_event_id='real-anchor')]
        report = build_shadow([self.window], self.busy, self.courses,
            self.policy, self.resources, self.at('00:00', 1),
            lambda w: (self.at('08:00'), self.at('18:00')), lambda w,c: False,
            travel_minutes={'offsite->'+room:60}, shared_room_edges=True, verified_demand_only=True)
        self.assertEqual(self.starts(report), {'09:00'})
        self.assertEqual(len(report['normalized_occupancy']), 1)

    def test_unknown_instructor_venue_is_not_assigned_to_shipyard(self):
        self.window['location_name']='unknown venue'
        with self.assertRaisesRegex(ValueError,'known Shipyard venue'):
            self.report()


    def test_legacy_free_time_manual_mode_keeps_cleanup_and_real_blocks(self):
        from scripts.free_time_scheduler import evaluate_candidate_session, CalendarEvent
        config = {'locations': {'Wilmington Office': {'address':'Shipyard','city':'Wilmington'},
                                'ADR Station': {'address':'Riegelwood','city':'Riegelwood'}},
                  'automatic_travel_buffers': False}
        course = dict(course_key='bls', course_title='BLS', location='Wilmington Office',
                      duration_minutes=120, cleanup_minutes=30, capacity=12)
        shift = CalendarEvent('adr', 'Shift', '', 'ADR Station', self.at('12:00'), self.at('16:00'), 'ADR Station')
        self.assertIsNotNone(evaluate_candidate_session(course,self.at('09:30'),[shift],config)[0])
        self.assertIsNone(evaluate_candidate_session(course,self.at('09:45'),[shift],config)[0])
        self.assertIsNotNone(evaluate_candidate_session(course,self.at('08:00'),[shift],
                                                          dict(config, adr_lead_minutes=90))[0])
        self.assertIsNone(evaluate_candidate_session(course,self.at('08:15'),[shift],
                                                       dict(config, adr_lead_minutes=90))[0])
        self.assertIsNone(evaluate_candidate_session(course,self.at('09:30'),[shift],
                                                       dict(config, automatic_travel_buffers=True))[0])

    def test_private_class_blocks_interval_but_does_not_block_same_course_on_that_day(self):
        self.add('12:00', '14:30', '209806', active_registration_count=1, visibility='private')
        report = self.report('08:00', '18:00', 10)
        self.assertEqual(report['seated_offers'], [])
        self.assertIn('08:00', self.starts(report, '209806'))
        self.assertIn('14:30', self.starts(report, '209806'))
        self.assertNotIn('12:00', self.starts(report, '209806'))
        self.busy[0]['visibility'] = 'public'
        self.assertEqual(len(self.report('08:00', '18:00', 10)['seated_offers']), 1)

    def test_private_offsite_class_keeps_travel_and_leaves_unrelated_hours(self):
        self.busy = [dict(start=self.at('08:00'), end=self.at('10:30'), instructor='Brian',
            course_id='209806', location='Synthetic offsite venue', visibility='private',
            source_file='canonical_class_sessions', active_registration_count=1)]
        room = self.policy['primary_resource']
        travel = {room+'->Synthetic offsite venue':30, 'Synthetic offsite venue->'+room:30}
        report = build_shadow([self.window], self.busy, self.courses, self.policy, self.resources,
            self.at('00:00',1), lambda w:(self.at('07:00'),self.at('16:00')),
            lambda w,c:False, travel_minutes=travel)
        self.assertFalse(report['seated_offers'])
        starts = self.starts(report, '209806')
        self.assertTrue(starts)
        self.assertTrue(all(start >= '11:00' for start in starts))

    def test_private_anchor_promotion_is_not_public_even_when_registered(self):
        from scripts.anchor_state import anchor_promotion_reason
        row = dict(demand_basis='canonical_active_registrations', active_registration_count=1,
                   visibility='private')
        self.assertFalse(anchor_promotion_reason(row))
        self.assertEqual(anchor_promotion_reason(dict(row, visibility='public')),
                         'canonical_active_registration')

if __name__=='__main__':
    unittest.main()
