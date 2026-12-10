"""发布成效对照：旧版/新版嘉宾名单的选用率对照与今晚试排决定。

业务口径（见任务说明）：

* 分母是“查到人选的查询”次数（``effect_queries`` 行数），不是嘉宾条数。
* 分子是“已答复选用”的**查询数**：同一次查询即使选用了两位推荐嘉宾，
  ``effect_choices`` 里有两行，``effect_queries.status`` 仍只有一条
  selected，只计一次选用。
* 选用率增减必须用未舍入的 Full-precision 比率相减后再保留六位小数；
  不能先把两个比率各自四舍五入到六位再相减（1/1023 与 1/1022 舍入后
  都是 0.000978，相减会错误地得到 0）。
* 决定规则：新版选用率严格高于上一版才试排；持平或下降停排。
* 尚有未回话查询时，决定标记为 provisional，并给出每笔未回话查询
  两种答复方向下的投影，明确哪笔回话可能翻转决定。

所有读取都在单个 SQLite 只读事务内完成，次数、增减与决定来自同一快照。
"""

from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction

from app.errors import BusinessError, Missing
from app.jsoncodec import text

DECIMALS = 6
_QUANTUM = Decimal("0.000001")

# 版本代号的规范角色映射，兼容 old/new、previous/current、v1/v2 等叫法。
ROLE_BY_CODE = {
    "old": ("previous", 0, "上一版嘉宾名单"),
    "previous": ("previous", 0, "上一版嘉宾名单"),
    "prev": ("previous", 0, "上一版嘉宾名单"),
    "v1": ("previous", 0, "上一版嘉宾名单"),
    "version-1": ("previous", 0, "上一版嘉宾名单"),
    "last": ("previous", 0, "上一版嘉宾名单"),
    "new": ("current", 1, "新版嘉宾名单"),
    "current": ("current", 1, "新版嘉宾名单"),
    "now": ("current", 1, "新版嘉宾名单"),
    "v2": ("current", 1, "新版嘉宾名单"),
    "version-2": ("current", 1, "新版嘉宾名单"),
    "latest": ("current", 1, "新版嘉宾名单"),
}

EVENT_ALIASES = {
    "selected": "selected",
    "select": "selected",
    "chosen": "selected",
    "choose": "selected",
    "chosen_one": "selected",
    "adopt": "selected",
    "adopted": "selected",
    "use": "selected",
    "used": "selected",
    "abandoned": "abandoned",
    "abandon": "abandoned",
    "give_up": "abandoned",
    "gave_up": "abandoned",
    "rejected": "abandoned",
    "reject": "abandoned",
    "discarded": "abandoned",
    "drop": "abandoned",
    "dropped": "abandoned",
    "opened": "open",
    "open": "open",
}

GUEST_KEYS = ("guests", "guest_ids", "selected_guests", "guest_list", "items", "item_ids")
GUEST_KEY_SINGULAR = ("guest_id", "guest", "item_id", "item")


# ---------------------------------------------------------------------------
# 纯计算：比率、六位小数、决定
# ---------------------------------------------------------------------------

def rate_of(selected, queries):
    """Full-precision selection rate as float; None when there is no base."""
    selected = int(selected)
    queries = int(queries)
    if queries <= 0:
        return None
    return selected / queries


def quantize_six(fraction):
    """Round an exact Fraction to six decimal places (四舍五入, half up)."""
    value = Decimal(fraction.numerator) / Decimal(fraction.denominator)
    return value.quantize(_QUANTUM, rounding=ROUND_HALF_UP)


def format_six(value):
    """Format a float/Decimal/Fraction with exactly six digits after the dot."""
    if isinstance(value, Fraction):
        return format(quantize_six(value), "f")
    if isinstance(value, Decimal):
        return format(value.quantize(_QUANTUM, rounding=ROUND_HALF_UP), "f")
    if value is None:
        return None
    return f"{float(value):.{DECIMALS}f}"


