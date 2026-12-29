"""GOLD MASTER v48.7 LAB -- standalone SHADOW-only diagnostics and exit scenarios.

Never submits broker orders. All price, forecast and M1 inputs are supplied by
app.py after the existing research engines. Results are hypothetical, not fills.
"""
from __future__ import annotations

import json
import math
import os
import time
from collections import Counter
from datetime import datetime
from zoneinfo import ZoneInfo

SCENARIOS = ("TP3", "TP6_BE3", "TP9_BE3")
AA_VERSION = "AA_2"
AA_LEGACY_VERSION = "AA_1"
AA_MODES = ("AA1_STRUCTURAL_TRAIL","AA2_PROGRESSIVE_PARTIAL","AA3_VOLATILITY_BE")
FINAL = {"TP", "SL", "BE", "AMBIGUOUS", "EXPIRED"}
VERSION = "48.7-LAB-ONLY"
G_MODE = "G_PULLBACK_LAB_ONLY"
EXPERIMENT_VERSION = "GH_IJ_1"
K_MODE = "K_EARLY_REVERSAL_V2_LAB_ONLY"
L_MODE = "L_RANGE_BREAKOUT_LAB_ONLY"
KLM_MODES = (K_MODE, L_MODE)
KLM_VERSION = "KLM_1"
N_MODE = "N_LIQUIDITY_SWEEP_LAB_ONLY"
O_MODE = "O_PRE_NY_HUNTER_LAB_ONLY"
NOP_MODES = (N_MODE, O_MODE)
Q_MODE = "Q_MARKET_STRUCTURE_LAB_ONLY"
T1_MODE = "T1_STRUCTURAL_PULLBACK_LAB_ONLY"
T2_MODE = "T2_STRUCTURAL_REVERSAL_LAB_ONLY"
T_MODES = (T1_MODE, T2_MODE)
TUV_VERSION = "TUV_1"
WX_VERSION = "WX_1"
WF_VERSION = "WF_1"
WF2_VERSION = "WF_2"
X_MODES = ("A_FORECAST_ANTICIPATORY", "B_FORECAST_M1")
Z1_MODE = "Z1_ZONE_REJECTION_LAB_ONLY"
Z2_MODE = "Z2_ZONE_RETEST_LAB_ONLY"
Z_MODES = (Z1_MODE,Z2_MODE)
Z_VERSION = "ZONES_1"
EXTRA_MODES = (*KLM_MODES, *NOP_MODES, Q_MODE, *T_MODES, *Z_MODES)
QRS_VERSION = "QRS_2"
QRS_HISTORY_MINUTES = 72 * 60
Q_SESSION_CAP = 2
NOP_VERSION = "NOP_1"


def _float(value, default=None):
    try:
        n = float(value)
        return n if math.isfinite(n) else default
    except (TypeError, ValueError, OverflowError):
        return default


def _sign(direction):
    return 1 if direction == "BUY" else -1


