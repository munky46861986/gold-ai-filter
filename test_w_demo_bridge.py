import unittest
from w_demo_bridge import candidate, O, Q

def row(mode=O, stamp=120.0, status="OPEN", entry=3700.0, sl=3694.0, side="BUY", session="PRE_NY"):
    return {"day":"2026-12-15","symbol":"XAUUSD","time":stamp,"mode":mode,
            "key":mode+str(stamp),"entry":entry,"sl":sl,"direction":side,
            "research_nop":{"setup":{"session":session}},
            "research_q":{"session":session},"tracks":{"TP9_BE3":{"status":status}}}

class WSelectionTest(unittest.TestCase):
    def test_o_priority_and_stable_id(self):
        o=row(O,120.0,sl=3694)
        q=row(Q,121.0,sl=3695)
        self.assertEqual(candidate([q,o],125)["sl"],3694)
        self.assertEqual(candidate([q,o],125)["id"],candidate([q],125)["id"])
    def test_never_replay_old_or_closed(self):
        self.assertIsNone(candidate([row()],196))
        self.assertIsNone(candidate([row(status="TP")],125))
        self.assertIsNone(candidate([row(status="AMBIGUOUS")],125))
    def test_do_not_substitute_after_o_closed(self):
        self.assertIsNone(candidate([row(O,status="TP"),row(Q,121)],125))
    def test_no_non_pre_ny_or_wrong_stop(self):
        self.assertIsNone(candidate([row(session="NEWYORK")],125))
        self.assertIsNone(candidate([row(sl=3701)],125))
        self.assertIsNone(candidate([row(stamp=126)],125))
    def test_sell(self):
        self.assertEqual(candidate([row(side="SELL",sl=3706)],125)["side"],"SELL")

if __name__=="__main__":
    unittest.main()