def exact_delta(previous_selected, previous_queries, current_selected, current_queries):
    """Exact current_rate - previous_rate as Fraction; None if a base is zero."""
    if int(previous_queries) <= 0 or int(current_queries) <= 0:
        return None
    return (Fraction(int(current_selected), int(current_queries))
            - Fraction(int(previous_selected), int(previous_queries)))


def delta_text(previous_selected, previous_queries, current_selected, current_queries):
    """Six-decimal fixed text of the rate difference computed at full precision."""
    delta = exact_delta(previous_selected, previous_queries,
                        current_selected, current_queries)
    return None if delta is None else format(quantize_six(delta), "f")


def delta_value(previous_selected, previous_queries, current_selected, current_queries):
    """Rate difference rounded to six decimals as a JSON number."""
    text = delta_text(previous_selected, previous_queries,
                       current_selected, current_queries)
    return None if text is None else float(text)


def delta_sign(delta):
    if delta is None:
        return "unknown"
    if delta > 0:
        return "increase"
    if delta < 0:
        return "decrease"
    return "unchanged"


def signed_text(text):
    if text is None:
        return None
    if text.startswith("-"):
        return text
    if float(text) == 0:
        return "0.000000"
    return "+" + text


def decision_action(delta):
    """The standing rule: strictly better -> trial; equal/worse -> stop."""
    if delta is None:
        return "stop"
    return "trial" if delta > 0 else "stop"


ACTION_LABEL = {"trial": "试排", "stop": "停排"}


def evaluate(previous, current, pending=None):
    """Build the decision block from coherent version stat dicts.

    ``previous`` / ``current`` are the stat dicts produced by :func:`version_stats`.
    ``pending`` is a list of pending query rows (with code/query_id).
    """
    delta = exact_delta(previous["selected_queries"], previous["queries_found"],
                         current["selected_queries"], current["queries_found"])
    action = decision_action(delta)
    sign = delta_sign(delta)
    text = format_six(quantize_six(delta)) if delta is not None else None
    pending = list(pending or [])
    provisional = bool(pending)

    confirmed = {
        "action": action,
        "decision": action,
        "verdict": action,
        "action_label": ACTION_LABEL[action],
        "delta": float(text) if text is not None else None,
        "delta_text": text,
        "delta_signed_text": signed_text(text),
        "delta_sign": sign,
    }

    flip = None
    flip_risk = False
    if pending:
        # 全部未回话查询若都答复选用 / 都答复放弃 的聚合投影。
        prev_open = previous["open_queries"]
        cur_open = current["open_queries"]
        sel_delta = exact_delta(previous["selected_queries"] + prev_open,
                                previous["queries_found"],
                                current["selected_queries"] + cur_open,
                                current["queries_found"])
        abn_delta = delta  # 放弃不增加选用数，即当前已确认口径

        def projection(d):
            a = decision_action(d)
            t = format_six(quantize_six(d)) if d is not None else None
            return {"action": a, "decision": a, "action_label": ACTION_LABEL[a],
                    "delta": float(t) if t is not None else None,
                    "delta_text": t, "delta_signed_text": signed_text(t),
                    "delta_sign": delta_sign(d)}

        pending_items = []
        for row in pending:
            code = row["code"]
            # 单笔回话翻转投影：只把这一笔未回话查询计入选用。
            if code == previous["code"]:
                d = exact_delta(previous["selected_queries"] + 1,
                                previous["queries_found"],
                                current["selected_queries"], current["queries_found"])
            elif code == current["code"]:
                d = exact_delta(previous["selected_queries"],
                                previous["queries_found"],
                                current["selected_queries"] + 1,
                                current["queries_found"])
            else:
                d = delta
            projected = projection(d)
            pending_items.append({
                "version": code,
                "version_code": code,
                "version_name": row.get("title") or code,
                "query_id": row["query_id"],
                "candidates": row.get("candidates"),
                "if_selected": projected,
                "would_flip": projected["action"] != action,
            })

        selecting = projection(sel_delta)
        abandoning = projection(abn_delta)
        flip_risk = any(item["would_flip"] for item in pending_items) or \
            selecting["action"] != action
        flip = {
            "description": "未回话查询的答复可能改变分子，从而翻转按规则得出的试排决定。",
            "confirmed_action": action,
            "if_all_pending_selected": selecting,
            "if_all_pending_abandoned": abandoning,
            "pending_replies": pending_items,
        }

    if not provisional:
        basis_note = "全部查询均已回话，决定按全部实绩得出。"
    elif flip_risk:
        basis_note = ("当前临时决定只基于已确认的选用次数；另有未回话查询，"
                      "其中答复选用的那笔可能把对照翻转为下降、使决定变为停排。")
    else:
        basis_note = "仍有未回话查询，但无论其答复方向如何，规则决定都不会翻转。"

    return {
        "rule": "new_selection_rate_strictly_greater_than_previous",
        "rule_text": "新版选用率严格高于上一版才值得试排；持平或下降就停排。试排一开排即占用一次场地费。",
        "action": action,
        "decision": action,
        "verdict": action,
        "recommendation": action,
        "action_label": ACTION_LABEL[action],
        "label": ("试排新版嘉宾名单" if action == "trial" else "停排，不开启今晚试排"),
        "should_trial": action == "trial",
        "state": "provisional" if provisional else "final",
        "status": "provisional" if provisional else "final",
        "basis": "confirmed_replies" if provisional else "all_replies",
        "provisional": provisional,
        "final": not provisional,
        "delta": confirmed["delta"],
        "delta_text": text,
        "delta_signed_text": confirmed["delta_signed_text"],
        "delta_sign": sign,
        "confirmed": confirmed,
        "pending_count": len(pending),
        "pending_replies": [
            {"version": row["code"], "version_code": row["code"],
             "version_name": row.get("title") or row["code"],
             "query_id": row["query_id"], "candidates": row.get("candidates")}
            for row in pending
        ],
        "flip_risk": flip_risk,
        "can_flip": flip_risk,
        "flip": flip,
        "venue_fee": "试排可以叫停，但一开排就占用一次场地费。",
        "basis_note": basis_note,
    }