class ShadowLabV487:
    """Persistent where disk is durable; bounded, fail-safe research state."""

    def __init__(self, path="v487_lab_state.json", max_trades=1200, flush_every=10,
                 restore_callback=None, archive_callback=None):
        self.path = path
        self.max_trades = max(50, int(max_trades))
        self.flush_every = max(1, int(flush_every))
        self.state = {"version": VERSION, "days": {}, "trades": {}}
        self.dirty = 0
        self._archive_callback = archive_callback
        self._load()
        if callable(restore_callback):
            try:
                restored = restore_callback("V487")
                if (isinstance(restored, dict) and restored.get("version") == VERSION
                        and isinstance(restored.get("days"), dict)
                        and isinstance(restored.get("trades"), dict)):
                    self.state = restored
            except Exception as exc:
                print("[v48.7] Postgres restore skipped: " + type(exc).__name__, flush=True)

    def _load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                saved = json.load(fh)
            if isinstance(saved, dict) and saved.get("version") == VERSION:
                if isinstance(saved.get("days"), dict) and isinstance(saved.get("trades"), dict):
                    self.state = saved
        except (OSError, ValueError, TypeError):
            pass

    def _flush(self, force=False):
        if not force and self.dirty < self.flush_every:
            return
        try:
            with open(self.path + ".tmp", "w", encoding="utf-8") as fh:
                json.dump(self.state, fh, ensure_ascii=False, allow_nan=False)
            os.replace(self.path + ".tmp", self.path)
            self.dirty = 0
        except (OSError, ValueError, TypeError):
            pass
        # The PostgreSQL snapshot is independent of local ephemeral file writes.
        if callable(self._archive_callback):
            try:
                self._archive_callback("V487", self.state)
            except Exception as exc:
                print("[v48.7] Postgres archive skipped: " + type(exc).__name__, flush=True)

    def _mark(self):
        self.dirty += 1
        self._flush()

    def _day(self, day):
        return self.state["days"].setdefault(
            day, {"B": {}, "D": {}, "samples": [], "updates": 0}
        )

    def _b_reason(self, *, session, forecast, bias, close, m1):
        if session not in ("EUROPE", "NEWYORK"):
            return "OUTSIDE_OPERATING_SESSION"
        if not isinstance(forecast, dict):
            return "FORECAST_MISSING"
        if str(forecast.get("live_status") or "VALID").upper() in (
            "ARCHIVED", "INVALIDATED", "REASSESSING"
        ):
            return "FORECAST_STATUS_BLOCKED"
        if bias not in ("BUY", "SELL"):
            return "FORECAST_SIDE_MISSING"
        if close is None or close <= 0:
            return "PRICE_MISSING"
        lo = _float(forecast.get("live_preferred_zone_low"),
                    _float(forecast.get("preferred_zone_low")))
        hi = _float(forecast.get("live_preferred_zone_high"),
                    _float(forecast.get("preferred_zone_high")))
        if lo is None or hi is None or lo <= 0 or hi < lo:
            return "PREFERRED_ZONE_INVALID"
        if not lo <= close <= hi:
            return "OUTSIDE_PREFERRED_ZONE"
        if not m1.get("confirmed"):
            return "M1_NOT_CONFIRMED"
        if (_float(m1.get("score"), 0) or 0) < 6:
            return "M1_SCORE_BELOW_6"
        if str(m1.get("direction") or "").upper() != bias:
            return "M1_OPPOSITE_FORECAST"
        return "B_ELIGIBLE_PRE_DEDUP"

    def _d_reason(self, *, session, bias, m1, history):
        if session not in ("EUROPE", "NEWYORK"):
            return "OUTSIDE_OPERATING_SESSION"
        direction = str(m1.get("direction") or "").upper()
        if direction not in ("BUY", "SELL"):
            return "M1_DIRECTION_MISSING"
        if not m1.get("confirmed"):
            return "M1_NOT_CONFIRMED"
        if (_float(m1.get("score"), 0) or 0) < 6:
            return "M1_SCORE_BELOW_6"
        if bias not in ("BUY", "SELL"):
            return "FORECAST_SIDE_MISSING"
        if bias == direction:
            return "M1_SAME_AS_FORECAST"
        if len(history) < 11:
            return "HISTORY_LT_11"
        closes = [_float(r.get("close")) for r in history[-11:]]
        if any(p is None or p <= 0 for p in closes):
            return "INVALID_CLOSE_SERIES"
        sign = _sign(direction)
        if sign * (closes[5] - closes[0]) > -3.0:
            return "PRIOR_IMPULSE_LT_3"
        if sign * (closes[-1] - closes[5]) < 2.0:
            return "REVERSAL_LT_2"
        if sign * (closes[-1] - closes[-2]) < 0.25:
            return "LAST_STEP_LT_0_25"
        ranges = [(_float(r.get("high"), 0), _float(r.get("low"), 0))
                  for r in history[-10:]]
        if any(hi is None or lo is None or hi < lo or lo <= 0
               for hi, lo in ranges):
            return "INVALID_BAR_RANGES"
        stop = (min(lo for _, lo in ranges) - 0.8 if sign == 1
                else max(hi for hi, _ in ranges) + 0.8)
        if not 3.0 <= abs(closes[-1] - stop) <= 12.0:
            return "STRUCTURAL_STOP_OUTSIDE_3_TO_12"
        return "D_ELIGIBLE_PRE_COOLDOWN"

    def _diagnose(self, *, day, session, forecast, bias, m1, history, close, stamp):
        row = self._day(day)
        b = self._b_reason(session=session, forecast=forecast, bias=bias,
                           close=close, m1=m1)
        d = self._d_reason(session=session, bias=bias, m1=m1, history=history)
        row["B"][b] = int(row["B"].get(b, 0)) + 1
        row["D"][d] = int(row["D"].get(d, 0)) + 1
        row["updates"] = int(row.get("updates", 0)) + 1
        sample = {
            "time": round(stamp, 3), "session": session, "bias": bias,
            "close": close, "m1_direction": str(m1.get("direction") or "").upper(),
            "m1_score": int(_float(m1.get("score"), 0) or 0),
            "B": b, "D": d
        }
        samples = row.setdefault("samples", [])
        if (not samples or samples[-1]["B"] != b or samples[-1]["D"] != d
                or row["updates"] % 30 == 0):
            samples.append(sample)
            row["samples"] = samples[-35:]
        self._mark()

    @staticmethod
    def _source_key(signal):
        stamp, entry = _float(signal.get("time")), _float(signal.get("entry"))
        if stamp is None or entry is None:
            return None
        return "%s|%s|%s|%s|%.3f|%.3f" % (
            signal.get("day"), signal.get("symbol"), signal.get("mode"),
            signal.get("direction"), stamp, entry
        )

    @staticmethod
    def _volatility(history):
        sample = [r for r in (history or [])[-12:] if isinstance(r, dict)]
        ranges = []
        for row in sample:
            hi, lo = _float(row.get("high")), _float(row.get("low"))
            if hi is not None and lo is not None and lo > 0 and hi >= lo:
                ranges.append(hi - lo)
        closes = [_float(r.get("close")) for r in sample]
        jumps = [abs(a-b) for a,b in zip(closes, closes[1:])
                 if a is not None and b is not None]
        return {
            "max_bar_points": round(max(ranges, default=0), 3),
            "max_close_jump_points": round(max(jumps, default=0), 3),
            "history_bars": len(sample),
            "spike_flag": bool(len(sample) >= 3 and (
                max(ranges, default=0) >= 8 or max(jumps, default=0) >= 6))
        }

    def _discover(self, signals, day, stamp, history, forecast, discipline=None):
        trades = self.state["trades"]
        changed = False
        for sig in signals[-150:]:
            if not isinstance(sig, dict) or sig.get("day") != day:
                continue
            if sig.get("execution") != "SHADOW_ONLY":
                continue
            t = _float(sig.get("time"))
            entry, sl = _float(sig.get("entry")), _float(sig.get("sl"))
            direction = str(sig.get("direction") or "").upper()
            if (t is None or entry is None or sl is None or
                    direction not in ("BUY", "SELL")):
                continue
            # Never retroactively use unseen candles from before this process.
            if stamp < t or stamp - t > 120 or entry <= 0 or abs(sl-entry) < .01:
                continue
            if (sl-entry) * _sign(direction) >= 0:
                continue
            key = self._source_key(sig)
            if not key or key in trades:
                continue
            risk = round(abs(entry-sl), 3)
            tracks = {
                name: {"status": "OPEN", "be_active": False,
                       "observations": 0, "exit_points": None,
                       "level": None, "source": None}
                for name in SCENARIOS
            }
            trades[key] = {
                "key": key, "day": day, "time": t, "symbol": sig.get("symbol"),
                "mode": sig.get("mode"), "direction": direction,
                "entry": entry, "sl": sl,
                "tp1_original": _float(sig.get("tp1")),
                "score": _float(sig.get("score")),
                "risk_points": risk,
                "risk_band": "LE_3_5" if risk <= 3.5 else (
                    "LE_6" if risk <= 6 else "GT_6"),
                "forecast_status_at_observation":
                    str((forecast or {}).get("live_status") or "UNKNOWN"),
                "volatility_at_observation": self._volatility(history),
                "tracks": tracks
            }
            trades[key]["J_BAR"] = {"status":"OPEN","stage":0,"observations":0,
                                      "realized_points":0.0,"exit_points":None}
            if sig.get("mode") == Q_MODE:
                trades[key]["research_q"] = sig.get("research_setup", {})
            elif sig.get("mode") in T_MODES:
                trades[key]["research_t"] = {"version": TUV_VERSION,
                                               "setup": sig.get("research_setup", {})}
            elif sig.get("mode") in Z_MODES:
                trades[key]["research_z"] = sig.get("research_setup", {})
            elif sig.get("mode") in NOP_MODES:
                trades[key]["research_nop"] = {
                    "version": NOP_VERSION, "setup": sig.get("research_setup", {})
                }
                if sig.get("mode") == O_MODE:
                    trades[key]["research_nop"]["pre_ny_window"] = self._o_window(t)
            elif sig.get("mode") in KLM_MODES:
                trades[key]["research_klm"] = {
                    "version": KLM_VERSION,
                    "setup": sig.get("research_setup", {}),
                    "anti_chase": self._anti_chase(history, direction)
                }
            else:
                trades[key]["research_ghij"] = {
                    "version": EXPERIMENT_VERSION,
                    "anti_chase": self._anti_chase(history, direction),
                    "J": {"status": "OPEN", "stage": 0, "observations": 0,
                          "realized_points": 0.0, "exit_points": None}
                }
            if sig.get("mode") not in (G_MODE, *EXTRA_MODES):
                trades[key]["research_uv"] = self._uv_entry(trades[key], history, stamp)
            if sig.get("mode") not in (G_MODE, *EXTRA_MODES) and discipline is not None:
                trades[key]["discipline_p"] = self._p_entry(
                    trades[key], discipline, stamp, history, forecast)
            if sig.get("mode") in X_MODES:
                trades[key]["research_x"] = self._x_entry(trades[key], forecast, stamp, discipline)
            trades[key]["research_aa"] = self._aa_init(trades[key],history,stamp)
            changed = True
        if changed:
            # Preserve the old research retention budget; Z has its own cap.
            for cohort, cap in (([k for k,t in trades.items() if t.get("mode") not in Z_MODES],self.max_trades),
                                ([k for k,t in trades.items() if t.get("mode") in Z_MODES],400)):
                if len(cohort)>cap:
                    sorted_keys=sorted(cohort,key=lambda k:trades[k].get("time",0))
                    for key in sorted_keys[:len(cohort)-cap]:
                        del trades[key]
            self._mark()

    @staticmethod
    def _anti_chase(history, direction):
        # Use only snapshots already available at the observation.
        rows = history[-12:]
        if len(rows) < 12 or any(not isinstance(r, dict) for r in rows):
            return {"status": "UNKNOWN"}
        closes = [_float(r.get("close")) for r in rows]
        if any(p is None or p <= 0 for p in closes):
            return {"status": "UNKNOWN"}
        sign = _sign(direction)
        extension = max(0.0, sign * (closes[-1] - closes[-6]))
        spike = ShadowLabV487._volatility(rows)["spike_flag"]
        return {"status": "BLOCK" if spike or extension >= 6.0 else "PASS",
                "extension_5_steps": round(extension, 3), "spike": spike}

    def _pullback(self, *, data, day, stamp, session, forecast, bias, m1, history):
        # Research only. Separate from the existing v48.18 G recorder.
        row = self._day(day)
        stats = row.setdefault("G_reasons", {})
        def record(reason):
            stats[reason] = stats.get(reason, 0) + 1
        if session not in ("EUROPE", "NEWYORK"):
            record("OUTSIDE_SESSION")
            return
        if (not isinstance(forecast, dict) or
                str(forecast.get("live_status") or "UNKNOWN").upper() not in
                ("VALID", "REVISED", "WEAKENING") or bias not in ("BUY", "SELL")):
            record("FORECAST_UNAVAILABLE")
            return
        if (m1.get("confirmed") is not True or
                str(m1.get("direction") or "").upper() != bias or
                (_float(m1.get("score"), 0) or 0) < 6):
            record("M1_NOT_ALIGNED")
            return
        rows = history[-12:]
        close = _float(data.get("close"))
        if len(rows) != 12 or any(not isinstance(r, dict) for r in rows) or close is None:
            record("HISTORY_MISSING")
            return
        closes = [_float(r.get("close")) for r in rows]
        times = [_float(r.get("time")) for r in rows]
        if (any(p is None or p <= 0 for p in closes) or
                any(t is None for t in times) or
                any(b <= a or b-a > 180 for a, b in zip(times, times[1:])) or
                stamp < times[-1] or stamp-times[-1] > 90 or
                abs(closes[-1]-close) > 0.001):
            record("HISTORY_INVALID_OR_STALE")
            return
        sign = _sign(bias)
        x = [sign*p for p in closes]
        peak = x[5]
        retrace = min(x[6:11])
        if peak-x[0] < 3 or peak-retrace < 1.5 or x[-1]-retrace < .75:
            record("PULLBACK_NOT_READY")
            return
        if x[-1] <= x[-2] or x[-1] > peak+1:
            record("RESUMPTION_OR_CHASE")
            return
        if self._volatility(rows)["spike_flag"]:
            record("VOLATILITY_SPIKE")
            return
        lows = [_float(r.get("low")) for r in rows[6:]]
        highs = [_float(r.get("high")) for r in rows[6:]]
        if any(lo is None or hi is None or lo <= 0 or hi < lo
               for lo, hi in zip(lows, highs)):
            record("RANGE_INVALID")
            return
        sl = round(min(lows)-.8 if sign == 1 else max(highs)+.8, 3)
        risk = (close-sl)*sign
        if not 2 <= risk <= 6:
            record("STOP_OUTSIDE_2_TO_6")
            return
        symbol = str(data.get("symbol") or "XAUUSD").upper()
        cooldowns = row.setdefault("G_last", {})
        slot = symbol + "|" + session + "|" + bias
        last = _float(cooldowns.get(slot))
        if last is not None and stamp-last < 1200:
            record("COOLDOWN")
            return
        # A fresh setup is necessary for a new entry even after BE.
        previous = [t for t in self.state["trades"].values()
                    if t.get("day") == day and t.get("symbol") == symbol
                    and t.get("direction") == bias and t.get("mode") == G_MODE]
        if any(t["tracks"]["TP3"]["status"] == "OPEN" for t in previous):
            record("VIRTUAL_POSITION_OPEN")
            return
        signal = {"day": day, "symbol": symbol, "mode": G_MODE,
                  "direction": bias, "time": stamp, "entry": close, "sl": sl,
                  "tp1": close+sign*3, "score": _float(m1.get("score")),
                  "execution": "SHADOW_ONLY"}
        self._discover([signal], day, stamp, history, forecast)
        key = self._source_key(signal)
        if key in self.state["trades"]:
            cooldowns[slot] = stamp
            record("GENERATED")
        else:
            record("NOT_IMPORTED")

    def _kl_observe(self, *, data, day, stamp, session, forecast, bias, m1, history):
        """Independent virtual research entries using only available snapshots.
        Confirmed M1 in app.py already requires stable Session Thesis.
        K studies conflict with the directional map; L studies local RANGE breaks.
        """
        row = self._day(day)
        reasons = row.setdefault("KL_reasons", {})
        direction = str(m1.get("direction") or "").upper()
        status = str((forecast or {}).get("live_status") or "").upper()
        close = _float(data.get("close"))
        symbol = str(data.get("symbol") or "XAUUSD").upper()
        rows = history[-12:]

        def evaluate(mode):
            counts = reasons.setdefault(mode, {})
            def record(reason):
                counts[reason] = int(counts.get(reason, 0)) + 1

            if session not in ("EUROPE", "NEWYORK"):
                return record("OUTSIDE_SESSION")
            if not isinstance(forecast, dict) or status not in ("VALID", "REVISED", "WEAKENING"):
                return record("FORECAST_UNAVAILABLE")
            if mode == K_MODE and bias not in ("BUY", "SELL"):
                return record("NEEDS_DIRECTIONAL_MAP")
            if mode == L_MODE and bias != "RANGE":
                return record("NEEDS_RANGE_MAP")
            if direction not in ("BUY", "SELL") or (mode == K_MODE and direction == bias):
                return record("DIRECTION_NOT_ELIGIBLE")
            score = _float(m1.get("score"), 0) or 0
            if (m1.get("confirmed") is not True or m1.get("bos") is not True
                    or score < (6 if mode == K_MODE else 7)):
                return record("M1_NOT_CONFIRMED_BOS")
            if (str(m1.get("preferred") or "").upper() != direction
                    or str(m1.get("session") or "").upper() != session
                    or (_float(m1.get("candidate_count"), 0) or 0) < 2):
                return record("THESIS_NOT_STABLE")
            if (close is None or close <= 0 or len(rows) != 12
                    or any(not isinstance(r, dict) for r in rows)):
                return record("HISTORY_MISSING")
            closes = [_float(r.get("close")) for r in rows]
            times = [_float(r.get("time")) for r in rows]
            lows = [_float(r.get("low")) for r in rows]
            highs = [_float(r.get("high")) for r in rows]
            if (any(p is None or p <= 0 for p in closes)
                    or any(t is None for t in times)
                    or any(lo is None or hi is None or lo <= 0 or hi < lo
                           for lo, hi in zip(lows, highs))
                    or any(not lo <= p <= hi for lo, p, hi in zip(lows, closes, highs))
                    or any(b <= a or b-a > 180 for a,b in zip(times,times[1:]))
                    or stamp < times[-1] or stamp-times[-1] > 90
                    or abs(closes[-1]-close) > .001):
                return record("HISTORY_INVALID_OR_STALE")

            sign = _sign(direction)
            x = [sign*p for p in closes]
            if mode == K_MODE:
                prior_impulse = x[0]-min(x[1:7])
                recovery = x[-1]-min(x[1:9])
                if prior_impulse < 2.5 or recovery < 2.0:
                    return record("REVERSAL_STRUCTURE_MISSING")
                boundary = max(highs[-4:-1]) if sign == 1 else min(lows[-4:-1])
                stop_window = 5
            else:
                prior_impulse = None
                recovery = x[-1]-x[-7]
                if recovery < 1.5:
                    return record("DIRECTIONAL_DRIFT_LT_1_5")
                boundary = max(highs[-7:-1]) if sign == 1 else min(lows[-7:-1])
                stop_window = 4

            if sign*(close-boundary) < .2 or x[-1] <= x[-2]:
                return record("LOCAL_BREAK_NOT_CONFIRMED")
            if self._volatility(rows)["spike_flag"]:
                return record("VOLATILITY_SPIKE")
            if sign*(close-boundary) > 3 or max(0, x[-1]-x[-6]) >= 6:
                return record("ANTI_CHASE")
            sl = round(min(lows[-stop_window:])-.5 if sign == 1
                       else max(highs[-stop_window:])+.5, 3)
            risk = round(sign*(close-sl), 3)
            if not 2 <= risk <= 8:
                return record("STRUCTURAL_STOP_OUTSIDE_2_TO_8")
            keyslot = "|".join((mode, symbol, session, direction))
            last = row.setdefault("KL_last", {})
            previous = _float(last.get(keyslot))
            if previous is not None and stamp-previous < 1200:
                return record("COOLDOWN")
            existing = [t for t in self.state["trades"].values()
                        if t.get("day") == day and t.get("symbol") == symbol
                        and t.get("mode") == mode]
            if len(existing) >= 6:
                return record("DAILY_RESEARCH_CAP")
            if any(t["tracks"]["TP3"]["status"] == "OPEN" for t in existing):
                return record("VIRTUAL_POSITION_OPEN")
            map_level = _float(forecast.get("live_working_high" if sign == 1 else "live_working_low"),
                               _float(forecast.get("working_high" if sign == 1 else "working_low")))
            setup = {"session": session, "forecast_bias": bias,
                     "local_break_level": round(boundary, 3),
                     "map_break": (sign*(close-map_level) > 0 if map_level is not None
                                   and map_level > 0 else None),
                     "prior_impulse": round(prior_impulse, 3) if prior_impulse is not None else None,
                     "recovery_or_drift": round(recovery, 3)}
            signal = {"day": day, "symbol": symbol, "mode": mode, "direction": direction,
                      "time": stamp, "entry": close, "sl": sl, "tp1": close+sign*3,
                      "score": score, "execution": "SHADOW_ONLY", "research_setup": setup}
            self._discover([signal], day, stamp, history, forecast)
            if self._source_key(signal) in self.state["trades"]:
                last[keyslot] = stamp
                return record("GENERATED")
            return record("NOT_IMPORTED")

        for mode in KLM_MODES:
            evaluate(mode)

    def _klm_report(self, day, all_trades, include_trades):
        answer = {"version": KLM_VERSION, "execution": "SHADOW_ONLY",
                  "warning": "K/L are new virtual entries, isolated from historical baseline and G/H/I/J. "
                             "L tests local breaks inside or outside the RANGE map. M is a selection, not an extra trade. "
                             "Nominal points before costs; no broker fills."}
        day_row = self._day(day)
        for mode, label in ((K_MODE, "K_EARLY_REVERSAL_V2"), (L_MODE, "L_RANGE_BREAKOUT")):
            rows = [r for r in all_trades if r.get("mode") == mode]
            section = {"scenarios": {s:self._experiment_stats(rows, s) for s in SCENARIOS},
                       "reasons": day_row.get("KL_reasons", {}).get(mode, {})}
            if include_trades:
                section["trades"] = sorted(rows, key=lambda r:r["time"])[-100:]
            answer[label] = section
        # M is intentionally a fixed, prospective intersection of three existing rules.
        candidates = [r for r in all_trades if r.get("mode") == "RANGE_M1_SCOUT"]
        selected, rejected, unknown = [], [], []
        for r in candidates:
            anti = r.get("research_ghij", {}).get("anti_chase", {}).get("status", "UNKNOWN")
            risk = _float(r.get("risk_points"))
            if anti not in ("PASS", "BLOCK") or risk is None:
                unknown.append(r)
            elif 3.5 < risk <= 6 and anti == "PASS":
                selected.append(r)
            else:
                rejected.append(r)
        answer["M_FUSION_QUALITY"] = {
            "selection": "RANGE_M1_SCOUT + 3.5 < original risk <= 6 + I PASS",
            "baseline": self._experiment_stats(candidates),
            "selected": self._experiment_stats(selected),
            "rejected": self._experiment_stats(rejected),
            "unknown": self._experiment_stats(unknown),
            "note": "For dates before deployment this is retrospective, not a new forward signal."
        }
        if include_trades:
            answer["M_FUSION_QUALITY"]["selected_keys"] = [r["key"] for r in selected]
        return answer

    @staticmethod
    def _nop_history(history, stamp, close):
        rows = history[-12:]
        if len(rows) != 12 or close is None or close <= 0 or any(not isinstance(r, dict) for r in rows):
            return None
        values = [[_float(r.get(k)) for k in ("time", "close", "high", "low")] for r in rows]
        if any(any(v is None for v in r) for r in values):
            return None
        times, closes, highs, lows = zip(*values)
        if (any(not 0 < lo <= p <= hi for p,hi,lo in zip(closes,highs,lows))
                or any(not 0 < b-a <= 180 for a,b in zip(times,times[1:]))
                or not 0 <= stamp-times[-1] <= 90 or abs(closes[-1]-close) > .001):
            return None
        return closes, highs, lows

    def _nop_observe(self, *, data, day, stamp, session, forecast, bias, m1, history):
        """N/O are price-pattern hypotheses, not proof of actual liquidity or broker fills."""
        row = self._day(day)
        close = _float(data.get("close"))
        symbol = str(data.get("symbol") or "XAUUSD").upper()
        reasons = row.setdefault("NO_reasons", {})

        def evaluate(mode):
            counts = reasons.setdefault(mode, {})
            def record(reason):
                counts[reason] = int(counts.get(reason, 0)) + 1
            if (mode == N_MODE and session not in ("EUROPE", "NEWYORK")
                    or mode == O_MODE and session != "PRE_NY"):
                return record("OUTSIDE_SESSION")
            series = self._nop_history(history, stamp, close)
            if series is None:
                return record("HISTORY_INVALID_OR_STALE")
            closes, highs, lows = series
            setup = {"session": session, "forecast_bias": bias or None}
            if mode == N_MODE:
                # The penultimate snapshot sweeps a pre-existing 10-bar level;
                # the last snapshot must confirm a rejection in closed price.
                low, high = min(lows[:-2]), max(highs[:-2])
                up = lows[-2] <= low-.3 and closes[-2] >= low+.2
                down = highs[-2] >= high+.3 and closes[-2] <= high-.2
                if up and down:
                    return record("BOTH_SIDES_SWEEP_AMBIGUOUS")
                if not (up or down):
                    if closes[-2] < low-.3 and close < low or closes[-2] > high+.3 and close > high:
                        return record("BREAK_CONTINUATION_OBSERVED")
                    return record("NO_SWEEP_RECLAIM")
                direction = "BUY" if up else "SELL"
                level = low if up else high
                sign = _sign(direction)
                if sign*(close-closes[-2]) < .5 or sign*(close-level) < .5:
                    return record("RECLAIM_NOT_CONFIRMED")
                sl = round(lows[-2]-.5 if up else highs[-2]+.5, 3)
                # Independent local price confirmation; track external M1 agreement
                # rather than requiring forecast-dependent Thesis/M1.
                setup.update({"level": level, "sweep_extreme": lows[-2] if up else highs[-2],
                              "m1_aligned": bool(m1.get("confirmed") and m1.get("direction") == direction),
                              "confirmation": "NEXT_SNAPSHOT_CLOSE"})
            else:
                # PRE_NY M1 timing in app is disabled by design. Use local
                # snapshots only; do not alter its live session restrictions.
                drift = close-closes[-7]
                direction = "BUY" if drift >= 2 else "SELL" if drift <= -2 else ""
                if not direction:
                    return record("DRIFT_LT_2")
                sign = _sign(direction)
                level = max(highs[-7:-1]) if sign == 1 else min(lows[-7:-1])
                if sign*(close-level) < .3 or sign*(close-closes[-2]) < .5:
                    return record("LOCAL_BREAK_NOT_CONFIRMED")
                sl = round(min(lows[-4:])-.5 if sign == 1 else max(highs[-4:])+.5, 3)
                setup.update({"level": level, "drift": round(drift, 3),
                              "confirmation": "LOCAL_PRICE_ONLY_PRE_NY"})
            risk = round(sign*(close-sl), 3)
            if not 2 <= risk <= 8:
                return record("STRUCTURAL_STOP_OUTSIDE_2_TO_8")
            anti = self._anti_chase(history, direction)
            if anti["status"] != "PASS" or sign*(close-level) > 4:
                return record("ANTI_CHASE_OR_SPIKE")
            existing = [t for t in self.state["trades"].values()
                        if t.get("day") == day and t.get("symbol") == symbol and t.get("mode") == mode]
            if len(existing) >= 6:
                return record("DAILY_RESEARCH_CAP")
            if any(t["tracks"]["TP3"]["status"] == "OPEN" for t in existing):
                return record("VIRTUAL_POSITION_OPEN")
            if existing and stamp-max(t["time"] for t in existing) < 1200:
                return record("COOLDOWN")
            sig = {"day": day, "symbol": symbol, "mode": mode, "direction": direction,
                   "time": stamp, "entry": close, "sl": sl, "tp1": close+sign*3,
                   "score": _float(m1.get("score")), "execution": "SHADOW_ONLY",
                   "research_setup": setup}
            self._discover([sig], day, stamp, history, forecast)
            return record("GENERATED" if self._source_key(sig) in self.state["trades"] else "NOT_IMPORTED")
        for mode in NOP_MODES:
            evaluate(mode)

    def _p_context(self, day, data, stamp, session, forecast, bias, m1):
        # Record extension reached for the active revision, never the old map.
        close = _float(data.get("close"))
        ext_reached = None
        if isinstance(forecast, dict) and bias in ("BUY", "SELL"):
            revision = int(_float(forecast.get("revision_count"), 0) or 0)
            ext = _float(forecast.get("live_extension" if revision > 0 else "extension"))
            if ext is not None and ext > 0 and close is not None and close > 0:
                symbol = str(data.get("symbol") or "XAUUSD").upper()
                key = "|".join((symbol, session, str(revision), bias, str(ext)))
                reached = self._day(day).setdefault("P_extensions", {})
                edge = _float(data.get("high" if bias == "BUY" else "low"), close)
                if edge is None or edge <= 0:
                    edge = close
                hit = _sign(bias)*(max(close,edge) if bias == "BUY" else min(close,edge)) >= _sign(bias)*ext
                reached[key] = bool(reached.get(key) or hit or (revision == 0 and forecast.get("extension_notified") is True))
                ext_reached = reached[key]
        return {"session": session, "bias": bias, "price": close, "extension_reached": ext_reached,
                "thesis": str(m1.get("preferred") or "").upper(),
                "status": str((forecast or {}).get("live_status") or "").upper()}

    @staticmethod
    def _p_entry(trade, context, stamp, history, forecast):
        flags = []
        if (not context.get("session") or not context.get("price")
                or stamp-trade["time"] > 5 or abs(trade["entry"]-context["price"]) > .01):
            return {"status": "UNKNOWN", "flags": ["ENTRY_CONTEXT_UNAVAILABLE"]}
        direction = trade["direction"]
        if context["status"] == "WEAKENING":
            flags.append("FORECAST_WEAKENING")
        if context["thesis"] in ("BUY", "SELL") and context["thesis"] != direction:
            flags.append("THESIS_OPPOSITE")
        if context["bias"] == direction and context["extension_reached"] is True:
            flags.append("EXTENSION_REACHED")
        try:
            local = datetime.fromtimestamp(stamp, ZoneInfo(os.getenv("USER_TIMEZONE", "Europe/Rome")))
            prefix = {"EUROPE": "EUROPE", "NEWYORK": "NY"}.get(context["session"])
            if prefix:
                end = int(os.getenv(prefix+"_SESSION_END_HOUR", "12" if prefix == "EUROPE" else "17"))*60 + int(os.getenv(prefix+"_SESSION_END_MINUTE", "30"))
                if 0 <= end-(local.hour*60+local.minute) <= 10:
                    flags.append("LAST_10_MINUTES")
        except (ValueError, KeyError, OverflowError, OSError):
            return {"status": "UNKNOWN", "flags": ["SESSION_CLOCK_UNAVAILABLE"]}
        if not 3.5 < trade["risk_points"] <= 6:
            flags.append("RISK_OUTSIDE_MIDDLE_BAND")
        anti = trade.get("research_ghij", {}).get("anti_chase", {}).get("status")
        if anti == "BLOCK":
            flags.append("ANTI_CHASE")
        missing = (context["status"] not in ("VALID", "REVISED", "WEAKENING")
                   or context["thesis"] not in ("BUY", "SELL")
                   or anti != "PASS" and anti != "BLOCK"
                   or context["bias"] == direction and context["extension_reached"] is None)
        return {"status": "BLOCK" if flags else "UNKNOWN" if missing else "PASS",
                "flags": flags, "context": context}

    @staticmethod
    def _o_window(stamp):
        try:
            local = datetime.fromtimestamp(stamp, ZoneInfo(os.getenv("USER_TIMEZONE", "Europe/Rome")))
            end = int(os.getenv("NY_SESSION_START_HOUR", "14"))*60 + int(os.getenv("NY_SESSION_START_MINUTE", "30"))
            remaining = end-local.hour*60-local.minute
            return "LAST_30_MIN" if 0 < remaining <= 30 else "EARLIER_PRE_NY" if remaining > 30 else "UNKNOWN"
        except (ValueError, TypeError, KeyError, OverflowError, OSError):
            return "UNKNOWN"

    def _nop_report(self, day, all_trades, include_trades):
        out = {"version": NOP_VERSION, "execution": "SHADOW_ONLY",
               "warning": "N/O virtual local-price patterns; P filters existing entries, not additional trades. "
                          "No claim of actual liquidity, broker fills, costs or first-touch ordering."}
        for mode, name in ((N_MODE, "N_LIQUIDITY_SWEEP"), (O_MODE, "O_PRE_NY_HUNTER")):
            rows = [r for r in all_trades if r.get("mode") == mode]
            out[name] = {"scenarios": {s:self._experiment_stats(rows,s) for s in SCENARIOS},
                         "reasons": self._day(day).get("NO_reasons", {}).get(mode, {})}
            if mode == O_MODE:
                def window(r):
                    return r.get("research_nop", {}).get("pre_ny_window") or self._o_window(r["time"])
                out[name]["time_windows"] = {
                    k:{s:self._experiment_stats([r for r in rows if window(r)==k],s) for s in SCENARIOS}
                    for k in ("EARLIER_PRE_NY","LAST_30_MIN","UNKNOWN")}
                out[name]["window_note"] = "Read-only slice; older entries classified retrospectively using current NY start/timezone. No change to O entry rules."
            if include_trades:
                out[name]["trades"] = sorted(rows,key=lambda r:r["time"])[-100:]
        base = [r for r in all_trades if r.get("mode") not in (G_MODE, *EXTRA_MODES)]
        def status(r):
            return r.get("discipline_p", {}).get("status", "UNKNOWN")
        out["P_DISCIPLINE_GUARD"] = {
            "baseline": self._experiment_stats(base),
            "groups": {s:self._experiment_stats([r for r in base if status(r)==s])
                       for s in ("PASS","BLOCK","UNKNOWN")},
            "flags": dict(Counter(f for r in base for f in r.get("discipline_p", {}).get("flags", []))),
            "note": "Unknown context is not treated as PASS. Multiple flags can refer to one entry."
        }
        if include_trades:
            out["P_DISCIPLINE_GUARD"]["decisions"] = [
                {"key":r["key"], **r.get("discipline_p", {"status":"UNKNOWN","flags":["LEGACY"]})}
                for r in base]
        return out

    def _qrs_samples(self, symbol, stamp, close):
        # Receipt-minute close proxy, NOT exchange candle timestamps.
        # Keep last received close per minute; never backfill or interpolate gaps.
        store = self.state.setdefault("QRS_minutes", {})
        rows = store.setdefault(symbol, [])
        minute = int(stamp//60)
        if close is not None and close > 0:
            if not rows or minute > rows[-1][0]:
                rows.append([minute,close])
            elif minute == rows[-1][0]:
                rows[-1][1] = close
            rows[:] = [r for r in rows[-QRS_HISTORY_MINUTES:] if r[0] >= minute-QRS_HISTORY_MINUTES]
        return [r for r in rows if r[0] < minute]

    @staticmethod
    def _qrs_structure(rows, stamp, width):
        # Only full, contiguous completed buckets from receipt-minute closes.
        # High/low here are extrema of sampled closes, not native OHLC.
        now = int(stamp//60)
        buckets = {}
        for minute, price in rows:
            bucket = minute//width
            if (bucket+1)*width <= now:
                buckets.setdefault(bucket,[]).append((minute,price))
        bars = []
        end = now//width-1
        # Short frames retain the original contiguous-window definition.
        # H1 can use older complete hours across gaps, but a pivot must have
        # two immediately adjacent complete neighbours. Never bridge a gap
        # to manufacture a swing. Require a recent complete hour and recent pivots.
        horizon = 72 if width == 60 else 32
        for k in range(end,end-horizon,-1):
            values = buckets.get(k,[])
            if [r[0] for r in values] != list(range(k*width,(k+1)*width)):
                if width != 60 or k == end:
                    break
                continue
            p = [r[1] for r in values]
            bars.append((max(p),min(p),p[-1],k))
        bars.reverse()
        out = {"direction":"UNKNOWN","complete_buckets":len(bars),"minutes":width}
        if width == 60:
            out["history_hours"] = 72
            out["missing_buckets_in_span"] = (bars[-1][3]-bars[0][3]+1-len(bars)) if bars else 0
            out["source"] = "COMPLETE_RECEIPT_MINUTE_CLOSE_BUCKETS"
        if len(bars) < 7:
            return out
        highs, lows = [], []
        for i in range(1,len(bars)-1):
            if bars[i-1][3]+1 != bars[i][3] or bars[i][3]+1 != bars[i+1][3]:
                continue
            if bars[i][0] > max(bars[i-1][0],bars[i+1][0]):
                highs.append((bars[i][0],bars[i][3]))
            if bars[i][1] < min(bars[i-1][1],bars[i+1][1]):
                lows.append((bars[i][1],bars[i][3]))
        if len(highs)<2 or len(lows)<2:
            return out
        if width == 60 and (end-highs[-1][1]>24 or end-lows[-1][1]>24):
            return out
        h0,h1 = (x[0] for x in highs[-2:])
        l0,l1 = (x[0] for x in lows[-2:])
        eps = .2
        hh,hl = h1-h0>=eps,l1-l0>=eps
        lh,ll = h0-h1>=eps,l0-l1>=eps
        out.update({"direction":"BUY" if hh and hl else "SELL" if lh and ll else "RANGE",
                    "highs":[h0,h1],"lows":[l0,l1],
                    "high_label":"HH" if hh else "LH" if lh else "EQ",
                    "low_label":"HL" if hl else "LL" if ll else "EQ"})
        return out

    @staticmethod
    def _r_local(frames, direction):
        states = [frames[n]["direction"] for n in ("M1","M5","M15")]
        if "UNKNOWN" in states:
            return "UNKNOWN"
        if all(x==direction for x in states):
            return "ALIGNED"
        if states[0]==states[1]==direction and states[2] in ("BUY","SELL") and states[2]!=direction:
            return "LOCAL_COUNTERTREND"
        return "MIXED"

    @staticmethod
    def _s_local(frames,direction,m1,discipline,p_context,anti):
        # Separate prospective variant: RANGE neutral, >=2 of 3 local
        # structures agree, no explicit opposite direction; H1 optional.
        # Preserve P risk, timing, extension, Thesis and anti-chase flags.
        flags=list(p_context["flags"])
        states=[frames[n]["direction"] for n in ("M1","M5","M15")]
        if any(x in ("BUY","SELL") and x!=direction for x in states):
            flags.append("LOCAL_STRUCTURE_OPPOSITE")
        if "UNKNOWN" not in states and states.count(direction)<2:
            flags.append("LOCAL_AGREEMENT_LT_2")
        if m1.get("confirmed") is not True or str(m1.get("direction") or "").upper()!=direction:
            flags.append("M1_NOT_CONFIRMED")
        if anti=="BLOCK" and "ANTI_CHASE" not in flags:
            flags.append("ANTI_CHASE")
        missing=("UNKNOWN" in states or anti!="PASS" or
                 discipline["status"] not in ("VALID","REVISED","WEAKENING") or
                 discipline["thesis"] not in ("BUY","SELL") or
                 discipline["bias"]==direction and discipline["extension_reached"] is None)
        return {"status":"BLOCK" if flags else "UNKNOWN" if missing else "PASS",
                "flags":flags,"aligned_frames":states.count(direction)}

    def _qrs_observe(self, *, data, day, stamp, session, forecast, bias, m1, history, discipline):
        close = _float(data.get("close"))
        symbol = str(data.get("symbol") or "XAUUSD").upper()
        rows = self._qrs_samples(symbol,stamp,close)
        frames = {name:self._qrs_structure(rows,stamp,width)
                  for name,width in (("M1",1),("M5",5),("M15",15),("H1",60))}
        row = self._day(day)
        row["QRS_latest"] = {"time":stamp,"frames":frames}
        reasons = row.setdefault("Q_reasons",{})
        def record(reason):
            reasons[reason] = reasons.get(reason,0)+1
        local = frames["M1"]
        # Q: crossing a confirmed structural swing, never using a future pivot.
        if session not in ("EUROPE","NEWYORK","PRE_NY"):
            record("OUTSIDE_SESSION")
        elif close is None or close<=0 or local["direction"]=="UNKNOWN" or not rows:
            record("STRUCTURE_UNAVAILABLE")
        else:
            prev = rows[-1][1]
            high,low = local["highs"][-1],local["lows"][-1]
            direction = "BUY" if prev<=high+.2<close else "SELL" if prev>=low-.2>close else ""
            if not direction:
                record("NO_FRESH_STRUCTURE_BREAK")
            elif self._anti_chase(history,direction)["status"]!="PASS":
                record("ANTI_CHASE_OR_UNKNOWN")
            else:
                sign = _sign(direction)
                level = high if sign==1 else low
                sl = round(low-.5 if sign==1 else high+.5,3)
                risk = round(sign*(close-sl),3)
                existing = [t for t in self.state["trades"].values()
                            if t.get("day")==day and t.get("symbol")==symbol and t.get("mode")==Q_MODE]
                if not 2<=risk<=8 or sign*(close-level)>3:
                    record("STRUCTURAL_RISK_OR_CHASE")
                elif sum(t.get("research_q",{}).get("session")==session for t in existing)>=Q_SESSION_CAP:
                    record("SESSION_RESEARCH_CAP")
                elif len(existing)>=6:
                    record("DAILY_RESEARCH_CAP")
                elif any(t["tracks"]["TP3"]["status"]=="OPEN" for t in existing):
                    record("VIRTUAL_POSITION_OPEN")
                elif existing and stamp-max(t["time"] for t in existing)<1200:
                    record("COOLDOWN")
                else:
                    setup = {"session":session,"structure":local,"level":level,"version":QRS_VERSION,
                             "event":"BOS" if local["direction"]==direction else
                                     "CHOCH_CANDIDATE" if local["direction"] in ("BUY","SELL") else "RANGE_BREAK"}
                    sig = {"day":day,"symbol":symbol,"mode":Q_MODE,"direction":direction,
                           "time":stamp,"entry":close,"sl":sl,"tp1":close+sign*3,
                           "score":_float(m1.get("score")),"execution":"SHADOW_ONLY","research_setup":setup}
                    self._discover([sig],day,stamp,history,forecast)
                    record("GENERATED" if self._source_key(sig) in self.state["trades"] else "NOT_IMPORTED")
        # R: entry-time classifications for fresh existing opportunities.
        # S: prospective selection of G/N setups, not an extra virtual order.
        for t in self.state["trades"].values():
            if (t.get("day")!=day or t.get("symbol")!=symbol or "research_rs" in t
                    or t.get("mode") in (*T_MODES,*Z_MODES)
                    or "J_BAR" not in t or not 0<=stamp-t["time"]<=5
                    or close is None or abs(t["entry"]-close)>.01):
                continue
            d=t["direction"]
            higher=[frames[n]["direction"] for n in ("M5","M15","H1")]
            if "UNKNOWN" in higher or local["direction"]=="UNKNOWN":
                r="UNKNOWN"
            elif all(x==d for x in higher) and local["direction"]==d:
                r="ALIGNED"
            elif higher[1]==higher[2] and higher[1] in ("BUY","SELL") and higher[1]!=d and higher[0]==local["direction"]==d:
                r="LOCAL_COUNTERTREND"
            else:
                r="MIXED"
            result={"version":QRS_VERSION,"R":r,"R_LOCAL":self._r_local(frames,d),"frames":frames}
            if t["mode"] in (G_MODE,N_MODE):
                p_context = self._p_entry(t,discipline,stamp,history,forecast)
                # N doesn't carry GH/I metadata; independently compute the same entry filter.
                anti=self._anti_chase(history,d)["status"]
                flags=list(p_context["flags"])
                if anti=="BLOCK" and "ANTI_CHASE" not in flags:
                    flags.append("ANTI_CHASE")
                if local["direction"] not in (d,"UNKNOWN"):
                    flags.append("M1_STRUCTURE_CONFLICT")
                if frames["M5"]["direction"] not in (d,"UNKNOWN"):
                    flags.append("M5_STRUCTURE_CONFLICT")
                if m1.get("confirmed") is not True or str(m1.get("direction") or "").upper()!=d:
                    flags.append("M1_NOT_CONFIRMED")
                if r=="MIXED":
                    flags.append("MTF_MIXED")
                missing=(r=="UNKNOWN" or anti=="UNKNOWN" or p_context["status"]=="UNKNOWN" and
                         (discipline["status"] not in ("VALID","REVISED","WEAKENING")
                          or discipline["thesis"] not in ("BUY","SELL")
                          or discipline["bias"]==d and discipline["extension_reached"] is None))
                result["S"]={"status":"BLOCK" if flags else "UNKNOWN" if missing else "PASS",
                             "flags":flags}
                result["S_LOCAL"]=self._s_local(frames,d,m1,discipline,p_context,anti)
            t["research_rs"]=result

    @staticmethod
    def _uv_entry(trade, history, stamp):
        """Forward entry-time selection, never backfill a missing observation."""
        result = {"version": TUV_VERSION, "U": "UNKNOWN", "V": "UNKNOWN"}
        if not 0 <= stamp-trade["time"] <= 5:
            return result
        observed = ShadowLabV487._nop_history(history, stamp, trade["entry"])
        if observed is None:
            return result
        closes, highs, lows = observed
        anti = trade.get("research_ghij", {}).get("anti_chase", {})
        status = anti.get("status", "UNKNOWN")
        if status not in ("PASS", "BLOCK"):
            return result
        middle = 3.5 < trade["risk_points"] <= 6
        result["U"] = "PASS" if middle and status == "PASS" else "BLOCK"
        result["V"] = status
        if status == "BLOCK" and anti.get("spike") is True:
            # Preserve the extension limit. Re-admit only a historical spike
            # followed by three calm snapshots and directional progression.
            extension = anti.get("extension_5_steps")
            sign = _sign(trade["direction"])
            calm = all(h-l < 8 for h,l in zip(highs[-3:], lows[-3:]))
            calm = calm and all(abs(b-a) < 6 for a,b in zip(closes[-4:-1],closes[-3:]))
            progression = all(sign*(b-a)>0 for a,b in zip(closes[-3:-1],closes[-2:]))
            if extension is not None and extension < 6 and calm and progression:
                result["V"] = "READMIT"
        return result

    @staticmethod
    def _forecast_guard_snapshot(forecast):
        # The original map reference survives revision. The lab runs after the
        # producer: this diagnoses inconsistency; it cannot suppress Telegram.
        if not isinstance(forecast, dict):
            return {"status": "UNKNOWN"}
        side = str(forecast.get("initial_bias") or forecast.get("bias") or "").upper()
        price = _float(forecast.get("entry_reference_price"))
        if side == "RANGE":
            lo,hi=_float(forecast.get("working_low")),_float(forecast.get("working_high"))
            if price is None or lo is None or hi is None or not 0<lo<hi or price<=0:
                return {"status":"UNKNOWN"}
            gap=min(price-lo,hi-price)
            return {"status":"INVALID_AT_REFERENCE" if gap<0 else "CONSISTENT_AT_REFERENCE",
                    "side":side,"reference":price,"working_low":lo,"working_high":hi,
                    "signed_distance":round(gap,3),"outside_side":
                    "BELOW" if price<lo else "ABOVE" if price>hi else None}
        level = _float(forecast.get("invalidation"))
        if side not in ("BUY", "SELL") or price is None or level is None or min(price,level)<=0:
            return {"status": "UNKNOWN"}
        gap = _sign(side)*(price-level)
        return {"status": "INVALID_AT_REFERENCE" if gap<=0 else "CONSISTENT_AT_REFERENCE",
                "side": side, "reference": price, "invalidation": level,
                "signed_distance": round(gap,3)}

    def _t_observe(self, *, data, day, stamp, session, forecast, m1, history):
        """T1/T2: causal, independent virtual experiments; no Forecast/Thesis gate."""
        row = self._day(day)
        counts = row.setdefault("T_reasons", {})
        def record(mode, reason):
            tally=counts.setdefault(mode,{})
            tally[reason]=tally.get(reason,0)+1
        if session in ("EUROPE", "NEWYORK"):
            guard=self._forecast_guard_snapshot(forecast)
            if guard["status"]!="UNKNOWN":
                guards=row.setdefault("FORECAST_GUARD",{})
                if session not in guards:
                    guards[session]={**guard,"first_observed":stamp}
        if session not in ("EUROPE","PRE_NY","NEWYORK"):
            for mode in T_MODES:
                record(mode,"OUTSIDE_SESSION")
            return
        close=_float(data.get("close"))
        symbol=str(data.get("symbol") or "XAUUSD").upper()
        valid=self._nop_history(history,stamp,close)
        frames=row.get("QRS_latest",{}).get("frames",{})
        dirs={k:frames.get(k,{}).get("direction","UNKNOWN") for k in ("H1","M15","M5","M1")}
        if valid is None or "UNKNOWN" in dirs.values():
            for mode in T_MODES:
                record(mode,"HISTORY_OR_STRUCTURE_MISSING")
            return
        closes,highs,lows=valid
        for mode in T_MODES:
            direction=dirs["M15"]
            if direction not in ("BUY","SELL"):
                record(mode,"M15_NOT_DIRECTIONAL")
                continue
            opposite="SELL" if direction=="BUY" else "BUY"
            if mode==T1_MODE:
                if dirs["H1"]!=direction or dirs["M5"] not in (opposite,"RANGE"):
                    record(mode,"NO_HIGHER_TREND_LOCAL_CORRECTION")
                    continue
            else:
                if dirs["H1"]!=opposite or dirs["M5"]!=direction:
                    record(mode,"NO_HIGHER_STRUCTURE_TRANSITION")
                    continue
                past=stamp-1800
                rows=self.state.get("QRS_minutes",{}).get(symbol,[])
                prior=[r for r in rows if r[0]<int(past//60)]
                previous=self._qrs_structure(prior,past,15)
                if previous.get("direction")!=opposite:
                    record(mode,"PRIOR_M15_OPPOSITE_UNCONFIRMED")
                    continue
            if dirs["M1"]==direction:
                record(mode,"LOCAL_ALREADY_ALIGNED")
                continue
            sign=_sign(direction)
            x=[sign*p for p in closes]
            trough=min(range(3,10),key=lambda i:x[i])
            impulse=max(x[:trough])-x[trough]
            recovery=x[-1]-x[trough]
            level=max(highs[-4:-1]) if sign==1 else min(lows[-4:-1])
            overshoot=sign*(close-level)
            if impulse<2.5 or recovery<2 or x[-1]<=x[-2] or sign*(closes[-2]-level)>.2 or overshoot<.2:
                record(mode,"NO_FRESH_RECLAIM")
                continue
            if self._anti_chase(history,direction)["status"]!="PASS":
                record(mode,"ANTI_CHASE_OR_UNKNOWN")
                continue
            sl=round(min(lows[trough:])-.5 if sign==1 else max(highs[trough:])+.5,3)
            risk=round(sign*(close-sl),3)
            if not 2<=risk<=8 or overshoot>3:
                record(mode,"STRUCTURAL_RISK_OR_CHASE")
                continue
            existing=[t for t in self.state["trades"].values()
                      if t.get("day")==day and t.get("symbol")==symbol and t.get("mode")==mode]
            if len(existing)>=6 or sum(t.get("research_t",{}).get("setup",{}).get("session")==session for t in existing)>=2:
                record(mode,"RESEARCH_CAP")
                continue
            if any(t["tracks"]["TP3"]["status"]=="OPEN" for t in existing):
                record(mode,"VIRTUAL_POSITION_OPEN")
                continue
            if existing and stamp-max(t["time"] for t in existing)<1200:
                record(mode,"COOLDOWN")
                continue
            setup={"session":session,"frames":frames,"level":level,
                   "impulse":round(impulse,3),"recovery":round(recovery,3),
                   "forecast_independent":True,"version":TUV_VERSION,
                   "m1_confirmed":m1.get("confirmed") is True,
                   "m1_direction":str(m1.get("direction") or "").upper()}
            if mode==T2_MODE:
                setup["prior_M15"]=previous
            sig={"day":day,"symbol":symbol,"mode":mode,"direction":direction,
                 "time":stamp,"entry":close,"sl":sl,"tp1":close+sign*3,
                 "score":_float(m1.get("score")),"execution":"SHADOW_ONLY","research_setup":setup}
            self._discover([sig],day,stamp,history,forecast)
            record(mode,"GENERATED" if self._source_key(sig) in self.state["trades"] else "NOT_IMPORTED")

    def _tuv_report(self, day, all_trades, include_trades):
        out={"version":TUV_VERSION,"execution":"SHADOW_ONLY",
             "note":"Forward prototypes, receipt-minute proxies, nominal points before costs. T1/T2 independent of Forecast. Guard diagnostic only; no broker or Telegram changes.",
             "FORECAST_GUARD":self._day(day).get("FORECAST_GUARD",{})}
        for mode,label in ((T1_MODE,"T1_STRUCTURAL_PULLBACK"),(T2_MODE,"T2_STRUCTURAL_REVERSAL")):
            trades=[t for t in all_trades if t["mode"]==mode]
            out[label]={"scenarios":{k:self._experiment_stats(trades,k) for k in SCENARIOS},
                        "J_BAR":self._jbar_stats(trades),
                        "reasons":self._day(day).get("T_reasons",{}).get(mode,{})}
            if include_trades:
                out[label]["trades"]=sorted(trades,key=lambda t:t["time"])[-100:]
        # Select a representative BEFORE inspecting any filter or outcome.
        # Fixed mode priority and earliest timestamp; missing forward decisions
        # remain UNKNOWN rather than retroactively promoting a duplicate.
        priority={m:i for i,m in enumerate(("TREND_CONTINUATION","RANGE_M1_SCOUT",
                                             "B_FORECAST_M1","D_EARLY_REVERSAL",
                                             "A_FORECAST_ANTICIPATORY"))}
        base=[t for t in all_trades if t["mode"] not in (G_MODE,*EXTRA_MODES)]
        unique={}
        for t in sorted(base,key=lambda t:(priority.get(t["mode"],99),t["time"],t["key"])):
            unique.setdefault((t["symbol"],round(t["time"]),t["direction"],round(t["entry"],3)),t)
        cohort=list(unique.values())
        for field,label,states in (("U","U_QUALITY_FUSION",("PASS","BLOCK","UNKNOWN")),
                                   ("V","V_POST_SPIKE_RECOVERY",("PASS","READMIT","BLOCK","UNKNOWN"))):
            def status(t):
                return t.get("research_uv",{}).get(field,"UNKNOWN")
            selected=[t for t in cohort if status(t) in ("PASS","READMIT")]
            matched=[t for t in selected if t.get("J_BAR",{}).get("exit_points") is not None
                     and t["tracks"]["TP3"]["exit_points"] is not None]
            out[label]={"baseline":self._experiment_stats(cohort),
                        "groups":{k:self._experiment_stats([t for t in cohort if status(t)==k]) for k in states},
                        "selected":{k:self._experiment_stats(selected,k) for k in SCENARIOS},
                        "matched_TP3":self._experiment_stats(matched),
                        "matched_J_BAR":self._jbar_stats(matched),
                        "raw_count":len(base),"dedup_count":len(cohort),
                        "dedup_policy":"same rounded second, symbol, direction, entry; fixed mode priority before selection",
                        "forward_only":True}
            if include_trades:
                out[label]["decisions"]=[{"key":t["key"],"status":status(t)} for t in cohort]
        return out

    @staticmethod
    def _x_entry(trade, forecast, stamp, discipline):
        """Prospective research-only churn classification at entry; never alter orders."""
        unknown = {"version": WX_VERSION, "status": "UNKNOWN"}
        if not isinstance(forecast, dict) or not isinstance(discipline, dict):
            return unknown
        t = _float(trade.get("time"))
        if t is None or not 0 <= stamp-t <= 5:
            return unknown
        session = str(discipline.get("session") or "").upper()
        map_session = str(forecast.get("forecast_session") or "").upper().replace(" ", "").replace("_", "")
        price = _float(discipline.get("price"))
        entry = _float(trade.get("entry"))
        if (session not in ("EUROPE", "NEWYORK") or map_session != session
                or forecast.get("day_key") != trade.get("day")
                or forecast.get("symbol") != trade.get("symbol")
                or price is None or entry is None or abs(price-entry) > .01):
            return unknown
        count = _float(forecast.get("revision_count"))
        revisions = forecast.get("revisions")
        initial = str(forecast.get("initial_bias") or "").upper()
        if (count is None or count < 0 or count != int(count) or not isinstance(revisions,list)
                or len(revisions) != count or initial not in ("BUY","SELL")):
            return unknown
        prior_side = initial
        changes = []
        last_created = None
        for index, rev in enumerate(revisions, 1):
            if not isinstance(rev,dict) or rev.get("revision_number") != index:
                return unknown
            created = _float(rev.get("created"))
            side = str(rev.get("bias") or "").upper()
            if (created is None or created <= 0 or created > t
                    or (last_created is not None and created <= last_created)
                    or side not in ("BUY","SELL")):
                return unknown
            last_created = created
            if side != prior_side:
                changes.append(created)
            prior_side = side
        if str(forecast.get("live_bias") or "").upper() != prior_side:
            return unknown
        block = (len(changes)>=2 and changes[-1]-changes[-2]<=3600
                 and t-changes[-1]<=1800)
        return {"version":WX_VERSION,"status":"BLOCK" if block else "PASS",
                "reason":"RECENT_DOUBLE_FLIP" if block else "NO_RECENT_DOUBLE_FLIP",
                "session":session,"flip_count":len(changes),
                "last_flip_age_seconds":round(t-changes[-1],3) if changes else None}

    @staticmethod
    def _wx_unique(rows, priority):
        # Same receipt minute, symbol, direction and rounded entry; choose using
        # only mode priority, timestamp and key, never realized performance.
        selected = {}
        for t in sorted(rows,key=lambda x:(priority.get(x.get("mode"),99),x["time"],x["key"])):
            key=(t.get("day"),t.get("symbol"),int(t["time"]//60),t["direction"],round(t["entry"],3))
            selected.setdefault(key,[]).append(t)
        return selected

    @staticmethod
    def _w_filtered_entry(trade, forecast, bias, session):
        """Prospective W research gate. Never changes the W DEMO bridge."""
        unknown = {"version": WF_VERSION, "status": "UNKNOWN",
                   "reason": "ENTRY_CONTEXT_UNAVAILABLE"}
        if str(session or "").upper() != "PRE_NY" or not isinstance(forecast, dict):
            return unknown
        direction = str(trade.get("direction") or "").upper()
        if direction not in ("BUY", "SELL"):
            return unknown
        map_session = str(forecast.get("forecast_session") or "EUROPE").upper().replace(" ", "").replace("_", "")
        if map_session and map_session != "EUROPE":
            return {"version": WF_VERSION, "status": "UNKNOWN",
                    "reason": "FORECAST_SESSION_MISMATCH"}
        if forecast.get("day_key") not in (None, trade.get("day")):
            return {"version": WF_VERSION, "status": "UNKNOWN",
                    "reason": "FORECAST_DAY_MISMATCH"}
        if forecast.get("symbol") not in (None, trade.get("symbol")):
            return {"version": WF_VERSION, "status": "UNKNOWN",
                    "reason": "FORECAST_SYMBOL_MISMATCH"}

        status = str(forecast.get("live_status") or "UNKNOWN").upper()
        live_bias = str(bias or forecast.get("live_bias") or forecast.get("bias")
                        or forecast.get("initial_bias") or "").upper()
        context = {"forecast_status": status, "forecast_bias": live_bias,
                   "target2_reached": False, "extension_reached": False,
                   "H1": "UNKNOWN", "M5": "UNKNOWN"}

        if status == "WEAKENING":
            return {"version": WF_VERSION, "status": "BLOCK",
                    "reason": "FORECAST_WEAKENING", "context": context}
        if status in ("INVALIDATED", "REASSESSING", "ARCHIVED"):
            return {"version": WF_VERSION, "status": "BLOCK",
                    "reason": "FORECAST_STATUS_" + status, "context": context}
        if status not in ("VALID", "REVISED") or live_bias not in ("BUY", "SELL"):
            return {"version": WF_VERSION, "status": "UNKNOWN",
                    "reason": "FORECAST_NOT_READY", "context": context}
        if live_bias != direction:
            return {"version": WF_VERSION, "status": "BLOCK",
                    "reason": "FORECAST_DIRECTION_OPPOSITE", "context": context}

        rev = int(_float(forecast.get("revision_count"), 0) or 0)
        t2 = _float(forecast.get("live_target2") if rev > 0 else forecast.get("target2"))
        ext = _float(forecast.get("live_extension") if rev > 0 else forecast.get("extension"))
        entry = _float(trade.get("entry"))
        sign = _sign(direction)
        t2_flag = bool(forecast.get(f"live_t2_notified_{rev}")) if rev > 0 else bool(forecast.get("target2_notified"))
        ext_flag = bool(forecast.get(f"live_ext_notified_{rev}")) if rev > 0 else bool(forecast.get("extension_notified"))
        t2_hit = bool(t2_flag or (entry is not None and t2 is not None and sign*(entry-t2) >= 0))
        ext_hit = bool(ext_flag or (entry is not None and ext is not None and sign*(entry-ext) >= 0))
        context["target2_reached"] = t2_hit
        context["extension_reached"] = ext_hit

        if t2_hit or ext_hit:
            frames = trade.get("research_rs", {}).get("frames", {})
            h1 = str(frames.get("H1", {}).get("direction") or "UNKNOWN").upper()
            m5 = str(frames.get("M5", {}).get("direction") or "UNKNOWN").upper()
            context["H1"], context["M5"] = h1, m5
            if h1 != direction or m5 != direction:
                return {"version": WF_VERSION, "status": "BLOCK",
                        "reason": "POST_TARGET_REQUIRES_H1_M5_CONFIRMATION",
                        "context": context}
            return {"version": WF_VERSION, "status": "PASS",
                    "reason": "POST_TARGET_STRUCTURE_CONFIRMED", "context": context}

        return {"version": WF_VERSION, "status": "PASS",
                "reason": "FORECAST_ALIGNED", "context": context}

    @staticmethod
    def _w_filtered_v2_entry(trade, forecast, bias, session):
        """WF2 = WF1 plus causal M15 alignment. Research-only."""
        base = ShadowLabV487._w_filtered_entry(trade, forecast, bias, session)
        result = dict(base)
        result["version"] = WF2_VERSION
        result["v1_status"] = base.get("status", "UNKNOWN")
        result["v1_reason"] = base.get("reason", "UNKNOWN")
        if base.get("status") != "PASS":
            return result

        direction = str(trade.get("direction") or "").upper()
        frames = trade.get("research_rs", {}).get("frames", {})
        m15 = str(frames.get("M15", {}).get("direction") or "UNKNOWN").upper()
        context = dict(base.get("context") or {})
        context["M15"] = m15
        result["context"] = context

        if m15 not in ("BUY", "SELL", "RANGE"):
            result["status"] = "UNKNOWN"
            result["reason"] = "M15_CONTEXT_UNAVAILABLE"
            return result
        if m15 != direction:
            result["status"] = "BLOCK"
            result["reason"] = "M15_NOT_ALIGNED"
            return result
        result["status"] = "PASS"
        result["reason"] = "FORECAST_AND_M15_ALIGNED"
        return result

    def _w_filtered_observe(self, *, day, stamp, session, forecast, bias):
        """Classify only newly observed W O/Q entries; old rows stay UNKNOWN."""
        if str(session or "").upper() != "PRE_NY":
            return
        changed = False
        for trade in self.state.get("trades", {}).values():
            if trade.get("day") != day or trade.get("mode") not in (O_MODE, Q_MODE):
                continue
            t = _float(trade.get("time"))
            if t is None or not 0 <= stamp-t <= 5:
                continue
            if trade.get("mode") == O_MODE:
                source_session = str(trade.get("research_nop", {}).get("setup", {}).get("session") or "").upper()
            else:
                source_session = str(trade.get("research_q", {}).get("session") or "").upper()
            if source_session != "PRE_NY":
                continue
            if "research_w_filtered" not in trade:
                trade["research_w_filtered"] = self._w_filtered_entry(
                    trade, forecast, bias, session
                )
                changed = True
            if "research_w_filtered_v2" not in trade:
                trade["research_w_filtered_v2"] = self._w_filtered_v2_entry(
                    trade, forecast, bias, session
                )
                changed = True
        if changed:
            self._mark()

    def _wx_report(self, day, all_trades, include_trades):
        def stats(rows):
            return {k:self._experiment_stats(rows,k) for k in SCENARIOS}
        o=[t for t in all_trades if t["mode"]==O_MODE
           and t.get("research_nop",{}).get("setup",{}).get("session")=="PRE_NY"]
        q=[t for t in all_trades if t["mode"]==Q_MODE
           and t.get("research_q",{}).get("session")=="PRE_NY"]
        groups=self._wx_unique(o+q,{O_MODE:0,Q_MODE:1})
        union=[g[0] for g in groups.values()]
        both=[g[0] for g in groups.values() if {x["mode"] for x in g}=={O_MODE,Q_MODE}]
        o_only=[g[0] for g in groups.values() if {x["mode"] for x in g}=={O_MODE}]
        q_only=[g[0] for g in groups.values() if {x["mode"] for x in g}=={Q_MODE}]
        matched=[t for t in union if t.get("J_BAR",{}).get("exit_points") is not None
                 and t["tracks"]["TP3"]["exit_points"] is not None]
        w={"raw_count":len(o)+len(q),"dedup_count":len(union),
           "O":stats(o),"Q":stats(q),"union":stats(union),
           "both":stats(both),"O_only":stats(o_only),"Q_only":stats(q_only),
           "matched_TP3":self._experiment_stats(matched),
           "matched_J_BAR":self._jbar_stats(matched),
           "dedup_policy":"same minute, symbol, direction, entry; O before Q; not additional entries"}
        if include_trades:
            w["representatives"]=[{"key":g[0]["key"],"members":[t["key"] for t in g]}
                                  for g in groups.values()]
        def wf_status(t):
            return t.get("research_w_filtered", {}).get("status", "UNKNOWN")
        wf_pass = [t for t in union if wf_status(t) == "PASS"]
        wf = {
            "version": WF_VERSION,
            "baseline": stats(union),
            "groups": {k:stats([t for t in union if wf_status(t)==k])
                       for k in ("PASS","BLOCK","UNKNOWN")},
            "selected": stats(wf_pass),
            "forward_only": True,
            "unknown_policy": "Unknown is not PASS; pre-deploy W entries are not retroactively classified.",
            "rule": "PRE_NY W only: active Europe Forecast VALID/REVISED and same direction; block WEAKENING/opposite. After Target2/extension require H1+M5 alignment.",
            "execution": "SHADOW_ONLY_NO_BROKER_ORDERS"
        }
        if include_trades:
            wf["decisions"] = [
                {"key":t["key"], **t.get("research_w_filtered",
                                         {"version":WF_VERSION,"status":"UNKNOWN",
                                          "reason":"LEGACY_OR_UNCLASSIFIED"})}
                for t in union
            ]

        def wf2_status(t):
            return t.get("research_w_filtered_v2", {}).get("status", "UNKNOWN")
        wf2_pass = [t for t in union if wf2_status(t) == "PASS"]
        wf2 = {
            "version": WF2_VERSION,
            "baseline": stats(union),
            "groups": {k:stats([t for t in union if wf2_status(t)==k])
                       for k in ("PASS","BLOCK","UNKNOWN")},
            "selected": stats(wf2_pass),
            "forward_only": True,
            "unknown_policy": "Unknown is not PASS; entries before WF2 deploy are never retroactively classified.",
            "rule": "WF1 rules plus PRE_NY M15 must match W direction. M15 RANGE/opposite blocks; missing M15 stays UNKNOWN.",
            "execution": "SHADOW_ONLY_NO_BROKER_ORDERS"
        }
        if include_trades:
            wf2["decisions"] = [
                {"key":t["key"], **t.get("research_w_filtered_v2",
                                         {"version":WF2_VERSION,"status":"UNKNOWN",
                                          "reason":"LEGACY_OR_UNCLASSIFIED"})}
                for t in union
            ]
        candidates=[t for t in all_trades if t["mode"] in X_MODES]
        unique=self._wx_unique(candidates,{X_MODES[0]:0,X_MODES[1]:1})
        cohort=[g[0] for g in unique.values()]
        def status(t):
            return t.get("research_x",{}).get("status","UNKNOWN")
        x={"baseline":stats(cohort),"raw_count":len(candidates),"dedup_count":len(cohort),
           "groups":{k:stats([t for t in cohort if status(t)==k]) for k in ("PASS","BLOCK","UNKNOWN")},
           "rule":"Two directional revisions within 3600s; block research entries until 1800s after latest flip.",
           "dedup_policy":"same minute, symbol, direction, entry; A before B",
           "forward_only":True,"unknown_policy":"Unknown is not PASS; old entries not retroactively classified."}
        if include_trades:
            x["decisions"]=[{"key":t["key"],**t.get("research_x",{"status":"UNKNOWN"})} for t in cohort]
        return {"version":WX_VERSION,"execution":"SHADOW_ONLY","W_PRE_NY_OQ":w,
                "W_FILTERED":wf,"W_FILTERED_V2":wf2,"X_FORECAST_CHURN":x,
                "note":"W is a read-only union of O/Q; W_FILTERED V1, W_FILTERED_V2 and X are prospective research classifiers only. No extra entries, no broker orders and no change to W DEMO selection. Nominal levels before costs; not portfolio PnL."}

    @staticmethod
    def _z_zones(rows, minute):
        """Frozen prior zones from complete receipt-minute close buckets, not OHLC.
        A 30-minute exclusion means a zone was known before any eligible breakout."""
        end=(minute-30)//5
        buckets={}
        for m,p in rows:
            k=m//5
            if end-72<=k<end:
                buckets.setdefault(k,[]).append((m,p))
        bars={}
        for k,values in buckets.items():
            if [r[0] for r in values]==list(range(k*5,k*5+5)):
                bars[k]=(max(r[1] for r in values),min(r[1] for r in values))
        if len(bars)<12:
            return None
        pivots={"SUPPORT":[],"RESISTANCE":[]}
        for k in sorted(bars):
            if k-1 not in bars or k+1 not in bars:
                continue
            h,l=bars[k]
            if h>max(bars[k-1][0],bars[k+1][0]):
                pivots["RESISTANCE"].append((h,k))
            if l<min(bars[k-1][1],bars[k+1][1]):
                pivots["SUPPORT"].append((l,k))
        zones=[]
        for role,points in pivots.items():
            clusters=[]
            for p,k in sorted(points):
                if not clusters or p-clusters[-1][0][0]>2:
                    clusters.append([])
                clusters[-1].append((p,k))
            for group in clusters:
                touches=[]
                for k in sorted(x[1] for x in group):
                    if not touches or k-touches[-1]>=3:
                        touches.append(k)
                if len(touches)<2:
                    continue
                zones.append({"role":role,"low":round(group[0][0]-.5,3),
                              "high":round(group[-1][0]+.5,3),
                              "touches":len(touches),"pivot_buckets":touches,
                              "known_before_minute":end*5,
                              "source":"COMPLETE_5M_RECEIPT_CLOSE_PIVOTS"})
        return zones

    @staticmethod
    def _z_candidates(zones, prices):
        """Prices: 26 consecutive completed minutes plus current receipt close.
        Return causal pattern candidates; no future candles or outcome selection."""
        out=[]
        if len(prices)!=27:
            return out
        for z in zones:
            for mode in Z_MODES:
                direction=("BUY" if z["role"]=="SUPPORT" else "SELL") if mode==Z1_MODE else (
                    "BUY" if z["role"]=="RESISTANCE" else "SELL")
                sign=_sign(direction)
                x=[sign*p for p in prices]
                lo,hi=sorted((sign*z["low"],sign*z["high"]))
                threshold=hi+.3
                if not x[-2]<=threshold<x[-1]<=hi+2.5:
                    continue
                recent=x[-5:-1]
                if not any(lo<=p<=hi for p in recent) or min(recent)<lo-.5:
                    continue
                if mode==Z2_MODE:
                    breaks=[i for i in range(1,23) if x[i-1]<=hi and x[i]>threshold]
                    if not breaks:
                        continue
                    b=breaks[-1]
                    if min(x[b:])<lo-.5 or not any(lo<=p<=hi for p in x[b+1:-1][-4:]):
                        continue
                out.append({"mode":mode,"direction":direction,"zone":z,
                            "distance":round(x[-1]-hi,3),
                            "break_minutes_ago":26-b if mode==Z2_MODE else None})
        return sorted(out,key=lambda a:(a["distance"],-a["zone"]["touches"],
                                       a["zone"]["low"],a["mode"]))

    def _z_observe(self, *, data, day, stamp, session, forecast, m1, history):
        row=self._day(day)
        counts=row.setdefault("Z_reasons",{})
        def record(mode,reason):
            d=counts.setdefault(mode,{})
            d[reason]=d.get(reason,0)+1
        if session not in ("EUROPE","PRE_NY","NEWYORK"):
            return
        close=_float(data.get("close"))
        symbol=str(data.get("symbol") or "XAUUSD").upper()
        minute=int(stamp//60)
        rows=self.state.get("QRS_minutes",{}).get(symbol,[])
        past=[r for r in rows if r[0]<minute]
        recent=past[-26:]
        zones=self._z_zones(past,minute)
        series=self._nop_history(history,stamp,close)
        valid=(zones is not None and series is not None and
               [r[0] for r in recent]==list(range(minute-26,minute)))
        candidates=self._z_candidates(zones,[r[1] for r in recent]+[close]) if valid else []
        # Z3 uses the same causal zone geometry, not an extra virtual entry.
        # Missing context stays unknown and is never filled retrospectively.
        for t in self.state["trades"].values():
            if (t.get("mode")!=T1_MODE or t.get("day")!=day or t.get("symbol")!=symbol
                    or "research_z3" in t or not 0<=stamp-t["time"]<=5
                    or close is None or abs(close-t["entry"])>.01):
                continue
            matching=[c for c in candidates if c["direction"]==t["direction"]]
            t["research_z3"]={"version":Z_VERSION,"status":
                "UNKNOWN" if not valid else "PASS" if matching else "BLOCK",
                "context":matching[0] if matching else None}
        row["Z_latest"]={"time":stamp,"symbol":symbol,"zone_count":len(zones or []),
                         "history_ready":bool(valid),"zones":zones or []}
        for mode in Z_MODES:
            if not valid:
                record(mode,"HISTORY_OR_GAP")
                continue
            options=[c for c in candidates if c["mode"]==mode]
            if not options:
                record(mode,"NO_ZONE_REACTION")
                continue
            c=options[0]
            direction=c["direction"]
            sign=_sign(direction)
            if m1.get("confirmed") is not True or str(m1.get("direction") or "").upper()!=direction:
                record(mode,"M1_NOT_CONFIRMED")
                continue
            if self._anti_chase(history,direction)["status"]!="PASS":
                record(mode,"ANTI_CHASE_OR_UNKNOWN")
                continue
            _,highs,lows=series
            z=c["zone"]
            sl=round(min(z["low"],min(lows[-4:]))-.5 if sign==1 else
                     max(z["high"],max(highs[-4:]))+.5,3)
            risk=round(sign*(close-sl),3)
            if not 2<=risk<=8:
                record(mode,"RISK_OUTSIDE_2_TO_8")
                continue
            existing=[t for t in self.state["trades"].values() if t.get("day")==day
                      and t.get("symbol")==symbol and t.get("mode")==mode]
            if len(existing)>=6 or sum(t.get("research_z",{}).get("session")==session for t in existing)>=2:
                record(mode,"RESEARCH_CAP")
                continue
            if any(t["tracks"]["TP3"]["status"]=="OPEN" for t in existing):
                record(mode,"VIRTUAL_POSITION_OPEN")
                continue
            if existing and stamp-max(t["time"] for t in existing)<1200:
                record(mode,"COOLDOWN")
                continue
            setup={**c,"session":session,"version":Z_VERSION,
                   "frames":row.get("QRS_latest",{}).get("frames",{}),
                   "forecast_independent":True}
            sig={"day":day,"symbol":symbol,"mode":mode,"direction":direction,
                 "time":stamp,"entry":close,"sl":sl,"tp1":close+sign*3,
                 "score":_float(m1.get("score")),"execution":"SHADOW_ONLY","research_setup":setup}
            self._discover([sig],day,stamp,history,forecast)
            record(mode,"GENERATED" if self._source_key(sig) in self.state["trades"] else "NOT_IMPORTED")

        try:
            self._z1x_consider(day,stamp,session,symbol,close,m1,history,
                               valid,candidates,series,row.get("QRS_latest",{}))
        except Exception as exc:
            print("[Z1_VARIANTS] observe error: "+type(exc).__name__,flush=True)

    def _z1x_advance(self,data,day,stamp):
        close=_float(data.get("close"))
        if close is None or close<=0:
            return
        changed="z1_variants_v1" not in self.state
        root=self.state.setdefault("z1_variants_v1",{
            "started":stamp,"started_day":day,"books":{n:[] for n in
                ("ORIGINAL","SOFT","TREND","HYBRID")}, "days":{}})
        if stamp<root["started"]:
            return
        changed=changed or day not in root["days"]
        root["days"].setdefault(day,{})
        symbol=str(data.get("symbol") or "XAUUSD").upper()
        raw_hi,raw_lo=_float(data.get("high")),_float(data.get("low"))
        has_range=(raw_hi is not None and raw_lo is not None and
                   0<raw_lo<=close<=raw_hi)
        for book in root["books"].values():
            for t in book:
                if t["status"]!="OPEN" or t["symbol"]!=symbol or stamp<=t["last_seen"]:
                    continue
                changed=True
                t["last_seen"]=stamp
                t["observations"]+=1
                # A forming entry candle contains pre-entry extremes.
                use_range=has_range and int(stamp//60)>int(t["time"]//60)
                hi,lo=(raw_hi,raw_lo) if use_range else (close,close)
                sign=_sign(t["direction"])
                stop=lo<=t["sl"] if sign==1 else hi>=t["sl"]
                target=hi>=t["tp"] if sign==1 else lo<=t["tp"]
                status=("EXPIRED" if t["observations"]>180 else
                        "AMBIGUOUS" if stop and target else "SL" if stop else
                        "TP" if target else "OPEN")
                if status!="OPEN":
                    t.update(status=status,closed_at=stamp,exit_source=
                             "BAR_HIGH_LOW_UNORDERED" if use_range else "CLOSE_ONLY",
                             exit_points=3.0 if status=="TP" else
                             -t["risk"] if status=="SL" else None)
        if changed:
            self._mark()

    def _z1x_consider(self,day,stamp,session,symbol,close,m1,history,valid,candidates,series,qrs):
        root=self.state.get("z1_variants_v1")
        if not root or stamp<=root["started"] or session not in ("EUROPE","NEWYORK"):
            return
        rows=root["days"].setdefault(day,{})
        names=("ORIGINAL","SOFT","TREND","HYBRID")
        def record(name,reason):
            d=rows.setdefault(name,{})
            d[reason]=d.get(reason,0)+1
        def common(reason):
            for name in names:
                record(name,reason)
        if not valid or close is None:
            common("HISTORY_OR_GAP")
            return
        options=[c for c in candidates if c["mode"]==Z1_MODE]
        if not options:
            common("NO_ZONE_REACTION")
            return
        c=options[0]
        direction=c["direction"]
        sign=_sign(direction)
        if self._anti_chase(history,direction)["status"]!="PASS":
            common("ANTI_CHASE_OR_UNKNOWN")
            return
        _,highs,lows=series
        z=c["zone"]
        sl=round(min(z["low"],min(lows[-4:]))-.5 if sign==1 else
                 max(z["high"],max(highs[-4:]))+.5,3)
        risk=round(sign*(close-sl),3)
        if not 2<=risk<=8:
            common("RISK_OUTSIDE_2_TO_8")
            return
        matching=str(m1.get("direction") or "").upper()==direction
        strict=matching and m1.get("confirmed") is True
        score=_float(m1.get("score"))
        soft=strict or (matching and score is not None and score>=4)
        frames=qrs.get("frames",{}) if qrs.get("time")==stamp else {}
        trend=all(frames.get(f,{}).get("direction")==direction for f in ("M5","M15"))
        for name,allowed in zip(names,(strict,soft,trend,strict or trend)):
            if not allowed:
                record(name,"CONFIRMATION_BLOCKED")
                continue
            book=root["books"][name]
            existing=[t for t in book if t["day"]==day and t["symbol"]==symbol]
            if any(t["status"]=="OPEN" for t in book):
                record(name,"VIRTUAL_POSITION_OPEN")
                continue
            if len(existing)>=6 or sum(t["session"]==session for t in existing)>=2:
                record(name,"RESEARCH_CAP")
                continue
            if existing and stamp-max(t["time"] for t in existing)<1200:
                record(name,"COOLDOWN")
                continue
            if book and (book[-1].get("closed_at",0)>=stamp or
                         int(book[-1]["time"]//60)==int(stamp//60)):
                record(name,"SAME_OBSERVATION")
                continue
            book.append({"day":day,"symbol":symbol,"session":session,"time":stamp,
                         "last_seen":stamp,"direction":direction,"entry":close,"sl":sl,
                         "tp":round(close+sign*3,3),"risk":risk,"status":"OPEN",
                         "observations":0,"exit_points":None,"m1_score":score,
                         "strict":strict,"soft":soft,"trend":trend,
                         "execution":"SHADOW_ONLY_NO_BROKER_ORDERS"})
            record(name,"GENERATED")

    def _z1x_report(self,day,include_trades):
        root=self.state.get("z1_variants_v1") or {}
        result={"version":"Z1_VARIANTS_1","execution":"SHADOW_ONLY_NO_BROKER_ORDERS",
                "forward_only":True,"started":root.get("started"),
                "started_day":root.get("started_day"),"observed_days":len(root.get("days",{})),
                "sessions":["EUROPE","NEWYORK"],"target_points":3,
                "cost_scenarios_points":[.4,.8],"soft_min_score":4,
                "note":"Separate forward books; ORIGINAL is a matched control, not historical Z1. Trend uses completed M5/M15 close-proxy structures. Hybrid is strict OR trend. Same entry candle uses close only; later high/low unordered. Costs illustrative, unresolved outcomes excluded.",
                "reasons":root.get("days",{}).get(day,{})}
        def stats(items):
            counts=Counter(t["status"] for t in items)
            pts=[t["exit_points"] for t in sorted(items,key=lambda t:t.get("closed_at",0))
                 if t["status"] in ("TP","SL")]
            out={"signals":len(items),"outcomes":dict(counts),"resolved":len(pts),
                 "gross_points":round(sum(pts),3)}
            for cost,label in ((.4,"cost_0_4"),(.8,"cost_0_8")):
                eq=peak=dd=profit=loss=0
                for p in pts:
                    net=p-cost
                    eq+=net
                    peak=max(peak,eq)
                    dd=max(dd,peak-eq)
                    profit+=max(0,net)
                    loss+=max(0,-net)
                out[label]={"net_points":round(eq,3),"drawdown_points":round(dd,3),
                            "profit_factor":round(profit/loss,3) if loss else None}
            return out
        for name in ("ORIGINAL","SOFT","TREND","HYBRID"):
            book=root.get("books",{}).get(name,[])
            today=[t for t in book if t["day"]==day]
            result[name]={"day":stats(today),"cumulative":stats(book)}
            if include_trades:
                result[name]["trades"]=today
        return result

    def _z_report(self,day,all_trades,include_trades):
        def stats(rows):
            return {k:self._experiment_stats(rows,k) for k in SCENARIOS}
        out={"version":Z_VERSION,"execution":"SHADOW_ONLY",
             "note":"Forward prototypes. Zones from receipt close proxies; 6h lookback, 30min exclusion, 2 separated pivots. Z3 is a slice of T1, not a new order. No historical profitability validation or costs."}
        for mode,label in ((Z1_MODE,"Z1_REJECTION"),(Z2_MODE,"Z2_BREAK_RETEST")):
            trades=[t for t in all_trades if t["mode"]==mode]
            out[label]={"scenarios":stats(trades),"J_BAR":self._jbar_stats(trades),
                        "reasons":self._day(day).get("Z_reasons",{}).get(mode,{})}
            if include_trades:
                out[label]["trades"]=sorted(trades,key=lambda t:t["time"])[-100:]
        base=[t for t in all_trades if t["mode"]==T1_MODE]
        def status(t):
            return t.get("research_z3",{}).get("status","UNKNOWN")
        selected=[t for t in base if status(t)=="PASS"]
        out["Z3_ZONE_T1"]={"baseline":stats(base),
            "groups":{k:stats([t for t in base if status(t)==k]) for k in ("PASS","BLOCK","UNKNOWN")},
            "selected":stats(selected),"J_BAR":self._jbar_stats(selected),"forward_only":True}
        if include_trades:
            out["Z3_ZONE_T1"]["decisions"]=[{"key":t["key"],**t.get("research_z3",{"status":"UNKNOWN"})} for t in base]
        return out

    @staticmethod
    def _aa_init(trade,history,stamp):
        # Only new, timely entries with verified entry context, never backfill.
        series=ShadowLabV487._nop_history(history,stamp,trade["entry"])
        if not 0<=stamp-trade["time"]<=5 or series is None:
            return {"version":AA_VERSION,"status":"UNKNOWN_ENTRY_CONTEXT"}
        _,highs,lows=series
        trigger=round(max(3,min(6,max(h-l for h,l in zip(highs,lows)))),3)
        return {"version":AA_VERSION,"status":"TRACKING","entry_be_trigger":trigger,
                "tracks":{mode:{"status":"OPEN","exit_points":None,"observations":0,
                    "last_minute":int(stamp//60),"stop_points":-trade["risk_points"],
                    "stage":0,"realized_points":0.0,"recent_closes":[],"be_trigger":trigger}
                    for mode in AA_MODES}}

    @staticmethod
    def _advance_aa(trade,hi,lo,close,has_range,stamp):
        """Independent forward exit hypotheses. Ratchets become active next minute.
        Missing observations and ambiguous stop/target order are not wins or losses."""
        aa=trade.get("research_aa",{})
        if aa.get("version") not in (AA_VERSION,AA_LEGACY_VERSION):
            return False
        minute=int(stamp//60)
        sign=_sign(trade["direction"])
        entry=trade["entry"]
        fav=round(hi-entry if sign==1 else entry-lo,6)
        worst=round(lo-entry if sign==1 else entry-hi,6)
        c=round(sign*(close-entry),6)
        changed=False
        for mode,track in aa.get("tracks",{}).items():
            # Preserve the old AA3 audit record; never resume a broken track.
            if mode==AA_MODES[2] and aa.get("version")!=AA_VERSION:
                continue
            if track["status"]!="OPEN" or minute<=track["last_minute"]:
                continue
            changed=True
            if minute!=track["last_minute"]+1 or not has_range:
                track["status"]="UNKNOWN_DATA_GAP"
                continue
            track["last_minute"]=minute
            track["observations"]+=1
            if track["observations"]>180:
                track["status"]="EXPIRED"
                continue
            stop=track["stop_points"]
            stage=track["stage"]
            targets=(3,9,21) if mode==AA_MODES[1] else (9,) if mode==AA_MODES[2] else ()
            weights=(.5,.25,.25)
            # AA3 stage is the BE flag, NOT a target index. TP9 remains live.
            hit=(fav>=9 if mode==AA_MODES[2] else stage<len(targets) and fav>=targets[stage])
            if worst<=stop and hit:
                track["status"]="AMBIGUOUS"
                continue
            if worst<=stop:
                remaining=1-sum(weights[:stage]) if mode==AA_MODES[1] else 1
                net=round(track["realized_points"]+remaining*stop,3)
                track["exit_points"]=net
                track["status"]="PROFIT_STOP" if net>0 else "BE" if net==0 else "SL"
                continue
            if mode==AA_MODES[0]:
                closes=(track["recent_closes"]+[c])[-3:]
                track["recent_closes"]=closes
                if c>=3:
                    track["stage"]=1
                    track["stop_points"]=max(stop,0)
                if track["stage"] and len(closes)==3 and closes[1]<min(closes[0],closes[2]):
                    candidate=round(closes[1]-.5,3)
                    if candidate<c:
                        track["stop_points"]=max(track["stop_points"],candidate)
            elif mode==AA_MODES[1]:
                while track["stage"]<3 and fav>=targets[track["stage"]]:
                    i=track["stage"]
                    track["realized_points"]=round(track["realized_points"]+targets[i]*weights[i],3)
                    track["stage"]+=1
                if track["stage"]==3:
                    track["exit_points"]=track["realized_points"]
                    track["status"]="TP_ALL"
                elif track["stage"]>stage:
                    # At close below new stop, no invented stop-price execution:
                    # mark unknown rather than assign a favorable fill.
                    new_stop=0 if track["stage"]==1 else 3
                    if c<=new_stop:
                        track["status"]="AMBIGUOUS"
                    else:
                        track["stop_points"]=max(stop,new_stop)
            elif mode==AA_MODES[2]:
                if hit:
                    track["exit_points"]=9.0
                    track["status"]="TP"
                elif c>=track["be_trigger"]:
                    track["stop_points"]=max(stop,0)
                    track["stage"]=1
        return changed

    def _aa_report(self,day,all_trades,include_trades):
        priority={m:i for i,m in enumerate(("TREND_CONTINUATION","RANGE_M1_SCOUT",
                    "B_FORECAST_M1","D_EARLY_REVERSAL","A_FORECAST_ANTICIPATORY"))}
        unique={}
        for t in sorted(all_trades,key=lambda x:(priority.get(x["mode"],99),x["time"],x["key"])):
            unique.setdefault((t["symbol"],round(t["time"]),t["direction"],round(t["entry"],3)),t)
        cohort=list(unique.values())
        def track(t,mode):
            aa=t.get("research_aa",{})
            if mode==AA_MODES[2] and aa.get("version")==AA_LEGACY_VERSION:
                return {"status":"INVALID_LEGACY_AA3","exit_points":None}
            return aa.get("tracks",{}).get(mode,{"status":"UNKNOWN_ENTRY_CONTEXT","exit_points":None})
        def stats(rows,mode):
            tracks=[track(t,mode) for t in rows]
            known=[x["exit_points"] for x in tracks if x["exit_points"] is not None]
            return {"count":len(rows),"outcomes":dict(Counter(x["status"] for x in tracks)),
                    "resolved_count":len(known),"nominal_net_points_ex_costs":round(sum(known),3)}
        out={"version":AA_VERSION,"execution":"SHADOW_ONLY","raw_count":len(all_trades),
             "dedup_count":len(cohort),"forward_only":True,
             "note":"No new entries. Same rounded second/symbol/direction/entry; fixed priority before outcomes. Next-minute stop activation; valid contiguous high/low required, no gap interpolation. 180 observations then unresolved expiry. Nominal levels before costs; no broker fills.",
             "rules":{"AA1_STRUCTURAL_TRAIL":"Close +3 activates BE; confirmed three-close swing ratchets stop with 0.5 buffer.",
                      "AA2_PROGRESSIVE_PARTIAL":"50% at 3, 25% at 9, 25% at 21; remaining stop BE then +3, effective next minute.",
                      "AA3_VOLATILITY_BE":"TP9; BE only after close reaches entry-time max bar range clipped to 3..6."}}
        for mode in AA_MODES:
            matched=[t for t in cohort if track(t,mode)["exit_points"] is not None and
                     t["tracks"]["TP3"]["exit_points"] is not None]
            out[mode]={"all":stats(cohort,mode),"matched":stats(matched,mode),
                       "matched_TP3":self._experiment_stats(matched),
                       "by_origin":{name:stats([t for t in cohort if t["mode"]==name],mode)
                                    for name in sorted({t["mode"] for t in cohort})}}
        common=[t for t in cohort if all(track(t,m)["exit_points"] is not None for m in AA_MODES)
                and all(t["tracks"][m]["exit_points"] is not None for m in SCENARIOS)
                and t.get("J_BAR",{}).get("exit_points") is not None]
        out["common_matched"]={"count":len(common),
                               **{m:stats(common,m) for m in AA_MODES},
                               **{m:self._experiment_stats(common,m) for m in SCENARIOS},
                               "J_BAR":self._jbar_stats(common)}
        # Reproduce each generator/filter's own dedup rule, independently of
        # the global cohort; do not promote a duplicate based on its exits.
        o=[t for t in all_trades if t["mode"]==O_MODE
           and t.get("research_nop",{}).get("setup",{}).get("session")=="PRE_NY"]
        q=[t for t in all_trades if t["mode"]==Q_MODE
           and t.get("research_q",{}).get("session")=="PRE_NY"]
        w=[g[0] for g in self._wx_unique(o+q,{O_MODE:0,Q_MODE:1}).values()]
        base={}
        for t in sorted(all_trades,key=lambda x:(priority.get(x["mode"],99),x["time"],x["key"])):
            if t["mode"] not in (G_MODE,*EXTRA_MODES):
                base.setdefault((t["symbol"],round(t["time"]),t["direction"],round(t["entry"],3)),t)
        u=[t for t in base.values() if t.get("research_uv",{}).get("U")=="PASS"]
        t1=[t for t in all_trades if t["mode"]==T1_MODE]
        def compare(rows):
            result={"count":len(rows),"TP3":self._experiment_stats(rows),
                    "TP6_BE3":self._experiment_stats(rows,"TP6_BE3"),
                    "TP9_BE3":self._experiment_stats(rows,"TP9_BE3"),
                    "J_BAR":self._jbar_stats(rows)}
            for mode in AA_MODES:
                matched=[t for t in rows if track(t,mode)["exit_points"] is not None
                         and t["tracks"]["TP3"]["exit_points"] is not None]
                result[mode]={"all":stats(rows,mode),"matched":stats(matched,mode),
                              "matched_TP3":self._experiment_stats(matched)}
            common=[t for t in rows if all(track(t,m)["exit_points"] is not None for m in AA_MODES[:2])
                    and all(t["tracks"][m]["exit_points"] is not None for m in SCENARIOS)
                    and t.get("J_BAR",{}).get("exit_points") is not None]
            result["common_without_AA3"]={"count":len(common),
                **{m:stats(common,m) for m in AA_MODES[:2]},
                **{m:self._experiment_stats(common,m) for m in SCENARIOS},
                "J_BAR":self._jbar_stats(common)}
            if include_trades:
                result["keys"]=[t["key"] for t in rows]
            return result
        # O is the original generator cohort, not an additional strategy.
        out["cohorts"]={"W_PRE_NY":compare(w),"O_PRE_NY":compare(o),
                        "T1":compare(t1),"U":compare(u)}
        out["cohort_overlap_note"]="O and W overlap; never add their net results. O uses original PRE_NY generator entries; W retains minute dedup with O priority."
        out["common_without_AA3"]=compare(cohort)["common_without_AA3"]
        # Existing entry-time P context only. Missing/stale contexts are not aligned.
        def thesis_group(t):
            p=t.get("discipline_p",{})
            context=p.get("context",{})
            thesis=context.get("thesis")
            if p.get("status")=="UNKNOWN" or thesis not in ("BUY","SELL"):
                return "UNKNOWN"
            return "ALIGNED" if thesis==t["direction"] else "OPPOSITE"
        out["thesis_diagnostic"]={"note":"Baseline only; existing entry-time P context; no new entry filter.",
            "groups":{k:compare([t for t in base.values() if thesis_group(t)==k])
                      for k in ("ALIGNED","OPPOSITE","UNKNOWN")}}
        out["legacy_AA3_policy"]="AA_1 records preserved for audit, excluded from all AA3 PnL and matched cohorts; AA_2 forward only."
        if include_trades:
            out["representative_keys"]=[t["key"] for t in cohort]
        return out

    @staticmethod
    def _advance_j_bar(trade,hi,lo,has_range,source):
        j=trade.get("J_BAR")
        if not j or j["status"]!="OPEN":
            return False
        j["observations"]+=1
        j["source"]=source
        if j["observations"]>180:
            j["status"]="EXPIRED"
            return True
        sign=_sign(trade["direction"])
        entry=trade["entry"]
        fav=hi-entry if sign==1 else entry-lo
        adv=entry-lo if sign==1 else hi-entry
        stage=j["stage"]
        targets=(3,9,21)
        weights=(.5,.25,.25)
        risk=trade["risk_points"] if stage==0 else 0
        stop=adv>=risk
        hit=fav>=targets[stage]
        # Same policy as existing BE tracks: unknown first-touch ordering is explicit.
        if has_range and ((stop and hit) or (stage==0 and hit and adv>=0)):
            j["status"]="AMBIGUOUS"
            return True
        if stop:
            j["status"]="SL" if stage==0 else "PARTIAL_BE"
            j["exit_points"]=-risk if stage==0 else j["realized_points"]
            return True
        while j["stage"]<3 and fav>=targets[j["stage"]]:
            i=j["stage"]
            j["realized_points"]=round(j["realized_points"]+targets[i]*weights[i],3)
            j["stage"]+=1
        if j["stage"]==3:
            j["status"]="TP_ALL"
            j["exit_points"]=j["realized_points"]
        return True

    @staticmethod
    def _jbar_stats(rows):
        tracks=[t["J_BAR"] for t in rows if "J_BAR" in t]
        known=[j["exit_points"] for j in tracks if j["exit_points"] is not None]
        return {"count":len(tracks),"outcomes":dict(Counter(j["status"] for j in tracks)),
                "resolved_count":len(known),"nominal_net_points_ex_costs":round(sum(known),3)}

    def _qrs_report(self,day,all_trades,include_trades):
        q=[t for t in all_trades if t["mode"]==Q_MODE]
        fresh=[t for t in all_trades if "research_rs" in t]
        s=[t for t in fresh if "S" in t["research_rs"]]
        j=[t for t in all_trades if "J_BAR" in t and t["mode"] not in EXTRA_MODES]
        matched=[t for t in j if t["J_BAR"]["exit_points"] is not None
                 and t["tracks"]["TP3"]["exit_points"] is not None]
        selected=[t for t in s if t["research_rs"]["S"]["status"]=="PASS"]
        report={"version":QRS_VERSION,"execution":"SHADOW_ONLY",
                "data_source":"RECEIPT_MINUTE_CLOSE_PROXY_NOT_NATIVE_OHLC",
                "warning":"Complete buckets only; H1 gaps never form pivots. No future pivots. R/S are selections, not new orders.",
                "latest":self._day(day).get("QRS_latest",{}),
                "Q_MARKET_STRUCTURE":{"scenarios":{k:self._experiment_stats(q,k) for k in SCENARIOS},
                                      "reasons":self._day(day).get("Q_reasons",{}),
                                      "session_cap_current":Q_SESSION_CAP,
                                      "by_session":{k:self._experiment_stats([t for t in q if t.get("research_q",{}).get("session")==k])
                                                    for k in ("EUROPE","PRE_NY","NEWYORK")}},
                "R_MULTI_TIMEFRAME":{k:self._experiment_stats([t for t in fresh if t["research_rs"]["R"]==k])
                                    for k in ("ALIGNED","LOCAL_COUNTERTREND","MIXED","UNKNOWN")},
                "R_LOCAL_M1_M5_M15":{k:self._experiment_stats([t for t in fresh if t["research_rs"].get("R_LOCAL")==k])
                                    for k in ("ALIGNED","LOCAL_COUNTERTREND","MIXED","UNKNOWN")},
                "S_LOCAL_VARIANT":{"baseline":self._experiment_stats([t for t in s if "S_LOCAL" in t["research_rs"]]),
                                    "groups":{k:self._experiment_stats([t for t in s if t["research_rs"].get("S_LOCAL",{}).get("status")==k])
                                              for k in ("PASS","BLOCK","UNKNOWN")},
                                    "selected_J_BAR":self._jbar_stats([t for t in s if t["research_rs"].get("S_LOCAL",{}).get("status")=="PASS"]),
                                    "note":"Prospective only; >=2 aligned M1/M5/M15, RANGE neutral, no opposite, P/M1/anti-chase retained. H1 not required."},
                "S_ACADEMY_FUSION":{"baseline":self._experiment_stats(s),
                                    "groups":{k:self._experiment_stats([t for t in s if t["research_rs"]["S"]["status"]==k])
                                              for k in ("PASS","BLOCK","UNKNOWN")},
                                    "selected_J_BAR":self._jbar_stats(selected)},
                "J_BAR_COMPARISON":{"baseline_TP3":self._experiment_stats(j),
                                    "partial_BE":self._jbar_stats(j),
                                    "matched_TP3":self._experiment_stats(matched),
                                    "matched_J_BAR":self._jbar_stats(matched),
                                    "note":"New entries only; legacy J CLOSE_ONLY unchanged. Ambiguous or expired excluded from known net."}}
        if include_trades:
            report["Q_MARKET_STRUCTURE"]["trades"]=sorted(q,key=lambda t:t["time"])[-100:]
            report["S_ACADEMY_FUSION"]["decisions"]=[{"key":t["key"],**t["research_rs"]["S"]} for t in s]
            report["S_LOCAL_VARIANT"]["decisions"]=[{"key":t["key"],**t["research_rs"]["S_LOCAL"]} for t in s if "S_LOCAL" in t["research_rs"]]
            report["R_decisions"]=[{"key":t["key"],"R":t["research_rs"]["R"],"R_LOCAL":t["research_rs"].get("R_LOCAL"),"frames":t["research_rs"]["frames"]} for t in fresh][-100:]
        return report

    @staticmethod
    def _advance_j(trade, close):
        # Fixed total exposure: 50% TP3, 25% TP9, 25% TP21.
        # CLOSE_ONLY sensitivity experiment, not intrabar/broker ordering.
        j = trade.get("research_ghij", {}).get("J")
        if not j or j["status"] != "OPEN":
            return False
        j["observations"] += 1
        if j["observations"] > 180:
            j["status"] = "EXPIRED"
            return True
        sign = _sign(trade["direction"])
        move = sign*(close-trade["entry"])
        stage = j["stage"]
        if stage == 0 and move <= -trade["risk_points"]:
            j["status"] = "SL"
            j["exit_points"] = -trade["risk_points"]
            return True
        if stage > 0 and move <= 0:
            j["status"] = "PARTIAL_BE"
            j["exit_points"] = j["realized_points"]
            return True
        for i, (target, weight) in enumerate(((3, .5), (9, .25), (21, .25))):
            if j["stage"] == i and move >= target:
                j["realized_points"] = round(j["realized_points"] + target*weight, 3)
                j["stage"] += 1
        if j["stage"] == 3:
            j["status"] = "TP_ALL"
            j["exit_points"] = j["realized_points"]
        return True

    @staticmethod
    def _experiment_stats(rows, track="TP3"):
        tracks = [r["tracks"][track] for r in rows]
        known = [t["exit_points"] for t in tracks if t["exit_points"] is not None]
        return {"count": len(rows), "outcomes": dict(Counter(t["status"] for t in tracks)),
                "resolved_count": len(known),
                "nominal_net_points_ex_costs": round(sum(known), 3)}

    def _experiment_report(self, day, all_trades, include_trades):
        g = [r for r in all_trades if r.get("mode") == G_MODE]
        base = [r for r in all_trades if r.get("mode") not in (G_MODE, *EXTRA_MODES)]
        fresh = [r for r in base if "research_ghij" in r]
        j_rows = [r["research_ghij"]["J"] for r in all_trades if "research_ghij" in r]
        known = [r["exit_points"] for r in j_rows if r["exit_points"] is not None]
        answer = {
            "version": EXPERIMENT_VERSION, "execution": "SHADOW_ONLY",
            "G_PULLBACK": {"stats": self._experiment_stats(g),
                           "reasons": self._day(day).get("G_reasons", {})},
            "H_RISK_FILTER": {k: self._experiment_stats(
                [r for r in base if r.get("risk_band") == k])
                for k in ("LE_3_5", "LE_6", "GT_6")},
            "I_ANTI_CHASE": {k: self._experiment_stats(
                [r for r in fresh if r["research_ghij"]["anti_chase"]["status"] == k])
                for k in ("PASS", "BLOCK", "UNKNOWN")},
            "J_PARTIAL_BE": {"source": "CLOSE_ONLY", "weights": [0.5, 0.25, 0.25],
                "targets": [3, 9, 21], "count": len(j_rows),
                "outcomes": dict(Counter(r["status"] for r in j_rows)),
                "resolved_count": len(known),
                "nominal_net_points_ex_costs": round(sum(known), 3)},
            "warning": "H and I are slices, J is an alternative exit simulation, not extra trades. "
                       "J uses observed closes only; nominal level fills, no costs. "
                       "G is separate from existing v48.18 G. No broker orders."
        }
        if include_trades:
            answer["G_PULLBACK"]["trades"] = sorted(g, key=lambda r:r["time"])[-100:]
        return answer

    @staticmethod
    def _finish(track, status, points=None, source=None, level=None):
        track["status"] = status
        track["exit_points"] = round(points, 3) if points is not None else None
        track["source"] = source
        track["level"] = round(level, 3) if level is not None else None

    def _advance(self, data, stamp):
        symbol = str(data.get("symbol") or "XAUUSD").upper()
        close = _float(data.get("close"))
        if close is None or close <= 0:
            return
        raw_hi, raw_lo = _float(data.get("high")), _float(data.get("low"))
        has_range = (raw_hi is not None and raw_lo is not None and
                     raw_lo > 0 and raw_hi >= raw_lo and raw_lo <= close <= raw_hi)
        hi, lo = (raw_hi, raw_lo) if has_range else (close, close)
        source = "BAR_HIGH_LOW_UNORDERED" if has_range else "CLOSE_ONLY"
        changed = False
        for trade in self.state["trades"].values():
            if trade.get("symbol") != symbol or stamp <= (
                    _float(trade.get("time"), 0) or 0):
                continue
            if self._advance_aa(trade,hi,lo,close,has_range,stamp):
                changed = True
            if self._advance_j(trade, close):
                changed = True
            if self._advance_j_bar(trade,hi,lo,has_range,source):
                changed = True
            sign = _sign(trade["direction"])
            entry, original_sl = trade["entry"], trade["sl"]
            favorable = (hi-entry) if sign == 1 else (entry-lo)
            adverse = (entry-lo) if sign == 1 else (hi-entry)
            for name, track in trade["tracks"].items():
                if track["status"] in FINAL:
                    continue
                track["observations"] += 1
                changed = True
                if track["observations"] > 180:
                    self._finish(track, "EXPIRED", source=source)
                    continue
                take = 3.0 if name == "TP3" else (
                    6.0 if name == "TP6_BE3" else 9.0)
                tp = entry + sign*take
                risk_level = entry if track["be_active"] else original_sl
                risk_dist = abs(risk_level-entry)
                risk_hit = (adverse >= risk_dist if risk_dist > 0 else
                            (lo <= entry if sign == 1 else hi >= entry))
                target_hit = favorable >= take
                new_be = (name != "TP3" and not track["be_active"]
                          and favorable >= 3.0)
                be_crossed = lo <= entry if sign == 1 else hi >= entry
                ambiguous = has_range and (
                    (risk_hit and target_hit) or (new_be and be_crossed))
                if ambiguous:
                    self._finish(track, "AMBIGUOUS", source=source)
                elif risk_hit:
                    self._finish(track, "BE" if track["be_active"] else "SL",
                                 (risk_level-entry)*sign, source, risk_level)
                elif target_hit:
                    self._finish(track, "TP", take, source, tp)
                elif new_be:
                    track["be_active"] = True
        if changed:
            self._mark()

    def _zra_observe(self, signals, day, stamp, session):
        """Forward-only parallel portfolios; no broker calls or source mutations."""
        root = self.state.get("zra_v1")
        if root is None:
            self.state["zra_v1"] = {"started": stamp, "started_day": day,
                                    "days": {}, "ZR": {}, "ZRA": {}}
            self._mark()
            return
        trades = self.state["trades"]
        changed = False
        # Session is recorded at signal creation, never inferred from outcome.
        base = {self._source_key(s): s.get("session") for s in signals[-150:]
                if isinstance(s, dict) and s.get("mode") in
                ("A_FORECAST_ANTICIPATORY", "RANGE_M1_SCOUT")}
        candidates = []
        if session in ("EUROPE", "NEWYORK"):
            if day not in root["days"]:
                root["days"][day] = True
                changed = True
            for key, t in trades.items():
                mode = t.get("mode")
                if mode not in (Z1_MODE, "RANGE_M1_SCOUT", "A_FORECAST_ANTICIPATORY"):
                    continue
                ts = _float(t.get("time"))
                p, sl = _float(t.get("entry")), _float(t.get("sl"))
                side = t.get("direction")
                if (ts is None or ts <= root["started"] or ts > stamp
                        or stamp-ts > 75 or int(ts//60) != int(stamp//60)
                        or t.get("day") != day or t.get("symbol") != "XAUUSD"
                        or p is None or sl is None or min(p,sl) <= 0
                        or side not in ("BUY","SELL") or (sl-p)*_sign(side) >= 0
                        or t.get("tracks",{}).get("TP3",{}).get("status") != "OPEN"):
                    continue
                at_session = t.get("research_z",{}).get("session") if mode == Z1_MODE else base.get(key)
                if at_session != session or (mode == "A_FORECAST_ANTICIPATORY" and session != "EUROPE"):
                    continue
                risk = round(abs(p-sl),3)
                if (mode == Z1_MODE and not 2 <= risk <= 8) or (mode == "RANGE_M1_SCOUT" and risk != 6):
                    continue
                candidates.append((risk,ts,key,t,at_session))
        candidates.sort(key=lambda c:(c[0],c[1],c[2]))
        for name in ("ZR","ZRA"):
            book = root[name]
            active = next((r for r in book.values() if r["status"]=="OPEN"),None)
            if active:
                source = trades.get(active["key"])
                if source is None:
                    # Missing evidence is not a win/loss or permission to re-enter.
                    continue
                track = source.get("tracks",{}).get("TP3",{})
                if track.get("status") in FINAL:
                    active.update(status=track["status"],exit_points=track.get("exit_points"),
                                  exit_observed=stamp,source=track.get("source"))
                    changed = True
                    active = None
            if active:
                continue
            minute = int(stamp//60)
            if any(r["minute"]==minute for r in book.values()):
                continue
            for risk,ts,key,t,at_session in candidates:
                if key in book or (name=="ZR" and t["mode"]=="A_FORECAST_ANTICIPATORY"):
                    continue
                book[key] = {"key":key,"day":day,"minute":minute,"time":ts,
                             "selected_at":stamp,"mode":t["mode"],"session":at_session,
                             "direction":t["direction"],"entry":t["entry"],"sl":t["sl"],
                             "risk_points":risk,"status":"OPEN","exit_points":None}
                changed = True
                break
        if changed:
            self._mark()

    def _zra_report(self, day, include_trades):
        root = self.state.get("zra_v1")
        result = {"version":"ZRA_1","execution":"SHADOW_ONLY_NO_BROKER_ORDERS",
                  "forward_only":True,"target_points":3,"max_open_per_portfolio":1,
                  "cost_scenarios_points":[0.4,0.8],"started":root.get("started") if root else None,
                  "started_day":root.get("started_day") if root else None,
                  "observed_days":len(root.get("days",{})) if root else 0,
                  "note":"One entry per receipt minute, lowest risk among available candidates at observation; existing TP3 nominal outcomes, no actual broker costs. Ambiguous and expired excluded from nominal PnL and disclosed."}
        for name in ("ZR","ZRA"):
            rows = sorted((root or {}).get(name,{}).values(),key=lambda t:t["selected_at"])
            def summarize(items):
                counts = Counter(t["status"] for t in items)
                closed = [t for t in items if t["status"] in ("TP","SL") and t["exit_points"] is not None]
                pts = [t["exit_points"] for t in closed]
                out = {"signals":len(items),"outcomes":dict(counts),"resolved":len(pts),
                       "gross_points":round(sum(pts),3)}
                for cost,label in ((.4,"cost_0_4"),(.8,"cost_0_8")):
                    eq=peak=dd=profit=loss=0
                    for p in pts:
                        net=p-cost
                        eq+=net
                        peak=max(peak,eq)
                        dd=max(dd,peak-eq)
                        profit+=max(0,net)
                        loss+=max(0,-net)
                    out[label]={"net_points":round(eq,3),"drawdown_points":round(dd,3),
                                "profit_factor":round(profit/loss,3) if loss else None}
                return out
            result[name]={"cumulative":summarize(rows),"day":summarize([t for t in rows if t["day"]==day])}
            if include_trades:
                result[name]["trades"]=[dict(t) for t in rows if t["day"]==day]
        return result

    def observe(self, *, data, signals, day, stamp=None, session="",
                forecast=None, bias="", m1=None, history=None,
                diagnostics=True):
        """Call after existing SHADOW observers; no broker methods are referenced."""
        if not isinstance(data, dict) or not isinstance(signals, list):
            return
        stamp = _float(stamp, time.time())
        m1 = m1 if isinstance(m1, dict) else {}
        history = history if isinstance(history, list) else []
        session, bias = str(session or "").upper(), str(bias or "").upper()
        # Process existing virtual entries BEFORE discovering new ones on this bar.
        try:
            self._z1x_advance(data,day,stamp)
        except Exception as exc:
            print("[Z1_VARIANTS] advance error: "+type(exc).__name__,flush=True)
        self._advance(data, stamp)
        discipline = self._p_context(day,data,stamp,session,forecast,bias,m1) if diagnostics else None
        self._discover(signals, day, stamp, history, forecast, discipline=discipline)
        if diagnostics:
            self._pullback(data=data, day=day, stamp=stamp, session=session,
                           forecast=forecast, bias=bias, m1=m1, history=history)
            self._kl_observe(data=data, day=day, stamp=stamp, session=session,
                             forecast=forecast, bias=bias, m1=m1, history=history)
            self._nop_observe(data=data,day=day,stamp=stamp,session=session,
                              forecast=forecast,bias=bias,m1=m1,history=history)
            self._qrs_observe(data=data,day=day,stamp=stamp,session=session,
                              forecast=forecast,bias=bias,m1=m1,history=history,discipline=discipline)
            self._w_filtered_observe(day=day, stamp=stamp, session=session,
                                     forecast=forecast, bias=bias)
            self._t_observe(data=data,day=day,stamp=stamp,session=session,
                            forecast=forecast,m1=m1,history=history)
            self._z_observe(data=data,day=day,stamp=stamp,session=session,
                            forecast=forecast,m1=m1,history=history)
            self._diagnose(day=day, session=session, forecast=forecast,
                           bias=bias, m1=m1, history=history,
                           close=_float(data.get("close")), stamp=stamp)

        try:
            self._zra_observe(signals, day, stamp, session)
        except Exception as exc:
            print("[ZRA_1] shadow observe skipped: " + type(exc).__name__, flush=True)

    def report(self, day, include_trades=True):
        all_trades = [r for r in self.state["trades"].values() if r.get("day") == day]
        trades = [r for r in all_trades if r.get("mode") not in (G_MODE, *EXTRA_MODES)]
        scenarios = {}
        for name in SCENARIOS:
            counts = Counter(r["tracks"][name]["status"] for r in trades)
            resolved = [
                r["tracks"][name]["exit_points"] for r in trades
                if r["tracks"][name]["exit_points"] is not None
            ]
            scenarios[name] = {
                "count": len(trades), "outcomes": dict(counts),
                "nominal_net_points_ex_costs": round(sum(resolved), 3),
                "resolved_count": len(resolved),
                "ambiguous_count": counts["AMBIGUOUS"]
            }
        slices = {}
        for field in ("risk_band", "forecast_status_at_observation"):
            slices[field] = {}
            for value in sorted(set(str(r.get(field) or "UNKNOWN") for r in trades)):
                subset = [
                    r["tracks"]["TP3"] for r in trades
                    if str(r.get(field) or "UNKNOWN") == value
                ]
                slices[field][value] = {
                    "count": len(subset),
                    "outcomes": dict(Counter(x["status"] for x in subset))
                }
        slices["spike_flag"] = {}
        for flag in ("YES", "NO"):
            subset = [
                r["tracks"]["TP3"] for r in trades
                if bool(r.get("volatility_at_observation", {}).get("spike_flag")) == (
                    flag == "YES")
            ]
            slices["spike_flag"][flag] = {
                "count": len(subset),
                "outcomes": dict(Counter(x["status"] for x in subset))
            }
        answer = {
            "version": VERSION, "day": day,
            "execution": "SHADOW_ONLY_NO_BROKER_ORDERS",
            "data_persistence": "LOCAL_FILE_EPHEMERAL_UNLESS_PERSISTENT_DISK",
            "diagnostics": self._day(day), "scenarios": scenarios,
            "experiments_ghij": self._experiment_report(day, all_trades, include_trades),
            "experiments_klm": self._klm_report(day, all_trades, include_trades),
            "experiments_nop": self._nop_report(day, all_trades, include_trades),
            "experiments_qrs": self._qrs_report(day, all_trades, include_trades),
            "experiments_tuv": self._tuv_report(day, all_trades, include_trades),
            "experiments_wx": self._wx_report(day, all_trades, include_trades),
            "experiments_z": self._z_report(day, all_trades, include_trades),
            "experiments_aa": self._aa_report(day, all_trades, include_trades),
            "experiments_zra": self._zra_report(day, include_trades),
            "experiments_z1_variants": self._z1x_report(day, include_trades),
            "risk_slices": slices,
            "warning": (
                "High/low has no first-touch ordering; simultaneous stop/target "
                "or same-bar BE is AMBIGUOUS. CLOSE_ONLY uses closes. "
                "No broker fills, spread, slippage or commissions."
            )
        }
        if include_trades:
            answer["trades"] = sorted(
                trades, key=lambda x: x.get("time", 0))[-100:]
        return answer
