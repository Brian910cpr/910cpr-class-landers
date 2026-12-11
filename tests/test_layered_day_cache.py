import copy
import tempfile
import unittest
from pathlib import Path
from datetime import timedelta
from tests.test_layered_publication_adapter import LayeredPublicationTests
from scripts.layered_day_cache import cached_calculate, pack
from scripts.layered_selector_adapter import aware


class DayCacheTests(unittest.TestCase):
    def decisions(self, result):
        return [[(c['course'],c['start'],c['end'],c['mode']) for c in r['accepted']] for r in result['reports']]
    def setUp(self):
        self.f=LayeredPublicationTests();self.f.setUp();self.f.window(14)
        self.directory=tempfile.TemporaryDirectory();self.addCleanup(self.directory.cleanup)

    def run_cache(self, strict=False, witness=None):
        f=self.f
        return cached_calculate(f.windows,f.sources,f.courses,f.policy,f.resources,f.now,
            lambda w:(w['start'],w['end']),lambda w,c:True,f.coverage,
            cache_dir=Path(self.directory.name),horizon_days=90,strict_source_identity=strict,transition_witness=witness)

    def test_witness_recalculates_without_touching_warm_cache(self):
        f=self.f
        f.windows=f.windows[:1];f.coverage=f.coverage[:1]
        f.sources.append(dict(source_event_id='fixture-private-witness',
            start=f.at(11,'09:00').isoformat(), end=f.at(11,'10:00').isoformat(),
            instructor='Brian Ennis', location='fixture-unmapped-offsite',
            resource='fixture-unmapped-offsite', source_file='canonical_class_sessions',
            visibility='private', count_available=True, active_registration_count=1))
        baseline=self.run_cache(strict=True)
        files=lambda: {p.name:p.read_bytes() for p in Path(self.directory.name).glob('*.json')}
        original=files();self.assertTrue(original)
        self.assertEqual(self.run_cache(strict=True)['incremental_cache']['hits'],1)
        observed=[]
        diagnostic=self.run_cache(strict=True,witness=lambda w,e:observed.append((w,e)))
        self.assertEqual(len(observed),1)
        self.assertEqual(observed[0][1].phase,'resource_free')
        self.assertEqual(diagnostic,baseline)
        self.assertEqual(files(),original)
        self.assertEqual(self.run_cache(strict=True)['incremental_cache']['hits'],1)
        with self.assertRaisesRegex(ValueError,'requires strict rehearsal'):
            self.run_cache(witness=lambda w,e:None)

    def test_unchanged_reuses_and_paid_growth_rebuilds_only_affected_scope(self):
        f=self.f;f.add(11,'12:00','13:00',count=1)
        first=self.run_cache();self.assertEqual(len(first['incremental_cache']['rebuilt']),2)
        self.assertEqual(self.run_cache()['incremental_cache']['hits'],2)
        f.add(11,'13:00','14:00',count=1)
        second=self.run_cache()
        self.assertEqual(second['incremental_cache']['hits'],1)
        self.assertEqual([r['date'] for r in second['incremental_cache']['rebuilt']],['2026-10-11'])
        self.assertEqual(self.decisions(second),self.decisions(f.calculation()))

    def test_removed_or_moved_booking_invalidates_old_scope_and_keeps_inputs(self):
        f=self.f;row=f.add(11,'12:00','13:00',count=None)
        self.run_cache();original=copy.deepcopy(f.sources)
        self.run_cache();self.assertEqual(f.sources,original)
        f.sources=[]
        changed=self.run_cache();self.assertEqual(changed['incremental_cache']['hits'],1)
        self.assertEqual(self.decisions(changed),self.decisions(f.calculation()))

    def test_off_window_alias_restriction_invalidates_only_affected_cache(self):
        from unittest.mock import patch
        from scripts.layered_day_cache import calculate as real_calculate
        f=self.f
        mirror=f.add(11,'12:00','13:00',count=1,kind='paid',visibility='public',
                     public_direct_booking=True,external_class_id='fixture-link')
        mirror.update(source_event_id='fixture-mirror',source_file='legacy')
        bridge=f.add(18,'12:00','13:00',count=0,external_class_id='fixture-canonical')
        bridge.update(source_event_id='fixture-link',source_file='legacy')
        canonical=f.add(20,'12:00','13:00',count=1,kind='paid',visibility='public',
                        public_direct_booking=True,strict_canonical_commitment=True,
                        gravity_disposition='candidate')
        canonical.update(source_event_id='fixture-canonical')
        self.run_cache()
        self.assertEqual(self.run_cache()['incremental_cache']['hits'],2)
        canonical.update(visibility='unlisted',public_direct_booking=False)
        original=copy.deepcopy(f.sources)
        with patch('scripts.layered_day_cache.calculate', wraps=real_calculate) as traced:
            changed=self.run_cache()
        self.assertEqual(changed['incremental_cache']['hits'],1)
        self.assertEqual(traced.call_count,1)
        scoped=traced.call_args.args[1]
        self.assertEqual([row['source_event_id'] for row in scoped],['fixture-mirror'])
        self.assertFalse(scoped[0]['public_direct_booking'])
        self.assertEqual(scoped[0]['visibility'],'private')
        self.assertEqual(self.decisions(changed),self.decisions(f.calculation()))
        self.assertEqual(f.sources,original)
        self.assertEqual(self.run_cache()['incremental_cache']['hits'],2)

    def test_expired_proof_cannot_be_reused(self):
        self.run_cache();self.f.now+=timedelta(hours=2)
        result=self.run_cache()
        self.assertEqual(result['incremental_cache']['hits'],0)
        self.assertTrue(all(not r['accepted'] for r in result['reports']))

    def test_corrupt_cache_is_recomputed(self):
        self.run_cache()
        for path in Path(self.directory.name).glob('*.json'):path.write_text('broken')
        self.assertEqual(self.run_cache()['incremental_cache']['hits'],0)

    def test_fall_back_cache_does_not_reuse_expired_proof_in_second_hour(self):
        f=self.f
        f.windows=f.windows[:1];f.coverage=f.coverage[:1]
        f.windows[0].update(start='2026-11-03T09:00:00-05:00',end='2026-11-03T15:00:00-05:00')
        f.coverage[0].update(start=f.windows[0]['start'],end=f.windows[0]['end'],
            observed_at='2026-11-01T05:40:00Z',valid_until='2026-11-01T05:55:00Z',freshness_minutes=15)
        f.now=aware('2026-11-01T01:45:00-04:00')
        self.assertTrue(self.run_cache()['reports'][0]['accepted'])
        f.now=aware('2026-11-01T01:05:00-05:00')
        result=self.run_cache()
        self.assertEqual(result['incremental_cache']['hits'],0)
        self.assertFalse(result['reports'][0]['accepted'])

    def test_booking_moved_to_another_day_rebuilds_both_days(self):
        f=self.f;f.add(11,'12:00','13:00',count=1);self.run_cache()
        f.sources=[];f.add(14,'12:00','13:00',count=1)
        result=self.run_cache()
        self.assertEqual({r['date'] for r in result['incremental_cache']['rebuilt']},{'2026-10-11','2026-10-14'})
        self.assertEqual(self.decisions(result),self.decisions(f.calculation()))

    def test_manual_adr_lead_after_midnight_is_in_previous_day_cache_scope(self):
        f=self.f
        f.windows=f.windows[:1];f.coverage=f.coverage[:1]
        f.policy.update(automatic_travel_buffers=False, adr_lead_minutes=90)
        row=f.add(12,'00:30','02:00',count=None,kind='commitment',course_title='Shift: ADR')
        row.update(location='fixture ADR venue',resource='fixture ADR venue',location_resolution='offsite')
        result=self.run_cache()
        direct=f.calculation()
        self.assertEqual(self.decisions(result),self.decisions(direct))
        self.assertTrue(result['reports'][0]['accepted'])
        self.assertTrue(all(c['end'] <= f.at(11,'23:00') for c in result['reports'][0]['accepted']))
        self.assertEqual(self.run_cache()['incremental_cache']['hits'],1)
        f.policy['adr_lead_minutes']=0
        changed=self.run_cache()
        self.assertEqual(changed['incremental_cache']['hits'],0)
        self.assertEqual(self.decisions(changed),self.decisions(f.calculation()))
        self.assertTrue(any(c['end'] > f.at(11,'23:00') for c in changed['reports'][0]['accepted']))

    def test_horizon_excludes_windows_after_ninety_days(self):
        f=self.f;window=copy.deepcopy(f.windows[0]);start=f.now+timedelta(days=95)
        window.update(start=start.isoformat(),end=(start+timedelta(hours=2)).isoformat(),source_availability_window='outside-horizon')
        f.windows.append(window)
        self.assertEqual(self.run_cache()['counts']['input_windows'],2)

    def test_cross_midnight_commitment_invalidates_both_intersecting_days(self):
        f=self.f;f.window(12);self.run_cache()
        row=f.add(11,'23:30','23:59',count=None)
        row['end']=f.at(12,'00:30').isoformat()
        result=self.run_cache()
        self.assertEqual({r['date'] for r in result['incremental_cache']['rebuilt']},{'2026-10-11','2026-10-12'})
        self.assertEqual(result['incremental_cache']['hits'],1)
        self.assertEqual(f.sources[0]['active_registration_count'],None)

    def test_strict_adjacent_day_repeat_evidence_changes_only_repeat_decisions(self):
        f=self.f
        f.windows=f.windows[:1];f.coverage=f.coverage[:1]
        def starts(result,cid):
            return {aware(c['start']).strftime('%H:%M') for c in result['reports'][0]['accepted'] if c['course']==cid}
        clear=self.run_cache(strict=True)
        self.assertIn('11:30',starts(clear,'359474'))
        self.assertEqual(self.run_cache(strict=True)['incremental_cache']['hits'],1)
        prior=f.add(10,'11:30','13:30',cid='359474',count=1,kind='paid',
                    instruction_start=f.at(10,'12:00').isoformat(),
                    strict_canonical_commitment=True,gravity_disposition='candidate',visibility='private')
        # No physical overlap. A repeat-only source must not invent offsite
        # travel requirements or convert a clear day into an anchored day.
        prior.update(resource='unknown-offsite',location='fixture offsite',location_resolution='offsite')
        changed=self.run_cache(strict=True)
        self.assertEqual(changed['incremental_cache']['hits'],0)
        self.assertNotIn('11:30',starts(changed,'359474'))
        self.assertIn('12:00',starts(changed,'359474'))
        self.assertEqual(starts(clear,'210549'),starts(changed,'210549'))
        self.assertEqual(changed['reports'][0]['normalized_occupancy'],[])
        self.assertTrue(all(c['mode']=='free' for c in changed['reports'][0]['accepted']))
        self.assertEqual(self.run_cache(strict=True)['incremental_cache']['hits'],1)
        # Changing only the instructional start invalidates warm lookaround.
        prior.update(instruction_start=f.at(10,'12:30').isoformat())
        shifted=self.run_cache(strict=True)
        self.assertEqual(shifted['incremental_cache']['hits'],0)
        self.assertNotIn('12:00',starts(shifted,'359474'))
        self.assertIn('12:30',starts(shifted,'359474'))
        prior.update(instruction_start=None)
        self.assertEqual(starts(self.run_cache(strict=True),'359474'),starts(clear,'359474'))
        prior.update(instruction_start=f.at(10,'12:00').isoformat(),instructor='Other Instructor')
        self.assertEqual(starts(self.run_cache(strict=True),'359474'),starts(clear,'359474'))
        prior.update(instructor='Brian Ennis',gravity_disposition='hard_only')
        self.assertEqual(starts(self.run_cache(strict=True),'359474'),starts(clear,'359474'))
        f.sources=[]
        future=f.add(12,'11:30','13:30',cid='359474',count=1,kind='paid',
                     instruction_start=f.at(12,'12:00').isoformat(),
                     strict_canonical_commitment=True,gravity_disposition='candidate',visibility='private')
        future.update(resource='unknown-offsite',location='fixture offsite',location_resolution='offsite')
        changed=self.run_cache(strict=True)
        self.assertIn('12:00',starts(changed,'359474'))
        self.assertNotIn('12:30',starts(changed,'359474'))
        f.sources=[]
        self.assertEqual(starts(self.run_cache(strict=True),'359474'),starts(clear,'359474'))

    def test_first_horizon_day_keeps_padded_repeat_and_travel_dependencies(self):
        from scripts.layered_day_cache import selector_horizon, scoped_sources, repeat_scope
        f=self.f
        f.windows=f.windows[:1];f.coverage=f.coverage[:1]
        f.now=f.at(11,'00:00')
        f.coverage[0].update(observed_at=f.now.isoformat(),
                             valid_until=(f.now+timedelta(hours=1)).isoformat())
        first,last=selector_horizon(f.now)
        self.assertEqual(aware(f.windows[0]['start']),first)
        def starts(result,cid):
            return {aware(c['start']).strftime('%H:%M') for c in result['reports'][0]['accepted'] if c['course']==cid}
        clear=self.run_cache(strict=True)
        self.assertIn('11:30',starts(clear,'359474'))
        prior=f.add(10,'11:30','13:30',cid='359474',count=1,kind='paid',
                    instruction_start=f.at(10,'12:00').isoformat(),
                    strict_canonical_commitment=True,gravity_disposition='candidate',visibility='private')
        prior.update(resource='unknown-offsite',location='fixture offsite',location_resolution='offsite')
        self.assertLess(aware(prior['end']),first)
        self.assertIn(prior,repeat_scope(f.sources,first,first+timedelta(days=1)))
        changed=self.run_cache(strict=True)
        self.assertNotIn('11:30',starts(changed,'359474'))
        self.assertIn('12:00',starts(changed,'359474'))
        self.assertEqual(starts(clear,'210549'),starts(changed,'210549'))
        self.assertEqual(changed['reports'][0]['normalized_occupancy'],[])
        self.assertTrue(all(c['mode']=='free' for c in changed['reports'][0]['accepted']))
        # A physically disjoint source can still be relevant to boundary travel.
        near=dict(start=(first-timedelta(hours=2)).isoformat(),
                  end=(first-timedelta(minutes=30)).isoformat())
        far=dict(start=(last+timedelta(days=2)).isoformat(),
                 end=(last+timedelta(days=2,hours=1)).isoformat())
        scoped=scoped_sources([near,far],first,first+timedelta(days=1),90)
        self.assertIn(near,scoped)
        self.assertNotIn(far,scoped)

    def test_last_horizon_day_keeps_future_repeat_and_travel_dependencies(self):
        from scripts.layered_day_cache import selector_horizon, scoped_sources, repeat_scope
        f=self.f
        f.windows=f.windows[:1];f.coverage=f.coverage[:1]
        f.now=aware('2026-07-14T00:00:00-04:00')
        f.coverage[0].update(observed_at=f.now.isoformat(),
                             valid_until=(f.now+timedelta(hours=1)).isoformat())
        first,last=selector_horizon(f.now)
        start=aware(f.windows[0]['start'])
        self.assertEqual(aware(f.windows[0]['end']),last)
        def starts(result,cid):
            return {aware(c['start']).strftime('%H:%M') for c in result['reports'][0]['accepted'] if c['course']==cid}
        clear=self.run_cache(strict=True)
        self.assertIn('12:30',starts(clear,'359474'))
        future=f.add(12,'11:30','13:30',cid='359474',count=1,kind='paid',
                     instruction_start=f.at(12,'12:00').isoformat(),
                     strict_canonical_commitment=True,gravity_disposition='candidate',visibility='private')
        future.update(resource='unknown-offsite',location='fixture offsite',location_resolution='offsite')
        self.assertGreater(aware(future['start']),last)
        self.assertIn(future,repeat_scope(f.sources,start,last))
        changed=self.run_cache(strict=True)
        self.assertIn('12:00',starts(changed,'359474'))
        self.assertNotIn('12:30',starts(changed,'359474'))
        self.assertEqual(starts(clear,'210549'),starts(changed,'210549'))
        self.assertEqual(changed['reports'][0]['normalized_occupancy'],[])
        self.assertTrue(all(c['mode']=='free' for c in changed['reports'][0]['accepted']))
        near=dict(start=(last+timedelta(minutes=30)).isoformat(),
                  end=(last+timedelta(hours=2)).isoformat())
        crossing=dict(start=(last-timedelta(minutes=30)).isoformat(),
                      end=(last+timedelta(minutes=30)).isoformat())
        far=dict(start=(last+timedelta(days=2)).isoformat(),
                 end=(last+timedelta(days=2,hours=1)).isoformat())
        scoped=scoped_sources([near,crossing,far],start,last,90)
        self.assertIn(near,scoped)
        self.assertIn(crossing,scoped)
        self.assertNotIn(far,scoped)

    def test_crossing_horizon_confirmed_and_pending_intervals_constrain_actual_offers(self):
        f=self.f
        f.windows=f.windows[:1];f.coverage=f.coverage[:1]
        f.now=f.at(11,'00:00')
        f.coverage[0].update(observed_at=f.now.isoformat(),
                             valid_until=(f.now+timedelta(hours=1)).isoformat())
        def offers():
            return self.run_cache(strict=True)['reports'][0]['accepted']
        clear=offers()
        self.assertTrue(any(c['start'] == f.at(11,'00:00') for c in clear))
        for kind,count,gravity in [('paid',1,'candidate'),('hold',0,'hard_only')]:
            with self.subTest(kind=kind):
                f.sources=[]
                row=f.add(10,'23:30','23:59',cid='210549',count=count,kind=kind,
                          strict_canonical_commitment=True,gravity_disposition=gravity,
                          visibility='private',public_direct_booking=False)
                row['end']=f.at(11,'00:30').isoformat()
                if kind=='hold':
                    row['pending_registration_count']=1
                result=offers()
                self.assertTrue(result)
                self.assertTrue(all(c['start'] >= f.at(11,'00:30') for c in result))
                self.assertFalse(any(c['mode']=='seated' for c in result))
                if kind=='hold':
                    self.assertTrue(all(c['mode']=='free' for c in result))
                    self.assertTrue(any(c['start'] >= f.at(11,'12:00') for c in result))
        f.sources=[]
        self.assertEqual(offers(),clear)