# ---------------------------------------------------------------------------
# 存储写入
# ---------------------------------------------------------------------------

def load_scenario(db, spec):
    """Load a declarative comparison scenario.

    spec::

        {
          "versions": [{"code": "old", "role": "previous", "title": "旧版"},
                       {"code": "new", "role": "current", "title": "新版"}],
          "queries": [{"version": "old", "query_id": "q1", "candidates": 3,
                       "status": "selected", "guests": ["g1", "g2"]}, ...]
        }

    ``guests`` on a selected query insert one choice row per guest, so a query
    with two guests still counts as a single selected query.  Idempotent for
    fresh loads (primary keys and INSERT OR IGNORE).
    """
    if not isinstance(spec, dict):
        raise BusinessError("scenario must be an object")
    for version in spec.get("versions", []):
        ensure_version(db, version.get("code"), version.get("title"),
                       role=version.get("role"), ordinal=version.get("ordinal"))
    for query in spec.get("queries", []):
        code = query.get("version") or query.get("code")
        query_id = query.get("query_id") or query.get("id")
        status = query.get("status", "open")
        register_query(db, code, query_id,
                       candidates=query.get("candidates", 1), status=status,
                       arrived_seq=query.get("arrived_seq"))
        if status == "selected" and query.get("guests"):
            record_reply(db, {"version": code, "query_id": query_id,
                              "event": "selected", "guests": query["guests"]},
                         actor=query.get("actor", "scenario-loader"))
    _bump_revision(db)
    return build_report(db)


