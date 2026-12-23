"""v48.7 LAB isolated tests. Run: python -m unittest -v test_shadow_lab_v487"""
import tempfile
import unittest
from pathlib import Path
from shadow_lab_v487 import ShadowLabV487


def sig(t=100, day="2026-11-11", direction="BUY", entry=100, sl=96):
    return dict(
        time=t, day=day, direction=direction, entry=entry, sl=sl,
        symbol="XAUUSD", mode="TREND_CONTINUATION", execution="SHADOW_ONLY",
        tp1=entry+3 if direction=="BUY" else entry-3, score=8
    )


class ShadowLabV487Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.lab = ShadowLabV487(str(Path(self.temp.name)/"state.json"), flush_every=1)
        self.day = "2026-11-11"

    def tearDown(self):
        self.temp.cleanup()

    def tick(self, data, stamp, signals=None):
        self.lab.observe(
            data={"symbol": "XAUUSD", **data},
            signals=signals or [], day=self.day, stamp=stamp, diagnostics=False
        )

    def tracks(self):
        return self.lab.report(self.day)["trades"][0]["tracks"]

    def test_tp3_then_be_for_longer_targets(self):
        source = [sig()]
        self.tick({"close": 100}, 100, source)
        self.tick({"close": 103.5, "high": 104, "low": 100.5}, 160, source)
        self.assertEqual(self.tracks()["TP3"]["status"], "TP")
        self.assertTrue(self.tracks()["TP6_BE3"]["be_active"])
        self.assertEqual(self.tracks()["TP6_BE3"]["status"], "OPEN")
        self.tick({"close": 100.8, "high": 102, "low": 99.5}, 220, source)
        self.assertEqual(self.tracks()["TP6_BE3"]["status"], "BE")
        self.assertEqual(self.tracks()["TP6_BE3"]["exit_points"], 0)
        self.assertEqual(self.tracks()["TP9_BE3"]["status"], "BE")

    def test_same_bar_be_is_ambiguous(self):
        source = [sig()]
        self.tick({"close": 100}, 100, source)
        self.tick({"close": 102, "high": 104.2, "low": 99.8}, 160, source)
        self.assertEqual(self.tracks()["TP3"]["status"], "TP")
        self.assertEqual(self.tracks()["TP6_BE3"]["status"], "AMBIGUOUS")
        self.assertIsNone(self.tracks()["TP6_BE3"]["exit_points"])

    def test_same_bar_tp_and_sl_is_ambiguous(self):
        source = [sig()]
        self.tick({"close": 100}, 100, source)
        self.tick({"close": 100, "high": 104, "low": 95}, 160, source)
        self.assertEqual(self.tracks()["TP3"]["status"], "AMBIGUOUS")
        self.assertEqual(self.tracks()["TP6_BE3"]["status"], "AMBIGUOUS")

    def test_close_only_fallback(self):
        source = [sig(direction="SELL", sl=105)]
        self.tick({"close": 100}, 100, source)
        self.tick({"close": 97}, 160, source)
        self.assertEqual(self.tracks()["TP3"]["status"], "TP")
        self.assertEqual(self.tracks()["TP3"]["source"], "CLOSE_ONLY")

    def test_never_retroactively_import_old_signals(self):
        self.tick({"close": 100}, 1000, [sig(t=100)])
        self.assertEqual(self.lab.report(self.day)["trades"], [])

    def test_b_and_d_rejection_diagnostics(self):
        forecast = {
            "preferred_zone_low": 98, "preferred_zone_high": 102,
            "live_status": "VALID"
        }
        closes = [100, 99, 98, 97, 96, 95, 95, 95.5, 96, 97, 98]
        history = [dict(close=p, high=p+.4, low=p-.4) for p in closes]
        self.lab.observe(
            data={"symbol": "XAUUSD", "close": 98}, signals=[],
            day=self.day, stamp=100, session="EUROPE", forecast=forecast,
            bias="SELL", m1={"confirmed": True, "direction": "BUY", "score": 8},
            history=history
        )
        diag = self.lab.report(self.day, include_trades=False)["diagnostics"]
        self.assertEqual(diag["B"]["M1_OPPOSITE_FORECAST"], 1)
        self.assertEqual(diag["D"]["D_ELIGIBLE_PRE_COOLDOWN"], 1)
        self.lab.observe(
            data={"symbol": "XAUUSD", "close": 105}, signals=[],
            day=self.day, stamp=160, session="EUROPE", forecast=forecast,
            bias="SELL", m1={"confirmed": False, "direction": "SELL", "score": 4},
            history=history
        )
        diag = self.lab.report(self.day, include_trades=False)["diagnostics"]
        self.assertEqual(diag["B"]["OUTSIDE_PREFERRED_ZONE"], 1)

    def test_state_save_and_reload(self):
        self.tick({"close": 100}, 100, [sig()])
        reopened = ShadowLabV487(
            str(Path(self.temp.name)/"state.json"), flush_every=1
        )
        self.assertEqual(len(reopened.report(self.day)["trades"]), 1)


    def test_ghij_partial_be_and_old_baseline_separate(self):
        self.tick({"close": 100}, 100, [sig()])
        self.tick({"close": 103.5}, 160, [sig()])
        self.tick({"close": 100}, 220, [sig()])
        report = self.lab.report(self.day)
        exp = report["experiments_ghij"]
        self.assertEqual(report["scenarios"]["TP3"]["nominal_net_points_ex_costs"], 3)
        self.assertEqual(exp["J_PARTIAL_BE"]["outcomes"], {"PARTIAL_BE": 1})
        self.assertEqual(exp["J_PARTIAL_BE"]["nominal_net_points_ex_costs"], 1.5)
        self.assertEqual(exp["H_RISK_FILTER"]["LE_6"]["count"], 1)
        self.assertEqual(exp["I_ANTI_CHASE"]["UNKNOWN"]["count"], 1)
        self.assertEqual(exp["G_PULLBACK"]["stats"]["count"], 0)

    def test_j_all_targets_at_equal_exposure(self):
        self.tick({"close": 100}, 100, [sig()])
        self.tick({"close": 121.5}, 160, [sig()])
        result = self.lab.report(self.day)["experiments_ghij"]["J_PARTIAL_BE"]
        self.assertEqual(result["outcomes"], {"TP_ALL": 1})
        self.assertEqual(result["nominal_net_points_ex_costs"], 9)

    def test_g_new_pullback_and_cooldown_without_baseline_change(self):
        prices = [100,101,102,103,104,105,104,103,102.5,103,103.2,104]
        def observe(stamp):
            history = [dict(time=stamp-(11-i)*60, close=p, high=p+.2, low=p-.2)
                       for i,p in enumerate(prices)]
            self.lab.observe(data={"symbol":"XAUUSD","close":104}, signals=[],
                             day=self.day, stamp=stamp, session="EUROPE",
                             forecast={"live_status":"VALID"}, bias="BUY",
                             m1={"confirmed":True,"direction":"BUY","score":8},
                             history=history)
        observe(1000)
        observe(1060)
        result = self.lab.report(self.day)
        g = result["experiments_ghij"]["G_PULLBACK"]
        self.assertEqual(result["scenarios"]["TP3"]["count"], 0)
        self.assertEqual(g["stats"]["count"], 1)
        self.assertEqual(g["reasons"]["COOLDOWN"], 1)
        self.assertEqual(g["trades"][0]["execution"] if "execution" in g["trades"][0] else result["execution"], "SHADOW_ONLY_NO_BROKER_ORDERS")
        restored = ShadowLabV487(self.lab.path, flush_every=1)
        self.assertEqual(restored.report(self.day)["experiments_ghij"]["G_PULLBACK"]["stats"]["count"], 1)

    def test_anti_chase_spike_block(self):
        history = [dict(close=100+i, high=100+i+.2, low=100+i-.2)
                   for i in range(12)]
        history[-1]["high"] += 9
        self.assertEqual(self.lab._anti_chase(history,"BUY")["status"], "BLOCK")


    def _kl_tick(self, prices, stamp, bias, direction, **overrides):
        history = [dict(time=stamp-(11-i)*60, close=p, high=p+.2, low=p-.2)
                   for i,p in enumerate(prices)]
        m1 = dict(confirmed=True, bos=True, direction=direction, preferred=direction,
                  session="EUROPE", score=8, candidate_count=2)
        m1.update(overrides)
        self.lab.observe(data={"symbol":"XAUUSD","close":prices[-1]}, signals=[],
                         day=self.day, stamp=stamp, session="EUROPE",
                         forecast={"live_status":"VALID","working_low":90,"working_high":110},
                         bias=bias, m1=m1, history=history)

    def test_k_reversal_against_map_isolated_and_restored(self):
        prices = [105,104,103,102,101,100,101,102,102.5,103,103.5,104.5]
        self._kl_tick(prices, 1000, "SELL", "BUY")
        self.tick({"close":107.6}, 1060)
        report = self.lab.report(self.day)
        k = report["experiments_klm"]["K_EARLY_REVERSAL_V2"]
        self.assertEqual(k["scenarios"]["TP3"]["outcomes"], {"TP":1})
        self.assertEqual(k["scenarios"]["TP3"]["nominal_net_points_ex_costs"], 3)
        self.assertEqual(k["trades"][0]["research_klm"]["setup"]["forecast_bias"], "SELL")
        self.assertEqual(report["scenarios"]["TP3"]["count"], 0)
        self.assertEqual(report["experiments_ghij"]["J_PARTIAL_BE"]["count"], 0)
        restored = ShadowLabV487(self.lab.path, flush_every=1)
        self.assertEqual(restored.report(self.day)["experiments_klm"]["K_EARLY_REVERSAL_V2"]["scenarios"]["TP3"]["count"], 1)

    def test_l_local_break_inside_range_and_cooldown(self):
        prices = [106,105.8,105.5,105.4,105.3,105,104.9,104.7,104.5,104,103.7,103]
        self._kl_tick(prices, 1000, "RANGE", "SELL")
        self.tick({"close":99.5}, 1060)
        self._kl_tick(prices, 1120, "RANGE", "SELL")
        l = self.lab.report(self.day)["experiments_klm"]["L_RANGE_BREAKOUT"]
        self.assertEqual(l["scenarios"]["TP3"]["outcomes"], {"TP":1})
        self.assertFalse(l["trades"][0]["research_klm"]["setup"]["map_break"])
        self.assertEqual(l["reasons"]["COOLDOWN"], 1)

    def test_kl_reject_unstable_thesis_and_missing_bos(self):
        prices = [106,105.8,105.5,105.4,105.3,105,104.9,104.7,104.5,104,103.7,103]
        self._kl_tick(prices, 1000, "RANGE", "SELL", candidate_count=1)
        self._kl_tick(prices, 1060, "RANGE", "SELL", bos=False)
        l = self.lab.report(self.day)["experiments_klm"]["L_RANGE_BREAKOUT"]
        self.assertEqual(l["scenarios"]["TP3"]["count"], 0)
        self.assertEqual(l["reasons"]["THESIS_NOT_STABLE"], 1)
        self.assertEqual(l["reasons"]["M1_NOT_CONFIRMED_BOS"], 1)

    def test_m_filters_only_range_scout_with_fixed_rules(self):
        history = [dict(close=100, high=100.2, low=99.8) for _ in range(12)]
        a = dict(sig(t=100), mode="RANGE_M1_SCOUT")
        b = dict(sig(t=100, sl=97), mode="RANGE_M1_SCOUT")
        # distinct source keys (different timestamps) to avoid deduplication
        b["time"] = 101
        self.lab.observe(data={"symbol":"XAUUSD","close":100},signals=[a,b],
                         day=self.day,stamp=101,history=history,diagnostics=False)
        self.tick({"close":103.5}, 161)
        m = self.lab.report(self.day)["experiments_klm"]["M_FUSION_QUALITY"]
        self.assertEqual(m["baseline"]["count"], 2)
        self.assertEqual(m["selected"]["count"], 1)
        self.assertEqual(m["selected"]["nominal_net_points_ex_costs"], 3)
        self.assertEqual(m["rejected"]["count"], 1)


    def _nop_tick(self, prices, stamp, session, sweep_low=None, signals=None,
                  forecast=None, bias="", m1=None):
        history = [dict(time=stamp-(11-i)*60, close=p, high=p+.2, low=p-.2)
                   for i,p in enumerate(prices)]
        if sweep_low is not None:
            history[-2]["low"] = sweep_low
        self.lab.observe(data={"symbol":"XAUUSD","close":prices[-1]},
                         signals=signals or [], day=self.day, stamp=stamp,
                         session=session, forecast=forecast, bias=bias,
                         m1=m1, history=history)

    def test_n_sweep_reclaim_and_confirmation_isolated(self):
        prices = [100,100.2,100.4,100.5,100.3,100.2,100.1,100.3,100.4,100.2,100.1,100.8]
        self._nop_tick(prices,1000,"EUROPE",sweep_low=99.3)
        self.tick({"close":104},1060)
        report = self.lab.report(self.day)
        n = report["experiments_nop"]["N_LIQUIDITY_SWEEP"]
        self.assertEqual(n["scenarios"]["TP3"]["outcomes"], {"TP":1})
        self.assertEqual(n["trades"][0]["direction"],"BUY")
        self.assertEqual(report["scenarios"]["TP3"]["count"],0)
        self.assertEqual(report["experiments_ghij"]["J_PARTIAL_BE"]["count"],0)
        restored = ShadowLabV487(self.lab.path,flush_every=1)
        self.assertEqual(restored.report(self.day)["experiments_nop"]["N_LIQUIDITY_SWEEP"]["scenarios"]["TP3"]["count"],1)

    def test_n_continuation_does_not_count_as_sweep(self):
        prices = [100,100.2,100.4,100.5,100.3,100.2,100.1,100.3,100.4,100.2,99.3,98.8]
        self._nop_tick(prices,1000,"EUROPE")
        n = self.lab.report(self.day)["experiments_nop"]["N_LIQUIDITY_SWEEP"]
        self.assertEqual(n["scenarios"]["TP3"]["count"],0)
        self.assertEqual(n["reasons"]["BREAK_CONTINUATION_OBSERVED"],1)

    def test_o_pre_ny_local_only_and_cooldown(self):
        prices = [106,105.8,105.5,105.4,105.3,105,104.9,104.7,104.5,104,103.7,103]
        self._nop_tick(prices,1000,"PRE_NY")
        self.tick({"close":99.5},1060)
        self._nop_tick(prices,1120,"PRE_NY")
        o = self.lab.report(self.day)["experiments_nop"]["O_PRE_NY_HUNTER"]
        self.assertEqual(o["scenarios"]["TP3"]["outcomes"],{"TP":1})
        self.assertEqual(o["reasons"]["COOLDOWN"],1)
        self.assertEqual(o["trades"][0]["research_nop"]["setup"]["confirmation"],"LOCAL_PRICE_ONLY_PRE_NY")

    def test_p_entry_context_flags_and_legacy_unknown(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        stamp = datetime(2026,11,11,17,25,tzinfo=ZoneInfo("Europe/Rome")).timestamp()
        prices = [100]*12
        self._nop_tick(prices,stamp,"NEWYORK",signals=[sig(t=stamp)],
                       forecast={"live_status":"WEAKENING","extension":99},
                       bias="BUY",m1={"preferred":"SELL"})
        self.tick({"close":103.5},stamp+60)
        p = self.lab.report(self.day)["experiments_nop"]["P_DISCIPLINE_GUARD"]
        self.assertEqual(p["groups"]["BLOCK"]["count"],1)
        self.assertEqual(p["groups"]["BLOCK"]["nominal_net_points_ex_costs"],3)
        self.assertEqual(set(p["flags"]),{"FORECAST_WEAKENING","THESIS_OPPOSITE",
                                          "EXTENSION_REACHED","LAST_10_MINUTES"})
        self.tick({"close":100},stamp+120,[sig(t=stamp+120)])
        p = self.lab.report(self.day)["experiments_nop"]["P_DISCIPLINE_GUARD"]
        self.assertEqual(p["groups"]["UNKNOWN"]["count"],1)
        self.assertEqual(p["baseline"]["count"],2)


    def test_qrs_structure_confirmed_pivots_and_missing_bucket(self):
        prices=[100,103,101,105,102,107,104,108,106]
        rows=[[i,p] for i,p in enumerate(prices)]
        frame=self.lab._qrs_structure(rows,9*60,1)
        self.assertEqual(frame["direction"],"BUY")
        self.assertEqual(frame["high_label"],"HH")
        self.assertEqual(frame["low_label"],"HL")
        self.assertEqual(self.lab._qrs_structure(rows[:-2]+rows[-1:],9*60,1)["direction"],"UNKNOWN")
        self.assertEqual(self.lab._qrs_structure(rows,9*60,5)["direction"],"UNKNOWN")
        self.assertEqual(self.lab._qrs_structure(rows+[[9,999]],9*60,1),frame)

    def test_q_fresh_break_and_r_unknown_isolated(self):
        prices=[100,103,101,105,102,107,104,108,106]
        self.lab.state["QRS_minutes"]={"XAUUSD":[[i,p] for i,p in enumerate(prices)]}
        stamp=9*60
        history=[dict(close=109,high=109.2,low=108.8) for _ in range(12)]
        self.lab.observe(data={"symbol":"XAUUSD","close":109},signals=[],
                         day=self.day,stamp=stamp,session="EUROPE",history=history)
        self.tick({"close":112.1},stamp+60)
        report=self.lab.report(self.day)
        q=report["experiments_qrs"]["Q_MARKET_STRUCTURE"]
        self.assertEqual(q["scenarios"]["TP3"]["outcomes"],{"TP":1})
        self.assertEqual(q["trades"][0]["research_q"]["event"],"BOS")
        self.assertEqual(report["scenarios"]["TP3"]["count"],0)
        self.assertEqual(report["experiments_qrs"]["R_MULTI_TIMEFRAME"]["UNKNOWN"]["count"],1)
        restored=ShadowLabV487(self.lab.path,flush_every=1)
        self.assertEqual(restored.report(self.day)["experiments_qrs"]["Q_MARKET_STRUCTURE"]["scenarios"]["TP3"]["count"],1)

    def test_j_bar_stop_touched_even_if_close_recovers(self):
        self.tick({"close":100},100,[sig()])
        self.tick({"close":101,"high":102,"low":95},160)
        report=self.lab.report(self.day)
        self.assertEqual(report["trades"][0]["research_ghij"]["J"]["status"],"OPEN")
        self.assertEqual(report["trades"][0]["J_BAR"]["status"],"SL")
        comparison=report["experiments_qrs"]["J_BAR_COMPARISON"]
        self.assertEqual(comparison["matched_TP3"]["nominal_net_points_ex_costs"],-4)
        self.assertEqual(comparison["matched_J_BAR"]["nominal_net_points_ex_costs"],-4)

    def test_j_bar_partial_and_ambiguous_order(self):
        self.tick({"close":100},100,[sig()])
        self.tick({"close":104,"high":104,"low":100.5},160)
        self.tick({"close":100.5,"high":102,"low":99},220)
        self.assertEqual(self.lab.report(self.day)["trades"][0]["J_BAR"]["exit_points"],1.5)
        self.tick({"close":100},300,[sig(t=300)])
        self.tick({"close":102,"high":104,"low":95},360)
        report=self.lab.report(self.day)
        self.assertEqual(report["trades"][1]["J_BAR"]["status"],"AMBIGUOUS")
        self.assertIsNone(report["trades"][1]["J_BAR"]["exit_points"])

    def test_s_missing_mtf_is_not_pass(self):
        prices=[100,100.2,100.4,100.5,100.3,100.2,100.1,100.3,100.4,100.2,100.1,100.8]
        self._nop_tick(prices,1000,"EUROPE",sweep_low=99.3,
                       forecast={"live_status":"VALID","extension":110},bias="BUY",
                       m1={"confirmed":True,"direction":"BUY","preferred":"BUY"})
        s=self.lab.report(self.day)["experiments_qrs"]["S_ACADEMY_FUSION"]
        self.assertEqual(s["baseline"]["count"],1)
        self.assertEqual(s["groups"]["PASS"]["count"],0)


    def test_q_session_quota_preserves_afternoon_capacity(self):
        from shadow_lab_v487 import Q_MODE
        stamp=10020
        minute=int(stamp//60)
        prices=[100,103,101,105,102,107,104,108,106]
        self.lab.state["QRS_minutes"]={"XAUUSD":[[minute-9+i,p] for i,p in enumerate(prices)]}
        for t in (stamp-4000,stamp-2000):
            old=sig(t=t,day=self.day)
            old.update(mode=Q_MODE,research_setup={"session":"EUROPE"})
            self.lab._discover([old],self.day,t,[],None)
            self.lab.state["trades"][self.lab._source_key(old)]["tracks"]["TP3"]["status"]="TP"
        history=[dict(close=109,high=109.2,low=108.8) for _ in range(12)]
        def observe(session,ts):
            self.lab.observe(data={"symbol":"XAUUSD","close":109},signals=[],
                             day=self.day,stamp=ts,session=session,history=history)
        observe("EUROPE",stamp)
        q=self.lab.report(self.day)["experiments_qrs"]["Q_MARKET_STRUCTURE"]
        self.assertEqual(q["reasons"]["SESSION_RESEARCH_CAP"],1)
        self.assertEqual(q["by_session"]["EUROPE"]["count"],2)
        observe("NEWYORK",stamp+1)
        q=self.lab.report(self.day)["experiments_qrs"]["Q_MARKET_STRUCTURE"]
        self.assertEqual(q["by_session"]["NEWYORK"]["count"],1)
        self.assertEqual(q["scenarios"]["TP3"]["count"],3)

    def test_h1_extended_history_and_gap_safety(self):
        prices=[100,103,101,105,102,107,104,108,106]+[106]*12
        rows=[[hour*60+m,p] for hour,p in enumerate(prices) for m in range(60)]
        now=len(prices)*3600
        frame=self.lab._qrs_structure(rows,now,60)
        self.assertEqual(frame["direction"],"BUY")
        self.assertEqual(frame["complete_buckets"],21)
        # One incomplete older hour must not create artificial neighbours.
        broken=[r for r in rows if r[0]!=5*60+17]
        frame=self.lab._qrs_structure(broken,now,60)
        self.assertEqual(frame["missing_buckets_in_span"],1)
        self.assertEqual(frame["complete_buckets"],20)
        # Current hour missing: fail closed instead of recycling stale direction.
        self.assertEqual(self.lab._qrs_structure(rows[:-1],now,60)["direction"],"UNKNOWN")
        self.lab.state["QRS_minutes"]={"XAUUSD":rows}
        self.lab._qrs_samples("XAUUSD",now,106)
        self.assertGreater(len(self.lab.state["QRS_minutes"]["XAUUSD"]),720)

    def test_local_r_s_without_h1_and_neutral_range(self):
        frames={n:{"direction":d} for n,d in zip(("M1","M5","M15","H1"),("BUY","RANGE","BUY","UNKNOWN"))}
        m1={"confirmed":True,"direction":"BUY"}
        discipline={"status":"VALID","thesis":"BUY","bias":"BUY","extension_reached":False}
        p={"flags":[],"status":"PASS"}
        self.assertEqual(self.lab._r_local(frames,"BUY"),"MIXED")
        self.assertEqual(self.lab._s_local(frames,"BUY",m1,discipline,p,"PASS")["status"],"PASS")
        frames["M15"]["direction"]="UNKNOWN"
        self.assertEqual(self.lab._s_local(frames,"BUY",m1,discipline,p,"PASS")["status"],"UNKNOWN")
        frames["M15"]["direction"]="SELL"
        self.assertEqual(self.lab._s_local(frames,"BUY",m1,discipline,p,"PASS")["status"],"BLOCK")
        frames["M15"]["direction"]="BUY"
        self.assertEqual(self.lab._s_local(frames,"BUY",m1,discipline,{"flags":["EXTENSION_REACHED"]},"PASS")["status"],"BLOCK")

    def test_o_window_breakdown_is_read_only(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from unittest.mock import patch
        from shadow_lab_v487 import O_MODE
        with patch.dict("os.environ",{"USER_TIMEZONE":"Europe/Rome","NY_SESSION_START_HOUR":"14","NY_SESSION_START_MINUTE":"30"}):
            for h,m in ((13,59),(14,0),(14,29)):
                t=datetime(2026,11,11,h,m,tzinfo=ZoneInfo("Europe/Rome")).timestamp()
                row=sig(t=t,day=self.day)
                row["mode"]=O_MODE
                self.lab._discover([row],self.day,t,[],None)
            o=self.lab.report(self.day)["experiments_nop"]["O_PRE_NY_HUNTER"]
            self.assertEqual(o["time_windows"]["EARLIER_PRE_NY"]["TP3"]["count"],1)
            self.assertEqual(o["time_windows"]["LAST_30_MIN"]["TP3"]["count"],2)
            self.assertEqual(o["scenarios"]["TP3"]["count"],3)
            self.assertEqual(self.lab.report(self.day)["scenarios"]["TP3"]["count"],0)


    def test_h1_never_uses_incomplete_current_hour(self):
        prices=[100,103,101,105,102,107,104,108,106]
        rows=[[hour*60+m,p] for hour,p in enumerate(prices) for m in range(60)]
        now=len(prices)*3600
        frame=self.lab._qrs_structure(rows,now,60)
        self.assertEqual(frame["direction"],"BUY")
        self.assertEqual(self.lab._qrs_structure(rows+[[len(prices)*60,999]],now+60,60),frame)


    def _tuv_history(self, stamp, prices):
        return [dict(time=stamp-(len(prices)-1-i)*60,close=p,high=p+.2,low=p-.2)
                for i,p in enumerate(prices)]

    def test_u_and_v_forward_only_and_spike_recovery(self):
        stamp=1000
        clean=self._tuv_history(stamp,[100+i*.2 for i in range(12)])
        self.lab._discover([sig(t=stamp,day=self.day,entry=102.2,sl=98.2)],
                           self.day,stamp,clean,None)
        report=self.lab.report(self.day)["experiments_tuv"]
        self.assertEqual(report["U_QUALITY_FUSION"]["groups"]["PASS"]["count"],1)
        self.assertEqual(report["V_POST_SPIKE_RECOVERY"]["groups"]["PASS"]["count"],1)
        prices=[100,108,100,100,100,100,100,100,100,100.2,100.4,100.6]
        stamp=2000
        h=self._tuv_history(stamp,prices)
        self.lab._discover([sig(t=stamp,day=self.day,entry=100.6,sl=96.6)],
                           self.day,stamp,h,None)
        report=self.lab.report(self.day)
        self.assertEqual(report["experiments_ghij"]["I_ANTI_CHASE"]["BLOCK"]["count"],1)
        self.assertEqual(report["experiments_tuv"]["U_QUALITY_FUSION"]["groups"]["BLOCK"]["count"],1)
        self.assertEqual(report["experiments_tuv"]["V_POST_SPIKE_RECOVERY"]["groups"]["READMIT"]["count"],1)
        prices[-1]=108
        stamp=3000
        self.lab._discover([sig(t=stamp,day=self.day,entry=108,sl=104)],
                           self.day,stamp,self._tuv_history(stamp,prices),None)
        self.assertEqual(self.lab.report(self.day)["experiments_tuv"]["V_POST_SPIKE_RECOVERY"]["groups"]["BLOCK"]["count"],1)

    def test_u_dedup_never_promotes_winner_or_missing_legacy(self):
        stamp=1000
        h=self._tuv_history(stamp,[100+i*.2 for i in range(12)])
        trend=sig(t=stamp,day=self.day,entry=102.2,sl=100.2)
        b=dict(trend,mode="B_FORECAST_M1",sl=98.2)
        self.lab._discover([b,trend],self.day,stamp,h,None)
        out=self.lab.report(self.day)["experiments_tuv"]["U_QUALITY_FUSION"]
        self.assertEqual(out["raw_count"],2)
        self.assertEqual(out["dedup_count"],1)
        self.assertEqual(out["groups"]["BLOCK"]["count"],1)
        self.assertEqual(out["groups"]["PASS"]["count"],0)
        self.lab.state["trades"][self.lab._source_key(trend)].pop("research_uv")
        self.assertEqual(self.lab.report(self.day)["experiments_tuv"]["U_QUALITY_FUSION"]["groups"]["UNKNOWN"]["count"],1)

    def test_forecast_guard_original_map_survives_revision(self):
        bad=dict(initial_bias="SELL",entry_reference_price=3691.315,
                 invalidation=3655.598,live_bias="BUY",live_invalidation=3669.689,
                 revision_count=1)
        self.assertEqual(self.lab._forecast_guard_snapshot(bad)["status"],"INVALID_AT_REFERENCE")
        self.assertEqual(self.lab._forecast_guard_snapshot(bad)["signed_distance"],-35.717)
        self.assertEqual(self.lab._forecast_guard_snapshot(dict(initial_bias="BUY",entry_reference_price=100,invalidation=98))["status"],"CONSISTENT_AT_REFERENCE")
        self.assertEqual(self.lab._forecast_guard_snapshot({})["status"],"UNKNOWN")

    def test_t1_local_reclaim_is_isolated_and_not_retroactive(self):
        from shadow_lab_v487 import T1_MODE
        stamp=1000
        prices=[105,105,104,103,102,101,100.5,101,101.2,101.5,102,103]
        history=self._tuv_history(stamp,prices)
        frames={n:{"direction":d} for n,d in zip(("H1","M15","M5","M1"),("BUY","BUY","SELL","RANGE"))}
        self.lab._day(self.day)["QRS_latest"]={"time":stamp,"frames":frames}
        args=dict(data={"symbol":"XAUUSD","close":103},day=self.day,stamp=stamp,
                  session="EUROPE",forecast=None,m1={},history=history)
        self.lab._t_observe(**args)
        report=self.lab.report(self.day)
        self.assertEqual(report["experiments_tuv"]["T1_STRUCTURAL_PULLBACK"]["scenarios"]["TP3"]["count"],1)
        self.assertEqual(report["scenarios"]["TP3"]["count"],0)
        self.assertEqual(report["experiments_ghij"]["J_PARTIAL_BE"]["count"],0)
        self.assertEqual(report["experiments_qrs"]["J_BAR_COMPARISON"]["baseline_TP3"]["count"],0)
        self.lab._t_observe(**args)
        self.assertEqual(self.lab.report(self.day)["experiments_tuv"]["T1_STRUCTURAL_PULLBACK"]["scenarios"]["TP3"]["count"],1)
        t=next(iter(self.lab.state["trades"].values()))
        self.assertEqual(t["mode"],T1_MODE)
        self.assertTrue(t["research_t"]["setup"]["forecast_independent"])
        self.assertEqual(t["tracks"]["TP3"]["status"],"OPEN")
        self.tick({"close":106.5,"high":107,"low":103.2},stamp+60)
        self.assertEqual(self.lab.report(self.day)["experiments_tuv"]["T1_STRUCTURAL_PULLBACK"]["scenarios"]["TP3"]["outcomes"],{"TP":1})

    def test_t2_requires_confirmed_prior_m15_and_refuses_missing_history(self):
        from unittest.mock import patch
        stamp=4000
        prices=[105,105,104,103,102,101,100.5,101,101.2,101.5,102,103]
        history=self._tuv_history(stamp,prices)
        frames={n:{"direction":d} for n,d in zip(("H1","M15","M5","M1"),("SELL","BUY","BUY","RANGE"))}
        self.lab._day(self.day)["QRS_latest"]={"time":stamp,"frames":frames}
        args=dict(data={"symbol":"XAUUSD","close":103},day=self.day,stamp=stamp,
                  session="NEWYORK",forecast=None,m1={},history=history)
        self.lab._t_observe(**args)
        self.assertEqual(self.lab.report(self.day)["experiments_tuv"]["T2_STRUCTURAL_REVERSAL"]["scenarios"]["TP3"]["count"],0)
        with patch.object(self.lab,"_qrs_structure",return_value={"direction":"SELL"}):
            self.lab._t_observe(**args)
        self.assertEqual(self.lab.report(self.day)["experiments_tuv"]["T2_STRUCTURAL_REVERSAL"]["scenarios"]["TP3"]["count"],1)


    def test_w_union_dedup_before_outcome_and_session_isolation(self):
        from shadow_lab_v487 import O_MODE,Q_MODE
        t=1200
        o=dict(sig(t=t,day=self.day),mode=O_MODE,research_setup={"session":"PRE_NY"})
        q=dict(o,time=t+.6,mode=Q_MODE)
        q2=dict(q,time=t+60,entry=101,sl=97)
        excluded=dict(q,time=t+120,research_setup={"session":"NEWYORK"})
        for row in (q,o,q2,excluded):
            self.lab._discover([row],self.day,row["time"],[],None)
        for row,points in ((q,3),(o,-4),(q2,3),(excluded,3)):
            trade=self.lab.state["trades"][self.lab._source_key(row)]
            trade["tracks"]["TP3"].update(status="TP" if points>0 else "SL",exit_points=points)
        report=self.lab.report(self.day)
        w=report["experiments_wx"]["W_PRE_NY_OQ"]
        self.assertEqual(w["raw_count"],3)
        self.assertEqual(w["dedup_count"],2)
        self.assertEqual(w["both"]["TP3"]["count"],1)
        self.assertEqual(w["union"]["TP3"]["nominal_net_points_ex_costs"],-1)
        self.assertEqual(w["Q_only"]["TP3"]["count"],1)
        self.assertEqual(report["scenarios"]["TP3"]["count"],0)
        self.assertEqual(report["experiments_nop"]["O_PRE_NY_HUNTER"]["scenarios"]["TP3"]["count"],1)
        self.assertEqual(report["experiments_qrs"]["Q_MARKET_STRUCTURE"]["scenarios"]["TP3"]["count"],3)

    def test_w_filtered_direction_status_and_post_target_structure(self):
        from shadow_lab_v487 import O_MODE
        base = dict(sig(t=1200,day=self.day,direction="SELL",entry=100,sl=104),
                    mode=O_MODE,research_setup={"session":"PRE_NY"})
        forecast = {"forecast_session":"EUROPE","day_key":self.day,"symbol":"XAUUSD",
                    "live_status":"VALID","live_bias":"SELL","revision_count":0,
                    "target2":95,"extension":90}

        self.lab._discover([base],self.day,1200,[],forecast)
        trade = self.lab.state["trades"][self.lab._source_key(base)]
        trade["research_rs"]={"frames":{"H1":{"direction":"SELL"},
                                         "M5":{"direction":"SELL"}}}
        self.lab._w_filtered_observe(day=self.day,stamp=1200,session="PRE_NY",
                                     forecast=forecast,bias="SELL")
        self.assertEqual(trade["research_w_filtered"]["status"],"PASS")
        self.assertEqual(trade["research_w_filtered"]["reason"],"FORECAST_ALIGNED")

        opposite = dict(base,time=1210,direction="BUY",entry=101,sl=97)
        self.lab._discover([opposite],self.day,1210,[],forecast)
        t2 = self.lab.state["trades"][self.lab._source_key(opposite)]
        t2["research_rs"]={"frames":{"H1":{"direction":"SELL"},
                                      "M5":{"direction":"SELL"}}}
        self.lab._w_filtered_observe(day=self.day,stamp=1210,session="PRE_NY",
                                     forecast=forecast,bias="SELL")
        self.assertEqual(t2["research_w_filtered"]["status"],"BLOCK")
        self.assertEqual(t2["research_w_filtered"]["reason"],"FORECAST_DIRECTION_OPPOSITE")

        weakening = dict(base,time=1220,entry=102,sl=106)
        self.lab._discover([weakening],self.day,1220,[],forecast)
        t3 = self.lab.state["trades"][self.lab._source_key(weakening)]
        t3["research_rs"]={"frames":{"H1":{"direction":"SELL"},
                                      "M5":{"direction":"SELL"}}}
        self.lab._w_filtered_observe(
            day=self.day,stamp=1220,session="PRE_NY",
            forecast=dict(forecast,live_status="WEAKENING"),bias="SELL")
        self.assertEqual(t3["research_w_filtered"]["status"],"BLOCK")
        self.assertEqual(t3["research_w_filtered"]["reason"],"FORECAST_WEAKENING")

        post = dict(base,time=1230,entry=94,sl=98)
        self.lab._discover([post],self.day,1230,[],forecast)
        t4 = self.lab.state["trades"][self.lab._source_key(post)]
        t4["research_rs"]={"frames":{"H1":{"direction":"SELL"},
                                      "M5":{"direction":"SELL"}}}
        self.lab._w_filtered_observe(day=self.day,stamp=1230,session="PRE_NY",
                                     forecast=forecast,bias="SELL")
        self.assertEqual(t4["research_w_filtered"]["status"],"PASS")
        self.assertEqual(t4["research_w_filtered"]["reason"],
                         "POST_TARGET_STRUCTURE_CONFIRMED")

        no_structure = dict(base,time=1240,entry=93,sl=97)
        self.lab._discover([no_structure],self.day,1240,[],forecast)
        t5 = self.lab.state["trades"][self.lab._source_key(no_structure)]
        t5["research_rs"]={"frames":{"H1":{"direction":"SELL"},
                                      "M5":{"direction":"RANGE"}}}
        self.lab._w_filtered_observe(day=self.day,stamp=1240,session="PRE_NY",
                                     forecast=forecast,bias="SELL")
        self.assertEqual(t5["research_w_filtered"]["status"],"BLOCK")
        self.assertEqual(t5["research_w_filtered"]["reason"],
                         "POST_TARGET_REQUIRES_H1_M5_CONFIRMATION")

    def test_w_filtered_v2_requires_m15_alignment(self):
        from shadow_lab_v487 import O_MODE
        forecast = {"forecast_session":"EUROPE","day_key":self.day,"symbol":"XAUUSD",
                    "live_status":"REVISED","live_bias":"BUY","revision_count":1,
                    "live_target2":110,"live_extension":120}
        base = dict(sig(t=1300,day=self.day,direction="BUY",entry=100,sl=96),
                    mode=O_MODE,research_setup={"session":"PRE_NY"})

        # V1 passes on Forecast alignment, V2 passes only with aligned M15.
        self.lab._discover([base],self.day,1300,[],forecast)
        t1=self.lab.state["trades"][self.lab._source_key(base)]
        t1["research_rs"]={"frames":{"H1":{"direction":"BUY"},
                                      "M15":{"direction":"BUY"},
                                      "M5":{"direction":"RANGE"}}}
        self.lab._w_filtered_observe(day=self.day,stamp=1300,session="PRE_NY",
                                     forecast=forecast,bias="BUY")
        self.assertEqual(t1["research_w_filtered"]["status"],"PASS")
        self.assertEqual(t1["research_w_filtered_v2"]["status"],"PASS")
        self.assertEqual(t1["research_w_filtered_v2"]["reason"],
                         "FORECAST_AND_M15_ALIGNED")

        for idx,m15 in enumerate(("RANGE","SELL"),start=1):
            row=dict(base,time=1300+10*idx,entry=100+idx)
            self.lab._discover([row],self.day,row["time"],[],forecast)
            tx=self.lab.state["trades"][self.lab._source_key(row)]
            tx["research_rs"]={"frames":{"H1":{"direction":"BUY"},
                                          "M15":{"direction":m15},
                                          "M5":{"direction":"BUY"}}}
            self.lab._w_filtered_observe(day=self.day,stamp=row["time"],session="PRE_NY",
                                         forecast=forecast,bias="BUY")
            self.assertEqual(tx["research_w_filtered"]["status"],"PASS")
            self.assertEqual(tx["research_w_filtered_v2"]["status"],"BLOCK")
            self.assertEqual(tx["research_w_filtered_v2"]["reason"],"M15_NOT_ALIGNED")

        missing=dict(base,time=1340,entry=104)
        self.lab._discover([missing],self.day,1340,[],forecast)
        tm=self.lab.state["trades"][self.lab._source_key(missing)]
        tm["research_rs"]={"frames":{"H1":{"direction":"BUY"},
                                      "M5":{"direction":"BUY"}}}
        self.lab._w_filtered_observe(day=self.day,stamp=1340,session="PRE_NY",
                                     forecast=forecast,bias="BUY")
        self.assertEqual(tm["research_w_filtered_v2"]["status"],"UNKNOWN")
        self.assertEqual(tm["research_w_filtered_v2"]["reason"],
                         "M15_CONTEXT_UNAVAILABLE")

        # A V1 block remains blocked in V2 regardless of M15.
        opposite=dict(base,time=1350,entry=105,direction="SELL",sl=109)
        self.lab._discover([opposite],self.day,1350,[],forecast)
        to=self.lab.state["trades"][self.lab._source_key(opposite)]
        to["research_rs"]={"frames":{"H1":{"direction":"SELL"},
                                      "M15":{"direction":"SELL"},
                                      "M5":{"direction":"SELL"}}}
        self.lab._w_filtered_observe(day=self.day,stamp=1350,session="PRE_NY",
                                     forecast=forecast,bias="BUY")
        self.assertEqual(to["research_w_filtered"]["status"],"BLOCK")
        self.assertEqual(to["research_w_filtered_v2"]["status"],"BLOCK")
        self.assertEqual(to["research_w_filtered_v2"]["v1_reason"],
                         "FORECAST_DIRECTION_OPPOSITE")

    def test_w_filtered_report_is_forward_only_and_does_not_change_baseline(self):
        from shadow_lab_v487 import O_MODE
        forecast = {"forecast_session":"EUROPE","day_key":self.day,"symbol":"XAUUSD",
                    "live_status":"VALID","live_bias":"SELL","revision_count":0,
                    "target2":95,"extension":90}
        old = dict(sig(t=1100,day=self.day,direction="SELL",entry=100,sl=104),
                   mode=O_MODE,research_setup={"session":"PRE_NY"})
        new = dict(sig(t=1200,day=self.day,direction="SELL",entry=99,sl=103),
                   mode=O_MODE,research_setup={"session":"PRE_NY"})
        self.lab._discover([old],self.day,1100,[],forecast)
        self.lab._discover([new],self.day,1200,[],forecast)
        nt = self.lab.state["trades"][self.lab._source_key(new)]
        nt["research_rs"]={"R":"MIXED","R_LOCAL":"MIXED",
                              "frames":{"H1":{"direction":"SELL"},
                                        "M15":{"direction":"SELL"},
                                        "M5":{"direction":"SELL"}}}
        self.lab._w_filtered_observe(day=self.day,stamp=1200,session="PRE_NY",
                                     forecast=forecast,bias="SELL")
        report = self.lab.report(self.day)
        wf = report["experiments_wx"]["W_FILTERED"]
        wf2 = report["experiments_wx"]["W_FILTERED_V2"]
        self.assertEqual(wf["baseline"]["TP3"]["count"],2)
        self.assertEqual(wf["groups"]["PASS"]["TP3"]["count"],1)
        self.assertEqual(wf["groups"]["UNKNOWN"]["TP3"]["count"],1)
        self.assertEqual(wf2["baseline"]["TP3"]["count"],2)
        self.assertEqual(wf2["groups"]["PASS"]["TP3"]["count"],1)
        self.assertEqual(wf2["groups"]["UNKNOWN"]["TP3"]["count"],1)
        self.assertEqual(report["experiments_wx"]["W_PRE_NY_OQ"]["dedup_count"],2)
        self.assertEqual(report["scenarios"]["TP3"]["count"],0)

    def test_x_exact_timing_and_fail_closed(self):
        import copy
        trade=dict(sig(t=4000,day=self.day),mode="A_FORECAST_ANTICIPATORY")
        ctx={"session":"EUROPE","price":100,"status":"REVISED","thesis":"BUY",
             "bias":"BUY","extension_reached":False}
        forecast={"forecast_session":"EUROPE","day_key":self.day,"symbol":"XAUUSD",
                  "initial_bias":"BUY","live_bias":"BUY","revision_count":2,
                  "revisions":[{"revision_number":1,"created":2000,"bias":"SELL"},
                               {"revision_number":2,"created":3900,"bias":"BUY"}]}
        self.assertEqual(self.lab._x_entry(trade,forecast,4000,ctx)["status"],"BLOCK")
        self.assertEqual(self.lab._x_entry(dict(trade,time=5800),forecast,5800,ctx)["status"],"PASS")
        self.assertEqual(self.lab._x_entry(trade,forecast,4006,ctx)["status"],"UNKNOWN")
        self.assertEqual(self.lab._x_entry(trade,forecast,4000,dict(ctx,price=102))["status"],"UNKNOWN")
        future=copy.deepcopy(forecast)
        future["revisions"][1]["created"]=4001
        self.assertEqual(self.lab._x_entry(trade,future,4000,ctx)["status"],"UNKNOWN")
        self.assertEqual(self.lab._x_entry(trade,dict(forecast,revision_count=3),4000,ctx)["status"],"UNKNOWN")
        self.assertEqual(self.lab._x_entry(trade,dict(forecast,day_key="2026-01-01"),4000,ctx)["status"],"UNKNOWN")
        first=dict(forecast,revision_count=0,revisions=[])
        self.assertEqual(self.lab._x_entry(trade,first,4000,ctx)["status"],"PASS")
        self.lab._discover([trade],self.day,4000,[],forecast,discipline=ctx)
        # X cannot suppress the original entry.
        report=self.lab.report(self.day)
        self.assertEqual(report["scenarios"]["TP3"]["count"],1)
        self.assertEqual(report["experiments_wx"]["X_FORECAST_CHURN"]["groups"]["BLOCK"]["TP3"]["count"],1)

    def test_x_report_does_not_promote_duplicate_with_known_status(self):
        a=dict(sig(t=1200,day=self.day),mode="A_FORECAST_ANTICIPATORY")
        b=dict(a,time=1200.6,mode="B_FORECAST_M1")
        self.lab._discover([a,b],self.day,1201,[],None)
        self.lab.state["trades"][self.lab._source_key(b)]["research_x"]={"status":"PASS"}
        r=self.lab.report(self.day)["experiments_wx"]["X_FORECAST_CHURN"]
        self.assertEqual(r["raw_count"],2)
        self.assertEqual(r["dedup_count"],1)
        self.assertEqual(r["groups"]["UNKNOWN"]["TP3"]["count"],1)
        self.assertEqual(r["groups"]["PASS"]["TP3"]["count"],0)


    def test_z_zones_only_confirmed_pivots_and_no_gap_bridge(self):
        minute=1000
        start=900
        values=[104,102,100,103,105,104,101,100.2,103,106,104,103,103,104]
        rows=[(start+5*i+j,p) for i,p in enumerate(values) for j in range(5)]
        zones=self.lab._z_zones(rows,minute)
        supports=[z for z in zones if z["role"]=="SUPPORT"]
        self.assertEqual(len(supports),1)
        self.assertEqual(supports[0]["touches"],2)
        self.assertEqual(supports[0]["known_before_minute"],970)
        # Excluded interval and future price cannot manufacture a prior zone.
        self.assertEqual(zones,self.lab._z_zones(rows+[(m,99) for m in range(970,1010)],minute))
        gap=[r for r in rows if r[0]!=start+5*6]
        self.assertFalse(any(z["role"]=="SUPPORT" for z in self.lab._z_zones(gap,minute)))

    def test_z_rejection_retest_and_invalidated_break(self):
        from shadow_lab_v487 import Z1_MODE,Z2_MODE
        support={"role":"SUPPORT","low":99.5,"high":100.5,"touches":2}
        resistance=dict(support,role="RESISTANCE")
        reject=[102]*24+[100.2,100.3,101.2]
        self.assertTrue(any(c["mode"]==Z1_MODE and c["direction"]=="BUY"
                            for c in self.lab._z_candidates([support],reject)))
        retest=[98]*10+[102]*14+[100.2,100.3,101.2]
        self.assertTrue(any(c["mode"]==Z2_MODE and c["direction"]=="BUY"
                            for c in self.lab._z_candidates([resistance],retest)))
        invalid=retest[:]
        invalid[22]=98
        self.assertFalse(any(c["mode"]==Z2_MODE and c["direction"]=="BUY"
                             for c in self.lab._z_candidates([resistance],invalid)))
        self.assertFalse(any(c["mode"]==Z2_MODE for c in self.lab._z_candidates([resistance],reject)))
        sell=[200-p for p in reject]
        self.assertTrue(any(c["mode"]==Z1_MODE and c["direction"]=="SELL"
                            for c in self.lab._z_candidates([resistance],sell)))

    def test_z_observe_isolation_and_t1_forward_slice(self):
        from unittest.mock import patch
        from shadow_lab_v487 import T1_MODE,Z1_MODE
        minute=1000
        stamp=minute*60
        prices=[102]*24+[100.2,100.3,101.2]
        self.lab.state["QRS_minutes"]={"XAUUSD":[[minute-26+i,p] for i,p in enumerate(prices[:-1])]}
        h=self._tuv_history(stamp,prices[-12:])
        t=dict(sig(t=stamp,day=self.day,entry=101.2,sl=97.2),mode=T1_MODE)
        self.lab._discover([t],self.day,stamp,h,None)
        zone={"role":"SUPPORT","low":99.5,"high":100.5,"touches":2}
        args=dict(data={"symbol":"XAUUSD","close":101.2},day=self.day,stamp=stamp,
                  session="EUROPE",forecast=None,m1={"confirmed":True,"direction":"BUY","score":6},history=h)
        with patch.object(self.lab,"_z_zones",return_value=[zone]):
            self.lab._z_observe(**args)
            self.lab._z_observe(**args)
        report=self.lab.report(self.day)
        z=report["experiments_z"]
        self.assertEqual(z["Z1_REJECTION"]["scenarios"]["TP3"]["count"],1)
        self.assertEqual(z["Z3_ZONE_T1"]["selected"]["TP3"]["count"],1)
        self.assertEqual(report["experiments_tuv"]["T1_STRUCTURAL_PULLBACK"]["scenarios"]["TP3"]["count"],1)
        self.assertEqual(report["scenarios"]["TP3"]["count"],0)
        self.assertEqual(report["experiments_ghij"]["J_PARTIAL_BE"]["count"],0)
        self.assertEqual(report["experiments_qrs"]["J_BAR_COMPARISON"]["baseline_TP3"]["count"],0)
        self.tick({"close":104.4,"high":104.6,"low":103},stamp+60)
        self.assertEqual(self.lab.report(self.day)["experiments_z"]["Z1_REJECTION"]["scenarios"]["TP3"]["outcomes"],{"TP":1})

    def test_z_missing_minute_unknown_no_entry(self):
        from unittest.mock import patch
        from shadow_lab_v487 import T1_MODE
        minute=1000
        stamp=minute*60
        prices=[102]*24+[100.2,100.3,101.2]
        self.lab.state["QRS_minutes"]={"XAUUSD":[[minute-26+i,p] for i,p in enumerate(prices[:-1]) if i!=12]}
        h=self._tuv_history(stamp,prices[-12:])
        t=dict(sig(t=stamp,day=self.day,entry=101.2,sl=97.2),mode=T1_MODE)
        self.lab._discover([t],self.day,stamp,h,None)
        with patch.object(self.lab,"_z_zones",return_value=[{"role":"SUPPORT","low":99.5,"high":100.5,"touches":2}]):
            self.lab._z_observe(data={"symbol":"XAUUSD","close":101.2},day=self.day,stamp=stamp,
                                session="EUROPE",forecast=None,m1={"confirmed":True,"direction":"BUY"},history=h)
        z=self.lab.report(self.day)["experiments_z"]
        self.assertEqual(z["Z1_REJECTION"]["scenarios"]["TP3"]["count"],0)
        self.assertEqual(z["Z3_ZONE_T1"]["groups"]["UNKNOWN"]["TP3"]["count"],1)


    def _aa_fixture(self, direction="BUY", wide=False):
        stamp=1200
        h=self._tuv_history(stamp,[100]*12)
        if wide:
            h[-1].update(high=103,low=97)
        row=sig(t=stamp,day=self.day,direction=direction,entry=100,
                sl=96 if direction=="BUY" else 104)
        self.lab._discover([row],self.day,stamp,h,None)
        return self.lab.state["trades"][self.lab._source_key(row)]

    def test_aa_structural_trail_next_minute_and_ratchet(self):
        from shadow_lab_v487 import AA_MODES
        t=self._aa_fixture()
        a=t["research_aa"]["tracks"][AA_MODES[0]]
        self.tick({"close":104,"high":105,"low":99},1260)
        self.assertEqual(a["stop_points"],0)
        self.assertEqual(a["status"],"OPEN")
        self.tick({"close":102,"high":104,"low":101},1320)
        self.tick({"close":105,"high":106,"low":101},1380)
        self.assertEqual(a["stop_points"],1.5)
        self.assertEqual(a["status"],"OPEN")
        self.tick({"close":101,"high":104,"low":100.5},1440)
        self.assertEqual(a["exit_points"],1.5)
        self.assertEqual(a["status"],"PROFIT_STOP")
        self.assertEqual(t["tracks"]["TP3"]["exit_points"],3)

    def test_aa_partial_weights_and_progressive_stop(self):
        from shadow_lab_v487 import AA_MODES
        t=self._aa_fixture()
        a=t["research_aa"]["tracks"][AA_MODES[1]]
        self.tick({"close":104,"high":104.5,"low":99},1260)
        self.assertEqual(a["stage"],1)
        self.assertEqual(a["realized_points"],1.5)
        self.assertEqual(a["stop_points"],0)
        self.tick({"close":110,"high":110.5,"low":102},1320)
        self.assertEqual(a["stage"],2)
        self.assertEqual(a["stop_points"],3)
        self.assertEqual(a["realized_points"],3.75)
        self.tick({"close":102,"high":106,"low":101},1380)
        self.assertEqual(a["exit_points"],4.5)

    def test_aa_volatility_be_delayed_sell(self):
        from shadow_lab_v487 import AA_MODES
        t=self._aa_fixture("SELL",wide=True)
        a=t["research_aa"]["tracks"][AA_MODES[2]]
        self.assertEqual(a["be_trigger"],6)
        self.tick({"close":96,"high":101,"low":95},1260)
        self.assertEqual(a["stop_points"],-4)
        self.tick({"close":94,"high":99,"low":93},1320)
        self.assertEqual(a["stop_points"],0)
        self.tick({"close":100.2,"high":101,"low":95},1380)
        self.assertEqual(a["exit_points"],0)
        self.assertEqual(a["status"],"BE")

    def test_aa_ambiguity_gap_and_no_retroactive_track(self):
        from shadow_lab_v487 import AA_MODES
        t=self._aa_fixture()
        a=t["research_aa"]["tracks"]
        self.tick({"close":105,"high":110,"low":95},1260)
        self.assertEqual(a[AA_MODES[1]]["status"],"AMBIGUOUS")
        self.assertEqual(a[AA_MODES[2]]["status"],"AMBIGUOUS")
        self.assertIsNone(a[AA_MODES[1]]["exit_points"])
        self.assertEqual(a[AA_MODES[0]]["status"],"SL")
        row=sig(t=1500,day=self.day)
        self.lab._discover([row],self.day,1500,self._tuv_history(1500,[100]*12),None)
        t2=self.lab.state["trades"][self.lab._source_key(row)]
        self.tick({"close":110,"high":111,"low":109},1620)
        self.assertTrue(all(x["status"]=="UNKNOWN_DATA_GAP" for x in t2["research_aa"]["tracks"].values()))
        del t2["research_aa"]
        self.assertEqual(self.lab.report(self.day)["experiments_aa"][AA_MODES[0]]["all"]["outcomes"]["UNKNOWN_ENTRY_CONTEXT"],1)

    def test_aa_report_dedup_before_selection_and_matched(self):
        from shadow_lab_v487 import AA_MODES
        t=self._aa_fixture()
        other=dict(sig(t=1200,day=self.day),mode="A_FORECAST_ANTICIPATORY")
        self.lab._discover([other],self.day,1200,self._tuv_history(1200,[100]*12),None)
        self.tick({"close":95,"high":99,"low":94},1260)
        report=self.lab.report(self.day)
        aa=report["experiments_aa"]
        self.assertEqual(aa["raw_count"],2)
        self.assertEqual(aa["dedup_count"],1)
        self.assertEqual(aa["common_matched"]["count"],1)
        for mode in AA_MODES:
            self.assertEqual(aa[mode]["matched"]["nominal_net_points_ex_costs"],-4)
            self.assertEqual(aa[mode]["matched_TP3"]["count"],1)
        self.assertEqual(report["scenarios"]["TP3"]["count"],2)
        self.assertEqual(aa["representative_keys"],[t["key"]])

    def test_guard_range_uses_original_bounds_and_reference(self):
        f={"initial_bias":"RANGE","entry_reference_price":3771.855,
           "working_low":3782.203,"working_high":3826.187,
           "live_bias":"SELL","live_working_low":3731.501,"live_working_high":3799.55}
        g=self.lab._forecast_guard_snapshot(f)
        self.assertEqual(g["status"],"INVALID_AT_REFERENCE")
        self.assertEqual(g["signed_distance"],-10.348)
        self.assertEqual(g["outside_side"],"BELOW")
        self.assertEqual(self.lab._forecast_guard_snapshot(dict(f,entry_reference_price=3830))["outside_side"],"ABOVE")
        self.assertEqual(self.lab._forecast_guard_snapshot(dict(f,entry_reference_price=3782.203))["status"],"CONSISTENT_AT_REFERENCE")
        self.assertEqual(self.lab._forecast_guard_snapshot(dict(f,working_high=3700))["status"],"UNKNOWN")


    def test_aa3_target_remains_active_after_be_both_directions(self):
        from shadow_lab_v487 import AA_MODES
        for direction in ("BUY","SELL"):
            with self.subTest(direction=direction):
                self.lab.state["trades"].clear()
                t=self._aa_fixture(direction,wide=True)
                a=t["research_aa"]["tracks"][AA_MODES[2]]
                sign=1 if direction=="BUY" else -1
                def bar(close,low,high,stamp):
                    p=[100+sign*x for x in (low,high)]
                    self.tick({"close":100+sign*close,"low":min(p),"high":max(p)},stamp)
                bar(6,1,7,1260)
                self.assertEqual(a["stage"],1)
                self.assertEqual(a["stop_points"],0)
                bar(9.5,4,10,1320)
                self.assertEqual(a["status"],"TP")
                self.assertEqual(a["exit_points"],9)

    def test_aa3_post_be_same_bar_ambiguous(self):
        from shadow_lab_v487 import AA_MODES
        t=self._aa_fixture(wide=True)
        a=t["research_aa"]["tracks"][AA_MODES[2]]
        self.tick({"close":106,"low":101,"high":107},1260)
        self.tick({"close":109,"low":99,"high":110},1320)
        self.assertEqual(a["status"],"AMBIGUOUS")
        self.assertIsNone(a["exit_points"])

    def test_aa3_legacy_is_quarantined_without_changing_aa1_aa2(self):
        from shadow_lab_v487 import AA_MODES,AA_LEGACY_VERSION
        t=self._aa_fixture(wide=True)
        aa=t["research_aa"]
        aa["version"]=AA_LEGACY_VERSION
        a=aa["tracks"][AA_MODES[2]]
        a.update(stage=1,stop_points=0,status="OPEN")
        self.tick({"close":110,"high":111,"low":101},1260)
        self.assertEqual(a["observations"],0)
        self.assertEqual(a["status"],"OPEN")
        self.assertEqual(aa["tracks"][AA_MODES[1]]["stage"],2)
        r=self.lab.report(self.day)["experiments_aa"]
        self.assertEqual(r[AA_MODES[2]]["all"]["outcomes"],{"INVALID_LEGACY_AA3":1})
        self.assertEqual(r[AA_MODES[2]]["all"]["resolved_count"],0)
        self.assertEqual(r["common_matched"]["count"],0)

    def test_aa_cohort_w_priority_u_and_t1_and_thesis(self):
        from shadow_lab_v487 import O_MODE,Q_MODE,T1_MODE,AA_MODES
        t=self._aa_fixture()
        t["research_uv"]["U"]="PASS"
        t["discipline_p"]={"status":"BLOCK","context":{"thesis":"SELL"}}
        h=self._tuv_history(1200,[100]*12)
        for mode in (Q_MODE,O_MODE,T1_MODE):
            row=dict(sig(t=1200,day=self.day),mode=mode,research_setup={"session":"PRE_NY"})
            self.lab._discover([row],self.day,1200,h,None)
        self.tick({"close":95,"high":99,"low":94},1260)
        r=self.lab.report(self.day)["experiments_aa"]
        self.assertEqual(r["cohorts"]["W_PRE_NY"]["count"],1)
        self.assertIn(O_MODE,r["cohorts"]["W_PRE_NY"]["keys"][0])
        self.assertEqual(r["cohorts"]["U"]["count"],1)
        self.assertEqual(r["cohorts"]["T1"]["count"],1)
        self.assertEqual(r["thesis_diagnostic"]["groups"]["OPPOSITE"]["count"],1)
        for name in ("W_PRE_NY","U","T1"):
            self.assertEqual(r["cohorts"][name][AA_MODES[2]]["matched"]["nominal_net_points_ex_costs"],-4)
        self.assertEqual(r["dedup_count"],1)
        self.assertEqual(r["common_without_AA3"]["count"],1)


    def test_o_exit_cohort_separate_from_w_union(self):
        from shadow_lab_v487 import O_MODE,Q_MODE,AA_MODES
        stamp=1200
        h=self._tuv_history(stamp,[100]*12)
        for mode,entry,session in ((O_MODE,100,"PRE_NY"),(Q_MODE,100,"PRE_NY"),
                                   (Q_MODE,101,"PRE_NY"),(Q_MODE,102,"NEWYORK")):
            hh=self._tuv_history(stamp,[entry]*12)
            row=dict(sig(t=stamp,day=self.day,entry=entry,sl=entry-4),mode=mode,
                     research_setup={"session":session})
            self.lab._discover([row],self.day,stamp,hh,None)
        self.tick({"close":95,"high":99,"low":94},1260)
        r=self.lab.report(self.day)
        a=r["experiments_aa"]["cohorts"]
        self.assertEqual(a["O_PRE_NY"]["count"],1)
        self.assertEqual(a["W_PRE_NY"]["count"],2)
        self.assertEqual(a["O_PRE_NY"][AA_MODES[2]]["matched"]["nominal_net_points_ex_costs"],-4)
        self.assertEqual(a["W_PRE_NY"][AA_MODES[2]]["matched"]["nominal_net_points_ex_costs"],-8)
        self.assertIn(a["O_PRE_NY"]["keys"][0],a["W_PRE_NY"]["keys"])
        self.assertEqual(r["experiments_wx"]["W_PRE_NY_OQ"]["dedup_count"],2)
        self.assertEqual(r["scenarios"]["TP3"]["count"],0)


if __name__ == "__main__":
    unittest.main()
