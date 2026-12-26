"""Dedicated Z1/Range TP30 demo bridge with legacy W state/audit support. No broker orders are queued by the server.
Uses the existing token, account gate and reconciled broker risk guard.
No changes to shadow research, Forecast or legacy order routes.
"""
import hashlib
import math
import time
import json
from flask import request, Response

ACCOUNT = "4273395"
O = "O_PRE_NY_HUNTER_LAB_ONLY"
Q = "Q_MARKET_STRUCTURE_LAB_ONLY"
TTL = 75

def wire(line, status=200):
    return Response(line, status=status, mimetype="text/plain")

def representatives(rows):
    """Same receipt-minute O-before-Q dedup policy as W research.
    Select only fresh, still-open TP9_BE3 candidates. No outcome-based selection.
    """
    eligible = []
    for t in rows:
        try:
            if t.get("symbol") != "XAUUSD":
                continue
            mode = t["mode"]
            session = (t.get("research_nop", {}).get("setup", {}).get("session")
                       if mode == O else t.get("research_q", {}).get("session") if mode == Q else None)
            if session != "PRE_NY":
                continue
            stamp = float(t["time"])
            entry = float(t["entry"])
            sl = float(t["sl"])
            side = t["direction"]
            if not all(map(math.isfinite, (stamp, entry, sl))) or entry <= 0 or sl <= 0:
                continue
            if (side == "BUY" and sl >= entry) or (side == "SELL" and sl <= entry) or side not in ("BUY", "SELL"):
                continue
            eligible.append((mode, stamp, entry, sl, side, str(t["key"]), t))
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    groups = {}
    for mode, stamp, entry, sl, side, key, t in sorted(eligible, key=lambda x: (0 if x[0]==O else 1, x[1], x[5])):
        group = (t["day"], t["symbol"], int(stamp//60), side, round(entry,3))
        groups.setdefault(group, (stamp, entry, sl, side, key, t))
    return groups

def candidates(rows, now):
    """Offer every fresh open W representative, in chronological order."""
    out = []
    for group, row in sorted(representatives(rows).items(), key=lambda x: x[1][0]):
        stamp, entry, sl, side, key, t = row
        if not 0 <= now-stamp <= TTL:
            continue
        track = t.get("tracks", {}).get("TP9_BE3", {})
        if track.get("status") != "OPEN":
            continue
        sid = hashlib.sha256(repr(group).encode()).hexdigest()[:20]
        out.append(dict(id=sid, entry=entry, sl=sl, side=side,
                        tp=entry+(9 if side=="BUY" else -9), be=int(bool(track.get("be_active")))))
    return out

def candidate(rows, now):
    rows = candidates(rows, now)
    return rows[-1] if rows else None


# ZR switch: existing W wire endpoints retained for the installed terminal.
ZR_VERSION = "ZR_DEMO_1_11"
Z1 = "Z1_ZONE_REJECTION_LAB_ONLY"
RANGE = "RANGE_M1_SCOUT"

def _zr_id(group):
    return hashlib.sha256(repr(("ZR_TP30_V1", *group)).encode()).hexdigest()[:20]

def zr_representatives(rows, base_rows):
    """One deterministic representative per receipt minute, before outcomes.
    Range session is taken from the original V48 record, never inferred later.
    """
    base_sessions = {}
    for t in base_rows:
        if t.get("mode") != RANGE:
            continue
        try:
            k = "%s|%s|%s|%s|%.3f|%.3f" % (
                t["day"], t["symbol"], t["mode"], t["direction"],
                float(t["time"]), float(t["entry"]))
            base_sessions[k] = t.get("session")
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    eligible = []
    for t in rows:
        try:
            mode = t["mode"]
            if t.get("symbol") != "XAUUSD" or mode not in (Z1, RANGE):
                continue
            session = (t.get("research_z", {}).get("session") if mode == Z1
                       else base_sessions.get(t["key"]))
            if session not in ("EUROPE", "NEWYORK"):
                continue
            stamp, entry, sl = map(float, (t["time"], t["entry"], t["sl"]))
            if not all(map(math.isfinite, (stamp, entry, sl))) or stamp <= 0 or entry <= 0 or sl <= 0:
                continue
            side = t["direction"]
            if side not in ("BUY", "SELL") or (sl-entry)*(1 if side=="BUY" else -1) >= 0:
                continue
            risk = round(abs(entry-sl), 3)
            if (mode == RANGE and risk != 6.0) or (mode == Z1 and not 2 <= risk <= 8):
                continue
            group = (t["day"], t["symbol"], int(stamp//60))
            eligible.append((group, risk, stamp, str(t["key"]), entry, sl, side, t))
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            continue
    groups = {}
    for group, risk, stamp, key, entry, sl, side, t in sorted(eligible, key=lambda x:(x[1],x[2],x[3])):
        groups.setdefault(group, (stamp, entry, sl, side, key, t))
    return groups

def zr_candidate(rows, base_rows, now, day):
    for group, row in sorted(zr_representatives(rows, base_rows).items(), key=lambda x:x[1][0]):
        stamp, entry, sl, side, key, t = row
        if group[0] != day or int(now//60) != group[2] or not 0 <= now-stamp <= TTL:
            continue
        if t.get("tracks", {}).get("TP3", {}).get("status") != "OPEN":
            continue
        return dict(id=_zr_id(group), entry=entry, sl=sl, side=side,
                    tp=entry+(3 if side=="BUY" else -3), be=0, mode=t["mode"])
    return None

def register(app, ns):
    def auth():
        ok, reason = ns["_mt4_authorized"](request)
        if not ok:
            return None, wire("DENY;reason="+reason, 403)
        p = request.form.to_dict()
        if (p.get("account") != ACCOUNT or p.get("demo") != "1" or p.get("currency") != "EUR"):
            return None, wire("DENY;reason=DEMO_ACCOUNT_REQUIRED", 403)
        ok, reason = ns["_mt4_account_gate"](p)
        if not ok:
            return None, wire("DENY;reason="+reason, 403)
        return p, None

    @app.route("/w-demo/poll", methods=["POST"])
    def w_demo_poll():
        p, deny = auth()
        if deny is not None:
            return deny
        day = ns["shadow_trading_day_key"]().replace("-", "")
        if p.get("broker_day") != day:
            return wire("LOCK;reason=BROKER_DAY_MISMATCH")
        d = ns["_mt4_record_heartbeat"](p)
        if not d.get("broker_day_reconciled"):
            return wire("LOCK;reason=BROKER_DAY_HISTORY_UNVERIFIED")
        locked, reason = ns["mt4_is_locked"]()
        if locked or d.get("locked"):
            return wire("LOCK;reason="+str(reason or d.get("lock_reason") or "RISK_GUARD"))
        lab = ns.get("V487_LAB")
        if lab is None:
            return wire("WAIT;reason=LAB_UNAVAILABLE")
        # Require healthy persistent storage before offering any signal.
        store = ns["SHADOW_RESEARCH_STORE"]
        st = store.status()
        if not st.get("entry_ready", False):
            return wire("LOCK;reason=STORAGE_NOT_HEALTHY")
        # Old EA can manage existing W orders, but cannot open new ones.
        if p.get("ea_version") != ZR_VERSION:
            return wire("WAIT;reason=UPDATE_EA_ZR_1_11")
        # Broker terminal reports ALL active/pending orders. Local EA checks again
        # immediately before execution, and persists the receipt-minute ID.
        if p.get("open_orders") != "0" or p.get("blocked_minute") != "0":
            return wire("WAIT;reason=POSITION_OR_ORDERS_PRESENT")
        rows = list(lab.state.get("trades", {}).values())
        base_rows = list(ns.get("V48_SHADOW_STATE", {}).get("signals", []))
        signal = zr_candidate(rows, base_rows, time.time(), ns["shadow_trading_day_key"]())
        if not signal:
            return wire("WAIT;reason=NO_FRESH_ZR")
        try:
            _ensure_audit(store)
        except Exception:
            return wire("LOCK;reason=W_AUDIT_UNAVAILABLE")
        return wire("SIGNAL;id={id};side={side};entry={entry:.3f};sl={sl:.3f};tp={tp:.3f};be={be};mode={mode}".format(**signal))

    @app.route("/w-demo/strategy_status", methods=["GET"])
    def zr_strategy_status():
        return app.json.response({"strategy":"Z1_OR_RANGE_M1_SCOUT","target_points":3,
              "break_even":False,"max_open_orders":1,"demo_only":True,
              "ea_version_required":ZR_VERSION,"legacy_w_entries":False,
              "lot":0.01,"sessions":["EUROPE","NEWYORK"]})

    @app.route("/w-demo/state", methods=["POST"])
    def w_demo_state():
        p, deny = auth()
        if deny is not None:
            return deny
        lab = ns.get("V487_LAB")
        if lab is None:
            return wire("WAIT;reason=LAB_UNAVAILABLE")
        sid = p.get("signal_id")
        for group, row in representatives(list(lab.state.get("trades", {}).values())).items():
            if hashlib.sha256(repr(group).encode()).hexdigest()[:20] != sid:
                continue
            stamp, entry, sl, side, key, t = row
            tr = t.get("tracks", {}).get("TP9_BE3", {})
            return wire("STATE;entry={:.3f};be={};status={}".format(entry,int(bool(tr.get("be_active"))),tr.get("status","UNKNOWN")))
        base_rows = list(ns.get("V48_SHADOW_STATE", {}).get("signals", []))
        for group, row in zr_representatives(list(lab.state.get("trades", {}).values()), base_rows).items():
            if _zr_id(group) != sid:
                continue
            stamp, entry, sl, side, key, t = row
            tr = t.get("tracks", {}).get("TP3", {})
            return wire("STATE;entry={:.3f};be=0;status={}".format(entry,tr.get("status","UNKNOWN")))
        return wire("WAIT;reason=SIGNAL_NOT_FOUND")

    @app.route("/w-demo/event", methods=["POST"])
    def w_demo_event():
        p, deny = auth()
        if deny is not None:
            return deny
        event = p.get("event")
        try:
            ticket = int(p.get("ticket", "0"))
        except ValueError:
            return wire("DENY;reason=BAD_TICKET",400)
        if event not in ("OPENED","BE","CLOSED") or ticket <= 0:
            return wire("DENY;reason=BAD_EVENT",400)
        fields = {}
        for k in ("entry","sl","tp","volume","pnl","close","closed_at"):
            try:
                fields[k]=float(p.get(k,""))
                if not math.isfinite(fields[k]):
                    raise ValueError()
            except ValueError:
                return wire("DENY;reason=BAD_NUMBER",400)
        if abs(fields["volume"] - .01)>1e-8 or p.get("side") not in ("BUY","SELL"):
            return wire("DENY;reason=BAD_TRADE",400)
        fields.update(event=event,ticket=ticket,account=ACCOUNT,side=p["side"],
                      symbol=str(p.get("symbol",""))[:32],signal_id=str(p.get("signal_id",""))[:20])
        # Distinguish the new regime without changing the existing audit schema.
        fields["strategy"] = "ZR_TP30" if p.get("strategy") == "ZR_TP30" else "W_PRE_NY"
        try:
            store=ns["SHADOW_RESEARCH_STORE"]
            _ensure_audit(store)
            import psycopg2
            with psycopg2.connect(store._dsn,connect_timeout=3) as conn:
                with conn.cursor() as cur:
                    cur.execute("SET LOCAL statement_timeout = '2500ms'")
                    cur.execute("INSERT INTO gold_w_demo_events(account,ticket,event,payload) VALUES (%s,%s,%s,%s::jsonb) ON CONFLICT(account,ticket,event) DO NOTHING",
                                (ACCOUNT,ticket,event,json.dumps(fields)))
            return wire("OK")
        except Exception:
            return wire("DENY;reason=AUDIT_WRITE_FAILED",503)

# Cache successful schema creation per worker; no query on idle polls.
_audit_ready_until = 0.0

def _ensure_audit(store):
    global _audit_ready_until
    if time.monotonic() < _audit_ready_until:
        return
    import psycopg2
    if not getattr(store,"_dsn",""):
        raise RuntimeError("no DSN")
    with psycopg2.connect(store._dsn,connect_timeout=3) as conn:
        with conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout = '2500ms'")
            cur.execute("CREATE TABLE IF NOT EXISTS gold_w_demo_events (account text NOT NULL,ticket bigint NOT NULL,event text NOT NULL,payload jsonb NOT NULL,created_at timestamptz NOT NULL DEFAULT now(),PRIMARY KEY(account,ticket,event))")
    _audit_ready_until = time.monotonic() + 60