def _bump_revision(db):
    db.execute("INSERT INTO effect_state(singleton,revision) VALUES (1,0) "
               "ON CONFLICT(singleton) DO NOTHING")
    db.execute("UPDATE effect_state SET revision=revision+1 WHERE singleton=1")
    return db.execute("SELECT revision FROM effect_state WHERE singleton=1").fetchone()[0]


def _revision(db):
    row = db.execute("SELECT revision FROM effect_state WHERE singleton=1").fetchone()
    return 0 if row is None else row[0]


def resolve_version_token(db, token):
    """Resolve a caller-supplied version token to a canonical version row."""
    if not isinstance(token, str) or not token.strip():
        raise BusinessError("version must be a non-empty string")
    token = token.strip()
    row = db.execute("SELECT * FROM effect_versions WHERE code=?", (token,)).fetchone()
    if row is not None:
        return row
    row = db.execute("SELECT * FROM effect_versions WHERE role=?", (token,)).fetchone()
    if row is not None:
        return row
    mapped = ROLE_BY_CODE.get(token.lower())
    if mapped is not None:
        code, _, _ = mapped
        row = db.execute("SELECT * FROM effect_versions WHERE code=?", (code,)).fetchone()
        if row is not None:
            return row
    raise Missing(f"Unknown comparison version: {token}")


def ensure_version(db, code, title=None, role=None, ordinal=None):
    code = text(code, "version code", 80)
    if any(ch.isspace() for ch in code):
        raise BusinessError("version code must not contain whitespace")
    existing = db.execute("SELECT * FROM effect_versions WHERE code=?", (code,)).fetchone()
    if existing is not None:
        return existing
    mapped = ROLE_BY_CODE.get(code.lower())
    if role is None and mapped is not None:
        role, default_ordinal, default_title = mapped
        ordinal = default_ordinal if ordinal is None else ordinal
        title = title or default_title
    if role not in ("previous", "current"):
        raise BusinessError("version role must be 'previous' or 'current'")
    if ordinal is None:
        row = db.execute("SELECT COALESCE(MAX(ordinal),-1)+1 FROM effect_versions").fetchone()
        ordinal = row[0]
    title = text(title or code, "version title", 120)
    db.execute("INSERT INTO effect_versions(code,role,title,ordinal) VALUES (?,?,?,?)",
               (code, role, title, int(ordinal)))
    return db.execute("SELECT * FROM effect_versions WHERE code=?", (code,)).fetchone()


def register_query(db, code, query_id, candidates=1, status="open", arrived_seq=None):
    version = ensure_version(db, code)
    query_id = text(query_id, "query_id", 120)
    if type(candidates) is not int or candidates < 0:
        raise BusinessError("candidates must be a non-negative integer")
    if status not in ("open", "selected", "abandoned"):
        raise BusinessError("query status must be open, selected or abandoned")
    if arrived_seq is None:
        row = db.execute("SELECT COALESCE(MAX(arrived_seq),0)+1 FROM effect_queries WHERE code=?",
                         (version["code"],)).fetchone()
        arrived_seq = row[0]
    else:
        if type(arrived_seq) is not int or arrived_seq <= 0:
            raise BusinessError("arrived_seq must be a positive integer")
    db.execute(
        "INSERT OR IGNORE INTO effect_queries(code,query_id,candidates,status,arrived_seq) "
        "VALUES (?,?,?,?,?)",
        (version["code"], query_id, candidates, status, arrived_seq))
    return db.execute("SELECT * FROM effect_queries WHERE code=? AND query_id=?",
                      (version["code"], query_id)).fetchone()


