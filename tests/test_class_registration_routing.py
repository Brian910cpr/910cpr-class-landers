import json,re,unittest
from pathlib import Path
from urllib.parse import parse_qs,urlsplit
from scripts.class_registration_routing import registration_action,owned_registration,rewrite_detail_routes,CAPABILITIES,public_location_display
ROOT=Path(__file__).resolve().parents[1]
class ClassRoutingTests(unittest.TestCase):
 def records(self):
  return {sid:dict(session_id=sid,course_id=c['course_id'],course_number=c['course_id'],start_at=c['starts_at'],location_display=c['location'],course_name='BLS Initial',registration_url='https://coastalcprtraining.enrollware.com/enroll?id='+sid,session_status='active') for sid,c in json.loads(CAPABILITIES.read_text())['sessions'].items()}
 def test_six_capabilities_use_own_ids(self):
  self.assertEqual(len(self.records()),6)
  for sid,row in self.records().items():
   self.assertEqual(registration_action(row)['href'],'https://www.910cpr.com/register/?session='+sid)
 def test_mismatch_missing_closed_and_ambiguous_fields_fail_closed(self):
  row=self.records()['15026275']
  for change in ({'start_at':''},{'start_at':'2026-11-20T11:30:00-05:00'},{'course_number':'359474'},{'course_id':'359474'},{'location_display':'Another site'},{'registration_status':'closed'},{'is_full':True}):
   with self.subTest(change=change):self.assertEqual(registration_action(dict(row,**change))['mode'],'unavailable')
 def test_explicit_publication_rejection_overrides_booking_capability(self):
  # A synthetic capability avoids using a real student/session as a fixture.
  from tempfile import TemporaryDirectory
  from unittest.mock import patch
  cap=dict(course_id='123',starts_at='2030-01-02T14:00:00-05:00',location='Synthetic public room')
  row=dict(session_id='987654321',course_id='123',start_at=cap['starts_at'],location_display=cap['location'],session_status='active')
  standalone=dict(row,session_id='synthetic-native',registration_url='/register/?session=synthetic-native')
  with TemporaryDirectory() as tmp:
   p=Path(tmp)/'caps.json'
   p.write_text(json.dumps({'sessions':{'987654321':cap}}))
   with patch('scripts.class_registration_routing.CAPABILITIES',p):
    for base,verified in [(row,True),(standalone,False)]:
     self.assertEqual(registration_action(base,verified_only=verified)['mode'],'native')
     self.assertEqual(registration_action(dict(base,visibility='public',public_direct_booking=True),verified_only=verified)['mode'],'native')
     for changes in ({'visibility':'private'},{'visibility':' Unlisted '},{'visibility':'INTERNAL'},{'public_direct_booking':False},{'public_direct_booking':' FALSE '},{'canonical_session_id':'synthetic-canonical','demand_status':'stale_reconciliation'},{'canonical_session_id':'synthetic-canonical','demand_status':'ambiguous'},{'canonical_session_id':'synthetic-canonical','demand_status':'stale_anchor'}):
      with self.subTest(verified=verified,changes=changes):
       self.assertEqual(registration_action(dict(base,**changes),verified_only=verified)['href'],'/classes/')
 def test_owned_registration_rejects_conflicting_identity_aliases(self):
  valid='/register/?session=synthetic&course=123&utm_source=calendar'
  self.assertEqual(owned_registration(valid,'synthetic','123'),'https://www.910cpr.com'+valid)
  for extra in ('&id=other','&session_id=other','&SESSION=other','&classid=other','&classschedid=other','&course=123','&COURSE=other','&id=synthetic'):
   with self.subTest(extra=extra):
    self.assertEqual(owned_registration(valid+extra,'synthetic','123'),'')
 def test_unknown_slot_does_not_generate_an_email(self):
  row=dict(session_id='999',course_id='359474',course_name='BLS Renewal',start_at='2026-12-01T10:00:00-05:00',location_display='Shipyard')
  action=registration_action(row)
  self.assertEqual(action['mode'],'unavailable')
  self.assertEqual(action['href'],'/classes/')
 def test_owned_routes_validate_host_identity_course_and_duplicates(self):
  good='/register/?session=999&course=359474'
  self.assertEqual(owned_registration(good,'999','359474'),'https://www.910cpr.com'+good)
  for url in ['https://example.pages.dev'+good,'//untrusted.invalid'+good,'https://www.910cpr.com.evil.invalid'+good,good+'&session=777',good.replace('359474','209806'),good+'#fragment']:
   self.assertEqual(owned_registration(url,'999','359474'),'')
 def test_detail_rewrite_preserves_price_and_is_idempotent(self):
  row=dict(session_id='999',course_id='359474',course_name='BLS Renewal',start_at='2026-12-01T10:00:00-05:00',location_display='Shipyard')
  original='''<script type="application/ld+json">{"offers":{"price":"75.00","url":"https://coastalcprtraining.enrollware.com/enroll?id=999"}}</script><div class="cta-panel"><p class="cta-panel-label">Reserve your seat</p><p class="cta-panel-copy">Direct registration</p><div class="cta-row"><a class="button primary" href="/register/?session=999">Continue to Registration</a></div></div><a href="https://coastalcprtraining.enrollware.com/schedule#ct359474">Full schedule</a><script>const pageContext={register_url: "/register/?session=999",schedule_url: "external",class_status: "scheduled"};if (!shouldForward || !pageContext.register_url) return;</script>'''
  output=rewrite_detail_routes(original,row,{'999':row})
  self.assertIn('Browse bookable classes',output);self.assertNotIn('Reserve your seat',output)
  self.assertNotIn('coastalcprtraining.enrollware.com',output)
  self.assertIn('href="/classes/"',output)
  self.assertIn('startsWith("https://www.910cpr.com/register/")',output)
  self.assertEqual(json.loads(re.search(r'application/ld\+json">(.*?)</script>',output)[1])['offers']['price'],'75.00')
  self.assertEqual(rewrite_detail_routes(output,row,{'999':row}),output)
 def test_related_forwarding_links_require_current_verified_capability(self):
  from tempfile import TemporaryDirectory
  from unittest.mock import patch
  cap=dict(course_id='123',starts_at='2030-01-02T14:00:00-05:00',location='Synthetic public room')
  row=dict(session_id='987654321',course_id='123',start_at=cap['starts_at'],location_display=cap['location'],session_status='active')
  unknown=dict(row,session_id='987654322',registration_url='/register/?session=987654322')
  html='<a href="/classes/987654321.html#ForwardToEnrollware">View class details</a><a href="/classes/987654322.html#ForwardToEnrollware">Book This Class</a><a href="https://www.910cpr.com/classes/987654323.html#ForwardToEnrollware">View class details</a><a href="/classes/987654324.html">Book This Class</a><a href="/classes/987654325.html">Read class history</a>'
  with TemporaryDirectory() as tmp:
   p=Path(tmp)/'caps.json'
   p.write_text(json.dumps({'sessions':{'987654321':cap}}))
   with patch('scripts.class_registration_routing.CAPABILITIES',p):
    output=rewrite_detail_routes(html,row,{'987654321':row,'987654322':unknown})
    self.assertIn('href="https://www.910cpr.com/register/?session=987654321">Register',output)
    self.assertEqual(output.count('href="/classes/">Browse bookable classes'),3)
    self.assertNotIn('ForwardToEnrollware',output)
    self.assertIn('href="/classes/987654325.html">Read class history',output)
    self.assertEqual(rewrite_detail_routes(output,row,{'987654321':row,'987654322':unknown}),output)
    rejected=rewrite_detail_routes(html,row,{'987654321':dict(row,visibility='private')})
    self.assertNotIn('/register/?session=987654321',rejected)
    self.assertEqual(rejected.count('href="/classes/">Browse bookable classes'),4)
 def test_current_listings_and_details_match_actions(self):
  html=(ROOT/'docs/classes/index.html').read_text(encoding='utf8')
  ids=re.findall(r'class="class-finder-secondary" href="/classes/(\d+)\.html"',html)
  rows=json.loads((ROOT/'docs/data/schedule_future.json').read_text(encoding='utf8'))['sessions'];source={str(r['session_id']):r for r in rows}
  cards=re.findall(r'<article class="class-finder-card[^>]*>.*?</article>',html,re.S)
  self.assertEqual(len(ids),len(cards))
  from html import unescape
  for sid,card in zip(ids,cards):
   action=registration_action(source[sid]);href=unescape(re.search(r'class="class-finder-primary" href="([^"]+)"',card)[1])
   self.assertEqual(href,action['href']);self.assertIn('>'+action['label']+'</a>',card)
   self.assertNotIn('https://coastalcprtraining.enrollware.com',(ROOT/'docs/classes'/(sid+'.html')).read_text(encoding='utf8'))
  self.assertNotIn('https://coastalcprtraining.enrollware.com',html)
 def test_canonical_generator_integration(self):
  from scripts import build_index_and_sitemap as index,build_landers as detail
  rows=index.load_schedule_future_sessions();normalized=[index.schedule_future_to_public_session(r) for r in rows];normalized=[r for r in normalized if r]
  self.assertNotIn('coastalcprtraining.enrollware.com',index.render_classes_finder_index(normalized))
  for row in self.records().values():
   public=index.schedule_future_to_public_session(row);self.assertIsNotNone(public)
   self.assertEqual(registration_action(public)['mode'],'native')
   self.assertEqual(detail.public_registration_url(row),registration_action(row)['href'])
 def test_customer_location_redacts_internal_room_without_changing_native_match(self):
  from scripts.build_landers import clean_location_display
  for raw in [':: Wilmington; Shipyard Blvd - B','Wilmington; Shipyard Blvd - B', "NC - Wilmington: 4018 Shipyard Blvd; Room B @ 910CPR's Office"]:
   self.assertEqual(public_location_display(raw),'Wilmington; Shipyard Blvd')
   self.assertEqual(clean_location_display(raw),'Wilmington; Shipyard Blvd')
  self.assertEqual(public_location_display('Another offsite venue'),'Another offsite venue')
  row=dict(session_id='999',course_id='359474',course_name='BLS Renewal',start_at='2026-12-01T10:00:00-05:00',location_display='Wilmington; Shipyard Blvd - B')
  self.assertNotIn('Shipyard Blvd - B',str(registration_action(row)))
  for sid,existing in self.records().items():
   self.assertEqual(registration_action(existing)['mode'],'native',sid)
 def test_unlisted_heartsaver_detail_is_nonpublic_tombstone(self):
  # The real generated class is now private/unlisted. Preserve the privacy
  # tombstone rather than expecting the retired customer request page.
  page=(ROOT/'docs/classes/14114232.html').read_text(encoding='utf8')
  finder=(ROOT/'docs/classes/index.html').read_text(encoding='utf8')
  sitemap=(ROOT/'docs/sitemap.xml').read_text(encoding='utf8')
  self.assertIn('This class is not publicly listed',page)
  self.assertIn('noindex,nofollow',page)
  self.assertNotIn('Reserve your seat',page)
  self.assertNotIn('Request this class',page)
  self.assertNotIn('Shipyard Blvd - B',page)
  self.assertNotIn('14114232.html',finder)
  self.assertNotIn('14114232.html',sitemap)
 def test_request_hero_never_promises_direct_registration(self):
  row=dict(session_id='999',course_id='359474',course_name='BLS Renewal',start_at='2026-12-01T10:00:00-05:00',location_display='Wilmington; Shipyard Blvd - B')
  body='<p class="subhead">Morning session in Wilmington with direct registration after the class details below.</p><div class="cta-panel"><p class="cta-panel-label">Reserve your seat</p><p class="cta-panel-copy">Direct registration</p><div class="cta-row"><a class="button primary" href="/register/?session=999">Continue to Registration</a></div></div><script>const pageContext={register_url: "/register/?session=999",class_status: "scheduled"};</script>'
  output=rewrite_detail_routes(body,row,{'999':row})
  self.assertNotIn('with direct registration after the class details below',output)
  self.assertIn('Online registration is not available',output)
  self.assertIn('Browse bookable classes',output)
  self.assertEqual(output,rewrite_detail_routes(output,row,{'999':row}))
  sid='15026275'
  native=self.records()[sid]
  native_html=body.replace('session=999','session='+sid)
  native_output=rewrite_detail_routes(native_html,native,{sid:native})
  self.assertIn('with direct registration after the class details below',native_output)
  self.assertIn('Continue to Registration',native_output)
if __name__=='__main__':unittest.main()
