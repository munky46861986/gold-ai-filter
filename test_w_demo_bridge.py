import unittest
from flask import Flask
from types import SimpleNamespace
from unittest.mock import Mock
from w_demo_bridge import candidate, candidates, register, O, Q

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
    def test_multiple_candidates_original_levels(self):
        rows = [row(O,120,entry=3700,sl=3694),row(Q,121,entry=3701,sl=3695)]
        result = candidates(rows,125)
        self.assertEqual(len(result),2)
        self.assertEqual([x["tp"] for x in result],[3709,3710])
        self.assertEqual([x["sl"] for x in result],[3694,3695])
    def test_sell(self):
        self.assertEqual(candidate([row(side="SELL",sl=3706)],125)["side"],"SELL")
    def test_shadow_w_filtered_field_never_changes_demo_selection(self):
        r=row()
        baseline=candidate([r],125)
        r["research_w_filtered"]={"version":"WF_1","status":"BLOCK",
                                  "reason":"FORECAST_DIRECTION_OPPOSITE"}
        r["research_w_filtered_v2"]={"version":"WF_2","status":"BLOCK",
                                     "reason":"M15_NOT_ALIGNED"}
        self.assertEqual(candidate([r],125),baseline)


class WStorageGateTest(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.store = SimpleNamespace(status=Mock())
        self.gate = Mock(return_value=(False, None))
        register(self.app, {
            "_mt4_authorized": lambda request: (True, None),
            "_mt4_account_gate": lambda p: (True, None),
            "shadow_trading_day_key": lambda: "2026-12-16",
            "_mt4_record_heartbeat": lambda p: {"broker_day_reconciled": True},
            "mt4_is_locked": self.gate,
            "V487_LAB": SimpleNamespace(state={"trades": {}}),
            "SHADOW_RESEARCH_STORE": self.store,
        })
        self.client = self.app.test_client()
        self.form = {"account": "4273395", "demo": "1", "currency": "EUR",
                     "broker_day": "20261216"}

    def poll(self):
        return self.client.post("/w-demo/poll", data=self.form).get_data(as_text=True)

    def test_unready_or_missing_health_fails_closed(self):
        for state in ({"entry_ready": False}, {"configured": True, "errors": 0}, {}):
            self.store.status.return_value = state
            self.assertEqual(self.poll(), "LOCK;reason=STORAGE_NOT_HEALTHY")

    def test_recovered_storage_can_wait_with_historical_errors(self):
        self.store.status.return_value = {"entry_ready": True, "errors": 5}
        self.assertEqual(self.poll(), "WAIT;reason=NO_FRESH_W")

    def test_broker_risk_lock_overrides_storage(self):
        self.store.status.return_value = {"entry_ready": True}
        self.gate.return_value = (True, "DAILY_LOSS_LIMIT")
        self.assertEqual(self.poll(), "LOCK;reason=DAILY_LOSS_LIMIT")

    def test_demo_gate_unchanged(self):
        self.store.status.return_value = {"entry_ready": True}
        self.form["demo"] = "0"
        self.assertEqual(self.poll(), "DENY;reason=DEMO_ACCOUNT_REQUIRED")


if __name__=="__main__":
    unittest.main()