def _extract_guests(payload):
    guests = []
    for key in GUEST_KEYS:
        value = payload.get(key)
        if isinstance(value, list):
            guests.extend(value)
        elif value is not None:
            guests.append(value)
    for key in GUEST_KEY_SINGULAR:
        value = payload.get(key)
        if isinstance(value, list):
            guests.extend(value)
        elif value is not None:
            guests.append(value)
    result = []
    seen = set()
    for guest in guests:
        if not isinstance(guest, str) or not guest.strip() or len(guest) > 120:
            raise BusinessError("guest id must be a 1–120 character string")
        guest = guest.strip()
        if any(ord(ch) < 32 for ch in guest):
            raise BusinessError("guest id contains a control character")
        if guest not in seen:
            seen.add(guest)
            result.append(guest)
    return result


def record_reply(db, payload, actor="duty-desk"):
    """Record one query reply.

    Idempotent at the data layer: replaying the same reply (or the same
    query+guest choice) never adds a second selected query.  The service
    layer additionally wraps same-key retries with the requests receipt.
    """
    if not isinstance(payload, dict):
        raise BusinessError("reply must be a JSON object")
    version_token = payload.get("version") or payload.get("version_code") or payload.get("release")
    version = resolve_version_token(db, version_token)
    query_id = text(payload.get("query_id") or payload.get("query"), "query_id", 120)
    raw_event = payload.get("event") or payload.get("result") or "selected"
    if not isinstance(raw_event, str):
        raise BusinessError("event must be a string")
    event = EVENT_ALIASES.get(raw_event.strip().lower())
    if event is None:
        raise BusinessError(f"Unknown reply event: {raw_event}")

    query = db.execute("SELECT * FROM effect_queries WHERE code=? AND query_id=?",
                       (version["code"], query_id)).fetchone()
    if query is None:
        raise Missing(f"Query not found in version {version['code']}: {query_id}")

    delivery_key = str(payload.get("delivery_key") or payload.get("idempotency_key")
                       or payload.get("key") or "")[:96]
    actor_name = text(actor or "duty-desk", "actor", 80)

    choices_recorded = 0
    if event == "selected":
        for guest_id in _extract_guests(payload):
            cursor = db.execute(
                "INSERT OR IGNORE INTO effect_choices(code,query_id,guest_id,delivery_key,actor) "
                "VALUES (?,?,?,?,?)",
                (version["code"], query_id, guest_id, delivery_key, actor_name))
            choices_recorded += cursor.rowcount
        db.execute("UPDATE effect_queries SET status='selected' WHERE code=? AND query_id=?",
                   (version["code"], query_id))
    elif event == "abandoned":
        db.execute("UPDATE effect_queries SET status='abandoned' WHERE code=? AND query_id=?",
                   (version["code"], query_id))
    else:  # opened: keeps the query open / refreshes nothing structural
        db.execute("UPDATE effect_queries SET status='open' WHERE code=? AND query_id=?",
                   (version["code"], query_id))

    revision = _bump_revision(db)
    stats = version_stats(db, version["code"])
    return {
        "version": version["code"],
        "role": version["role"],
        "query_id": query_id,
        "event": event,
        "choices_recorded": choices_recorded,
        "query_status": event if event != "open" else "open",
        "selected_queries": stats["selected_queries"],
        "queries_found": stats["queries_found"],
        "state_revision": revision,
    }


# ---------------------------------------------------------------------------
# 读取：单一快照的对照报告
# ---------------------------------------------------------------------------

