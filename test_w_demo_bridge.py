import unittest
from flask import Flask
from types import SimpleNamespace
from unittest.mock import Mock, patch
from w_demo_bridge import candidate, candidates, register, O, Q, Z1, RANGE, ZR_VERSION, zr_candidate, zr_representatives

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
                     "broker_day": "20261216", "ea_version": ZR_VERSION, "open_orders": "0", "blocked_minute":"0"}

    def poll(self):
        return self.client.post("/w-demo/poll", data=self.form).get_data(as_text=True)

    def test_unready_or_missing_health_fails_closed(self):
        for state in ({"entry_ready": False}, {"configured": True, "errors": 0}, {}):
            self.store.status.return_value = state
            self.assertEqual(self.poll(), "LOCK;reason=STORAGE_NOT_HEALTHY")

    def test_recovered_storage_can_wait_with_historical_errors(self):
        self.store.status.return_value = {"entry_ready": True, "errors": 5}
        self.assertEqual(self.poll(), "WAIT;reason=NO_FRESH_ZR")

    def test_broker_risk_lock_overrides_storage(self):
        self.store.status.return_value = {"entry_ready": True}
        self.gate.return_value = (True, "DAILY_LOSS_LIMIT")
        self.assertEqual(self.poll(), "LOCK;reason=DAILY_LOSS_LIMIT")

    def test_demo_gate_unchanged(self):
        self.store.status.return_value = {"entry_ready": True}
        self.form["demo"] = "0"
        self.assertEqual(self.poll(), "DENY;reason=DEMO_ACCOUNT_REQUIRED")



class ZRSelectionTest(unittest.TestCase):
    def make(self, mode=Z1, stamp=120.0, status="OPEN", entry=3700.0, sl=3696.0, side="BUY", session="EUROPE"):
        t={"day":"2026-12-15","symbol":"XAUUSD","time":stamp,"mode":mode,
           "entry":entry,"sl":sl,"direction":side,"research_z":{"session":session},
           "tracks":{"TP3":{"status":status}}}
        t["key"]="%s|%s|%s|%s|%.3f|%.3f"%(t["day"],t["symbol"],mode,side,stamp,entry)
        return t, dict(t,session=session)
    def test_targets_and_priority(self):
        z,_=self.make()
        r,base=self.make(RANGE,sl=3694)
        one=zr_candidate([r,z],[base],125,z["day"])
        self.assertEqual((one["tp"],one["sl"],one["be"],one["mode"]),(3703,3696,0,Z1))
        self.assertEqual(one["id"],zr_candidate([r],[base],125,z["day"])["id"])
    def test_range_requires_source_session(self):
        r,base=self.make(RANGE,sl=3694)
        self.assertIsNone(zr_candidate([r],[],125,r["day"]))
        self.assertIsNone(zr_candidate([r],[dict(base,session="PRE_NY")],125,r["day"]))
        self.assertEqual(zr_candidate([r],[base],125,r["day"])["tp"],3703)
    def test_sell(self):
        z,_=self.make(side="SELL",sl=3704)
        self.assertEqual(zr_candidate([z],[],125,z["day"])["tp"],3697)
    def test_no_old_wrong_day_closed_or_other_modes(self):
        for z,tm,day in [(self.make()[0],196,"2026-12-15"),
                          (self.make()[0],125,"2026-12-16"),
                          (self.make(status="TP")[0],125,"2026-12-15"),
                          (self.make(mode=O)[0],125,"2026-12-15"),
                          (self.make(sl=3704)[0],125,"2026-12-15")]:
            self.assertIsNone(zr_candidate([z],[],tm,day))
    def test_closed_preferred_not_replaced_in_same_minute(self):
        z,_=self.make(status="TP")
        r,base=self.make(RANGE,sl=3694)
        self.assertIsNone(zr_candidate([r,z],[base],125,z["day"]))

class UpgradeGateTest(WStorageGateTest):
    def test_old_ea_cannot_open(self):
        self.store.status.return_value={"entry_ready":True}
        self.form["ea_version"]="W_DEMO_1_10"
        self.assertEqual(self.poll(),"WAIT;reason=UPDATE_EA_ZR_1_11")
    def test_one_position(self):
        self.store.status.return_value={"entry_ready":True}
        for orders in ("1","2","-1","bad",""):
            self.form["open_orders"]=orders
            self.assertEqual(self.poll(),"WAIT;reason=POSITION_OR_ORDERS_PRESENT")
    def test_no_reentry_during_close_minute(self):
        self.store.status.return_value={"entry_ready":True}
        self.form["blocked_minute"]="1"
        self.assertEqual(self.poll(),"WAIT;reason=POSITION_OR_ORDERS_PRESENT")
    def test_public_status(self):
        s=self.client.get("/w-demo/strategy_status").get_json()
        self.assertEqual(s["ea_version_required"],ZR_VERSION)
        self.assertFalse(s["legacy_w_entries"])
        self.assertEqual(s["max_open_orders"],1)

class ZRWireTest(unittest.TestCase):
    def test_poll_and_states(self):
        z,_ = ZRSelectionTest().make()
        w = row()
        store = SimpleNamespace(status=lambda:{"entry_ready":True})
        lab = SimpleNamespace(state={"trades":{z["key"]:z,w["key"]:w}})
        app = Flask(__name__)
        register(app,{"_mt4_authorized":lambda r:(True,None),
            "_mt4_account_gate":lambda p:(True,None),
            "shadow_trading_day_key":lambda:"2026-12-15",
            "_mt4_record_heartbeat":lambda p:{"broker_day_reconciled":True},
            "mt4_is_locked":lambda:(False,None),
            "V487_LAB":lab,"V48_SHADOW_STATE":{"signals":[]},"SHADOW_RESEARCH_STORE":store})
        cli=app.test_client()
        form={"account":"4273395","demo":"1","currency":"EUR","broker_day":"20261215",
              "ea_version":ZR_VERSION,"open_orders":"0","blocked_minute":"0"}
        with patch("w_demo_bridge.time.time",return_value=125),patch("w_demo_bridge._ensure_audit"):
            line=cli.post("/w-demo/poll",data=form).get_data(as_text=True)
            self.assertTrue(line.startswith("SIGNAL;"))
            self.assertIn(";tp=3703.000;be=0;mode="+Z1,line)
            self.assertEqual(len(line.splitlines()),1)
            for s in (candidate([w],125),zr_candidate([z],[],125,z["day"])):
                r=cli.post("/w-demo/state",data=dict(form,signal_id=s["id"]))
                self.assertIn("STATE;entry=3700.000",r.get_data(as_text=True))
            self.assertEqual(cli.post("/w-demo/poll",data=dict(form,account="999")).status_code,403)
        with patch("w_demo_bridge.time.time",return_value=125),patch("w_demo_bridge._ensure_audit",side_effect=RuntimeError):
            self.assertEqual(cli.post("/w-demo/poll",data=form).get_data(as_text=True),"LOCK;reason=W_AUDIT_UNAVAILABLE")

if __name__=="__main__":
    unittest.main()
