"""Focused, read-only checks for the CBPT community landing page."""
from pathlib import Path
from html.parser import HTMLParser
import json
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]


class Tags(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.tags = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


class CBPTLandingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (ROOT / 'docs/cbpt.html').read_text()
        cls.tags = Tags(cls.html).tags

    def test_signup_has_text_and_email_as_fallbacks(self):
        self.assertIn('<a href="sms:+19103955193">Text 910-395-5193</a>', self.html)
        self.assertNotIn('Call 910-395-5193', self.html)
        self.assertIn('>email 910CPR</a>', self.html)

    def test_event_metadata_matches_page(self):
        schema = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', self.html, re.S)[1])
        self.assertEqual(schema['startDate'], '2026-12-06T13:00:00-05:00')
        self.assertEqual(schema['endDate'], '2026-12-06T15:00:00-05:00')
        self.assertEqual(schema['url'], 'https://www.910cpr.com/cbpt')
        self.assertEqual(schema['location']['name'], 'Carolina Beach Physical Therapy')
        self.assertEqual(schema['location']['address']['postalCode'], '28428')
        self.assertNotIn('offers', schema)  # No unconfirmed inventory claim.

    def test_no_pool_registration_or_capacity_promise(self):
        for stale in ('2027', 'Earl Jackson', 'nseaswim', '/pool', '30 people', 'public-event-registration'):
            self.assertNotIn(stale.lower(), self.html.lower())
        self.assertNotIn('Online seat reservations are not yet available', self.html)
        self.assertIn('No certification card is issued', self.html)

    def test_free_registration_uses_only_the_four_attendee_fields(self):
        forms = [attrs for tag, attrs in self.tags if tag == 'form']
        self.assertEqual(forms, [{'id': 'cbpt-signup'}])
        inputs = {attrs.get('name'): attrs for tag, attrs in self.tags if tag == 'input' and 'required' in attrs}
        self.assertEqual(set(inputs), {'name', 'phone', 'email', 'count'})
        self.assertEqual(inputs['phone']['type'], 'tel')
        self.assertEqual(inputs['email']['type'], 'email')
        self.assertEqual(inputs['count']['min'], '1')
        self.assertIn('/functions/v1/cbpt-dec6-signup', self.html)
        self.assertNotIn('checkout.stripe.com', self.html)
        self.assertIn("response.ok&&result.code==='ok'", self.html)
        self.assertIn('The email hasn’t been confirmed.', self.html)

    def test_partner_images_are_decodable_formats(self):
        images = [a['src'] for tag, a in self.tags if tag == 'img']
        self.assertEqual(len(images), 6)  # Header, four partners, AHA.
        for src in images:
            data = (ROOT / 'docs' / src.lstrip('/')).read_bytes()
            self.assertTrue(data.startswith(b'\x89PNG\r\n\x1a\n') or (data[:4] == b'RIFF' and data[8:12] == b'WEBP'), src)
        self.assertIn('/images/0aha.png', images)

    def test_partner_links_and_share_targets(self):
        links = [a for tag, a in self.tags if tag == 'a']
        for label in ('Carolina Beach Physical Therapy Facebook', 'The Mobile Mermaid Facebook', 'NC Mobile IV Medics Facebook', '910CPR LLC Facebook'):
            self.assertTrue(any(a.get('aria-label') == label and a['href'].startswith('https://www.facebook.com/') for a in links))
        self.assertNotIn('Facebook link awaiting verification', self.html)
        self.assertTrue(any(a.get('aria-label') == '910CPR LLC Facebook' and a['href'] == 'https://www.facebook.com/910cpr' for a in links))
        for a in links:
            if a.get('data-share') in {'text', 'email', 'facebook'}:
                self.assertIn('%2Fcbpt', a['href'])
        self.assertIn('href="tel:+19103955193"', self.html)

    def test_old_route_preserved(self):
        old = (ROOT / 'docs/carolinabeachpt.html').read_text()
        self.assertIn('location.replace("/cbpt" + location.search + location.hash)', old)
        redirects = (ROOT / 'docs/_redirects').read_text()
        self.assertIn('/cbpt /cbpt.html 200', redirects)
        self.assertIn('/carolinabeachpt /cbpt 301', redirects)

    def test_inviting_graphic_share_actions(self):
        self.assertEqual(self.html.count('<h2>SHARE!</h2>'), 2)
        self.assertEqual(self.html.count('class="share-actions"'), 2)
        for label in ('Share on Facebook', 'Text a friend', 'Send an invite', 'Copy class link'):
            self.assertEqual(self.html.count('>' + label + '<'), 2)
        for group in re.findall(r'<div class="share-actions">(.*?)</div>', self.html, re.S):
            self.assertEqual(group.count('<svg '), 5)
            self.assertIn('class="share-status"', group)
        self.assertIn('@media(prefers-reduced-motion:reduce)', self.html)

    def test_share_tracking_hooks_and_versioned_asset(self):
        sections = [a for tag, a in self.tags if tag == 'section' and 'data-share-placement' in a]
        self.assertEqual([a['data-share-placement'] for a in sections], ['top', 'bottom'])
        for channel in ('native', 'facebook', 'text', 'email', 'copy'):
            self.assertEqual(sum(a.get('data-share') == channel for _, a in self.tags), 2)
        config = [a for tag, a in self.tags if tag == 'meta' and a.get('name') == 'cbpt-facebook-event-url']
        self.assertEqual(config, [{'name': 'cbpt-facebook-event-url', 'content': 'https://www.facebook.com/events/1794030655134860/'}])
        self.assertIn('/assets/cbpt-share.js?v=20261105-1', self.html)
        self.assertEqual(self.html.count('/assets/analytics-attribution.js?'), 1)
        self.assertTrue((ROOT / 'docs/assets/cbpt-share.js').is_file())


if __name__ == '__main__':
    unittest.main()