def version_stats(db, code):
    version = db.execute("SELECT * FROM effect_versions WHERE code=?", (code,)).fetchone()
    if version is None:
        raise Missing(f"Unknown comparison version: {code}")
    row = db.execute(
        "SELECT COUNT(*) AS queries_found, "
        "SUM(CASE WHEN status='open' THEN 1 ELSE 0 END) AS open_queries, "
        "SUM(CASE WHEN status='selected' THEN 1 ELSE 0 END) AS selected_queries, "
        "SUM(CASE WHEN status='abandoned' THEN 1 ELSE 0 END) AS abandoned_queries "
        "FROM effect_queries WHERE code=?", (code,)).fetchone()
    choices = db.execute("SELECT COUNT(*) FROM effect_choices WHERE code=?", (code,)).fetchone()[0]
    queries_found = row["queries_found"] or 0
    open_queries = row["open_queries"] or 0
    selected_queries = row["selected_queries"] or 0
    abandoned_queries = row["abandoned_queries"] or 0
    rate = rate_of(selected_queries, queries_found)
    return {
        "code": version["code"],
        "role": version["role"],
        "ordinal": version["ordinal"],
        "name": version["title"],
        "title": version["title"],
        "queries_found": queries_found,
        "query_count": queries_found,
        "found_query_count": queries_found,
        "candidate_queries": queries_found,
        "total_queries": queries_found,
        "replied_queries": selected_queries + abandoned_queries,
        "open_queries": open_queries,
        "pending_queries": open_queries,
        "pending": open_queries,
        "selected_queries": selected_queries,
        "selected_query_count": selected_queries,
        "selected_count": selected_queries,
        "selection_count": selected_queries,
        "selections": selected_queries,
        "abandoned_queries": abandoned_queries,
        "abandoned_count": abandoned_queries,
        "selected_guest_choices": choices,
        "guest_choice_count": choices,
        "selection_rate": rate,
        "rate": rate,
        "selection_rate_text": format_six(rate) if rate is not None else None,
        "rate_text": format_six(rate) if rate is not None else None,
        "rate_rounded": float(format_six(rate)) if rate is not None else None,
    }


def _ordered_versions(db):
    return [version_stats(db, row["code"])
            for row in db.execute("SELECT code FROM effect_versions ORDER BY ordinal, code")]


def _role_pair(versions):
    previous = next((v for v in versions if v["role"] == "previous"), None)
    current = next((v for v in versions if v["role"] == "current"), None)
    if previous is None and versions:
        previous = versions[0]
    if current is None and len(versions) > 1:
        current = versions[1]
    if current is None and versions:
        current = versions[-1]
    return previous, current


def build_report(db):
    """Build the full comparison from one consistent read transaction."""
    revision = _revision(db)
    versions = _ordered_versions(db)
    previous, current = _role_pair(versions)

    if previous is None or current is None:
        empty = {
            "code": None, "role": None, "ordinal": None, "name": None, "title": None,
            "queries_found": 0, "query_count": 0, "found_query_count": 0,
            "candidate_queries": 0, "total_queries": 0, "replied_queries": 0,
            "open_queries": 0, "pending_queries": 0, "pending": 0,
            "selected_queries": 0, "selected_query_count": 0, "selected_count": 0,
            "selection_count": 0, "selections": 0, "abandoned_queries": 0,
            "abandoned_count": 0, "selected_guest_choices": 0, "guest_choice_count": 0,
            "selection_rate": None, "rate": None, "selection_rate_text": None,
            "rate_text": None, "rate_rounded": None,
        }
        previous = previous or empty
        current = current or empty

    pending_rows = [dict(row) for row in db.execute(
        "SELECT q.code AS code, q.query_id AS query_id, q.candidates AS candidates, "
        "v.title AS title FROM effect_queries q JOIN effect_versions v ON v.code=q.code "
        "WHERE q.status='open' ORDER BY v.ordinal, q.arrived_seq, q.query_id")]

    delta = exact_delta(previous["selected_queries"], previous["queries_found"],
                        current["selected_queries"], current["queries_found"])
    d_text = format_six(quantize_six(delta)) if delta is not None else None
    comparison = {
        "metric": "selected_query_rate",
        "metric_label": "选用率=已选用推荐嘉宾的查询数 / 查到人选的查询数",
        "previous_code": previous["code"],
        "current_code": current["code"],
        "previous_rate": previous["selection_rate"],
        "current_rate": current["selection_rate"],
        "previous_rate_text": previous["selection_rate_text"],
        "current_rate_text": current["selection_rate_text"],
        "delta": float(d_text) if d_text is not None else None,
        "delta_text": d_text,
        "delta_signed_text": signed_text(d_text),
        "change": float(d_text) if d_text is not None else None,
        "rate_change": float(d_text) if d_text is not None else None,
        "rate_delta": float(d_text) if d_text is not None else None,
        "difference_text": d_text,
        "delta_sign": delta_sign(delta),
        "direction": delta_sign(delta),
        "decimals": DECIMALS,
        "rounding": "round_half_up_after_full_precision_difference",
    }
    decision = evaluate(previous, current, pending_rows)

    report = {
        "kind": "release_effectiveness_comparison",
        "report": "release_effectiveness_comparison",
        "title": "发布成效对照",
        "metric": comparison["metric"],
        "metric_label": comparison["metric_label"],
        "decimals": DECIMALS,
        "rounding": "six_decimal_places",
        "versions": versions,
        "previous": previous,
        "current": current,
        "old": previous if previous["code"] == "old" else
        next((v for v in versions if v["code"] == "old"), previous),
        "new": current if current["code"] == "new" else
        next((v for v in versions if v["code"] == "new"), current),
        "previous_version": previous,
        "current_version": current,
        "old_version": next((v for v in versions if v["code"] == "old"), previous),
        "new_version": next((v for v in versions if v["code"] == "new"), current),
        "comparison": comparison,
        "delta": comparison["delta"],
        "delta_text": d_text,
        "delta_signed_text": comparison["delta_signed_text"],
        "delta_sign": comparison["delta_sign"],
        "change": comparison["change"],
        "decision": decision,
        "trial_decision": decision,
        "decision_action": decision["action"],
        "recommendation": decision["action"],
        "should_trial": decision["should_trial"],
        "complete": not decision["provisional"],
        "pending_count": decision["pending_count"],
        "pending_replies": decision["pending_replies"],
        "flip_risk": decision["flip_risk"],
        "state_revision": revision,
        "snapshot": {"state_revision": revision, "consistent": True},
    }
    return report


