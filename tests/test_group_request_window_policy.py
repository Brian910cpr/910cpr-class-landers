import unittest
from datetime import datetime
from scripts.group_request_window_policy import assess_group_window

def at(t):
    return datetime.fromisoformat(f"2026-12-09T{t}:00-05:00")

def block(kind, start, end):
    return dict(kind=kind, start=at(start),end=at(end))

class GroupRequestWindowPolicyTests(unittest.TestCase):
    def test_customer_window_and_internal_onsite_lead(self):
        x = assess_group_window(at("12:00"), [block("class","10:00","10:30")], onsite=True, request=False)
        self.assertEqual(x, dict(status="clear",start=at("12:00"),end=at("15:00")))
        self.assertEqual("blocked", assess_group_window(at("12:00"),
            [block("class","10:00","10:31")], onsite=True, request=True)["status"])

    def test_only_an_explicit_pickup_is_soft_and_only_for_requests(self):
        pickup = [block("cfa_pickup","13:00","13:15")]
        self.assertEqual("request_only", assess_group_window(at("12:00"),pickup,onsite=True,request=True)["status"])
        self.assertEqual("blocked", assess_group_window(at("12:00"),pickup,onsite=True,request=False)["status"])
        self.assertEqual("blocked", assess_group_window(at("12:00"),
            pickup+[block("adr","14:30","16:00")],onsite=True,request=True)["status"])
