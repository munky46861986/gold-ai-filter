"""Isolated W PRE_NY demo bridge. No broker orders are queued by the server.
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
        if not st.get("configured") or st.get("errors", 0):
            return wire("LOCK;reason=STORAGE_NOT_HEALTHY")
        # Do not route legacy commands; this endpoint is dedicated to W.
        # No database connection for routine WAIT polls.
        rows = list(lab.state.get("trades", {}).values())
        signals = candidates(rows, time.time())
        if not signals:
            return wire("WAIT;reason=NO_FRESH_W")
        try:
            _ensure_audit(store)
        except Exception:
            return wire("LOCK;reason=W_AUDIT_UNAVAILABLE")
        return wire("\n".join("SIGNAL;id={id};side={side};entry={entry:.3f};sl={sl:.3f};tp={tp:.3f};be={be}".format(**s) for s in signals))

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