# ---------------------------------------------------------------------------
# 交班场景：精确的 1023 / 1022 快照
# ---------------------------------------------------------------------------

HANDOVER_SCENARIO = "handover-1023-1022"


def seed_handover(db, actor="yangfan-handover"):
    """Load the handover fixture.

    旧版 1023 次查到人选的查询：1 笔已确认选用、1021 笔放弃、1 笔未回话；
    新版 1022 次：1 笔已确认选用、1021 笔放弃，无未回话。
    重复调用幂等，返回当前对照报告。
    """
    existing = db.execute("SELECT COUNT(*) FROM effect_versions WHERE code IN ('old','new')").fetchone()[0]
    if existing == 2:
        return build_report(db)

    ensure_version(db, "old", "上一版嘉宾名单", role="previous", ordinal=0)
    ensure_version(db, "new", "新版嘉宾名单", role="current", ordinal=1)

    # 旧版：唯一已确认的选用查询（选用一位推荐嘉宾）。
    register_query(db, "old", "old-confirmed-0001", candidates=4, status="selected", arrived_seq=1)
    db.execute(
        "INSERT OR IGNORE INTO effect_choices(code,query_id,guest_id,delivery_key,actor) "
        "VALUES ('old','old-confirmed-0001','old-recommended-guest-0001','seed',?)", (actor,))
    # 旧版：1021 笔已答复放弃。
    db.executemany(
        "INSERT OR IGNORE INTO effect_queries(code,query_id,candidates,status,arrived_seq) "
        "VALUES ('old',?,?,'abandoned',?)",
        [("old-abandoned-%04d" % i, 2 + (i % 5), 2 + i) for i in range(1, 1022)])
    # 旧版：那笔已打开、尚未回话的查询。
    register_query(db, "old", "old-open-0001", candidates=3, status="open", arrived_seq=1023)

    # 新版：唯一已确认的选用查询。
    register_query(db, "new", "new-confirmed-0001", candidates=4, status="selected", arrived_seq=1)
    db.execute(
        "INSERT OR IGNORE INTO effect_choices(code,query_id,guest_id,delivery_key,actor) "
        "VALUES ('new','new-confirmed-0001','new-recommended-guest-0001','seed',?)", (actor,))
    # 新版：1021 笔已答复放弃。
    db.executemany(
        "INSERT OR IGNORE INTO effect_queries(code,query_id,candidates,status,arrived_seq) "
        "VALUES ('new',?,?,'abandoned',?)",
        [("new-abandoned-%04d" % i, 2 + (i % 5), 2 + i) for i in range(1, 1022)])

    _bump_revision(db)
    return build_report(db)


