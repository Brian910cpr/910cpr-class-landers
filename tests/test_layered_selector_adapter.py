import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from scripts.layered_selector_adapter import build_shadow

ROOT = Path(__file__).resolve().parents[1]


class LayeredAdapterTests(unittest.TestCase):
    def setUp(self):
        self.policy = json.loads((ROOT/'data/config/layered_scheduling_policy.json').read_text())
        self.policy['automatic_travel_buffers'] = True  # Legacy transition behavior fixtures.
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

    def test_empty_day_includes_midnight_and_tight_intervals(self):
        self.assertIn('00:00',self.starts(self.report()))
        self.assertIn('23:00',self.starts(self.report()))
        self.assertEqual(self.starts(self.report('03:30','04:30',10)),{'03:30'})

    def test_clear_wide_window_uses_half_hour_grid_for_qualified_courses(self):
        report = self.report('08:00', '18:00', 10)
        expected = lambda count: {
            (self.at('08:00') + timedelta(minutes=30 * i)).strftime('%H:%M')
            for i in range(count)
        }
        for cid in ['210549', '209808', '209818']:
            self.assertEqual(self.starts(report, cid), expected(19))
        for cid in ['209806', '209809']:
            self.assertEqual(self.starts(report, cid), expected(16))
        self.assertTrue(all(c['mode'] == 'free' for c in report['accepted']))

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

    def test_unknown_instructor_venue_is_not_assigned_to_shipyard(self):
        self.window['location_name']='unknown venue'
        with self.assertRaisesRegex(ValueError,'known Shipyard venue'):
            self.report()


if __name__=='__main__':
    unittest.main()