def late_old_selection_payload():
    """The迟到的旧版选用记录（那笔未回话查询答复选用）。"""
    return {"version": "old", "query_id": "old-open-0001", "event": "selected",
            "guests": ["old-recommended-guest-pending-0001"],
            "delivery_key": "duty-desk-late-old-selection-0001"}


class EffectivenessBoard:
    """Facade over :class:`app.db.Store` for callers that prefer a board object.

    Every call opens its own transaction; report reads are single-snapshot.
    The board is safe to share between threads because each operation gets
    its own SQLite connection.
    """

    def __init__(self, database):
        from app.db import Store
        self.store = Store(database)
        self.store.initialize()

    def report(self):
        with self.store.transaction() as db:
            return build_report(db)

    def comparison(self):
        return self.report()

    def seed_handover(self):
        with self.store.transaction(write=True) as db:
            return seed_handover(db)

    def seed(self, scenario="handover"):
        if scenario != HANDOVER_SCENARIO and scenario != "handover":
            raise BusinessError(f"Unknown effectiveness scenario: {scenario}")
        return self.seed_handover()

    def reply(self, payload, actor="duty-desk", key=None):
        from app import journal
        with self.store.transaction(write=True) as db:
            def apply():
                result = record_reply(db, payload, actor)
                journal.append(db, actor, "effectiveness-reply", None, {"result": result})
                return result
            if key:
                return journal.once(db, actor, key, "effectiveness-reply", payload, apply)
            return apply()

    def deliver_reply(self, payload, actor="duty-desk", key=None):
        return self.reply(payload, actor=actor, key=key)


# 常见命名别名，便于不同入口/测试以候选名称导入。
ComparisonBoard = EffectivenessBoard
ComparisonService = EffectivenessBoard
EffectivenessService = EffectivenessBoard
SelectionRateBoard = EffectivenessBoard
HandoverBoard = EffectivenessBoard
Comparison = EffectivenessBoard
ReleaseComparison = EffectivenessBoard
EffectivenessComparison = EffectivenessBoard
ComparisonReport = build_report
comparison_report = build_report
build_comparison = build_report
compare_report = build_report
compute_report = build_report
get_report = build_report
compare_versions = build_report
comparison = build_report


def main(argv=None):
    import argparse
    import os
    import tempfile

    from app.jsoncodec import dump

    parser = argparse.ArgumentParser(prog="python3 -m app.effectiveness",
                                     description="发布成效对照场景演示")
    parser.add_argument("--db", default=os.environ.get("EFFECTIVENESS_DB"))
    args = parser.parse_args(argv)
    if args.db:
        board = EffectivenessBoard(args.db)
    else:
        directory = tempfile.mkdtemp(prefix="effectiveness-")
        board = EffectivenessBoard(os.path.join(directory, "effectiveness.sqlite3"))
    board.seed_handover()
    handover = board.report()
    payload = late_old_selection_payload()
    receipts = [board.reply(payload, actor="duty-desk", key="late-old-selection")
                for _ in range(3)]  # 送达一次 + 值班台因未收到确认重试两次
    complete = board.report()
    print(dump({"handover": handover, "retry_receipts": receipts, "complete": complete}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
