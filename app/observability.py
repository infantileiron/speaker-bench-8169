from collections import Counter, defaultdict

from app import feedback, releases
from app.errors import BusinessError, Conflict
from app.jsoncodec import load


def _invalid(generation):
    return Conflict("Stored observations failed validation", details={"generation": generation})


def _observed_items(db, generation):
    exposure_items = {}
    rows = db.execute("SELECT id, ids FROM impressions WHERE generation=? ORDER BY id", (generation,))
    for row in rows:
        try:
            items = load(row["ids"])
        except BusinessError as error:
            raise _invalid(generation) from error
        if (not isinstance(items, list)
                or any(not isinstance(item, str) or not item.strip() or len(item) > 1024
                       or any(ord(letter) < 32 for letter in item) for item in items)
                or len(set(items)) != len(items)):
            raise _invalid(generation)
        exposure_items[row["id"]] = set(items)
    return exposure_items


def _response_counts(db, generation, exposures):
    responders = defaultdict(set)
    counts = Counter()
    rows = db.execute(
        "SELECT impression,item,event FROM responses JOIN impressions ON impressions.id=responses.impression "
        "WHERE impressions.generation=? ORDER BY impression,item,event", (generation,))
    for row in rows:
        key, item, event = row["impression"], row["item"], row["event"]
        if event not in feedback.EVENTS or item not in exposures[key]:
            raise _invalid(generation)
        responders[event].add(key)
        counts[event] += 1
    return counts, responders


def _rate(numerator, denominator):
    return round(numerator / denominator, 6) if denominator else None


def _rate_delta(numerator_current, denominator_current,
                numerator_previous, denominator_previous):
    # 必须用未舍入的比率相减后再保留六位小数；先把两个比率各自舍入到六位
    # 再相减，会把 1/1023 与 1/1022 这种真实增减（约 0.000000956）误写成 0。
    if not denominator_current or not denominator_previous:
        return None
    return round(numerator_current / denominator_current
                 - numerator_previous / denominator_previous, 6)


def _summarize(db, release):
    generation = release["generation"]
    exposure_items = _observed_items(db, generation)
    counts, responders = _response_counts(db, generation, exposure_items)
    impressions = len(exposure_items)
    nonempty = sum(bool(exposed) for exposed in exposure_items.values())
    distinct = len({item for items in exposure_items.values() for item in items})
    return {"generation": generation, "impressions": impressions, "events": dict(counts),
            "exposures": sum(map(len, exposure_items.values())), "nonempty_impressions": nonempty,
            "distinct_exposed_items": distinct,
            "event_responder_counts": {event: len(responders[event]) for event in sorted(feedback.EVENTS)},
            "event_impression_rates": {event: _rate(len(responders[event]), nonempty)
                                       for event in sorted(feedback.EVENTS)},
            "empty_result_rate": _rate(impressions - nonempty, impressions)}


def _delta(current, previous):
    old_rates, new_rates = previous["event_impression_rates"], current["event_impression_rates"]
    old_responders = previous.get("event_responder_counts", {})
    new_responders = current.get("event_responder_counts", {})
    return {
        "impressions": current["impressions"] - previous["impressions"],
        "exposures": current["exposures"] - previous["exposures"],
        "events": {event: current["events"].get(event, 0) - previous["events"].get(event, 0)
                   for event in sorted(feedback.EVENTS)},
        "event_impression_rates": {event: _rate_delta(
            new_responders.get(event, 0), current["nonempty_impressions"],
            old_responders.get(event, 0), previous["nonempty_impressions"])
            for event in sorted(feedback.EVENTS)},
        "event_impression_rate_display": {event: (round(new_rates[event] - old_rates[event], 6)
                                                  if new_rates[event] is not None and old_rates[event] is not None
                                                  else None)
                                          for event in sorted(feedback.EVENTS)},
    }


def measurements(db, generation):
    release = releases.get_release(db, generation)
    current = _summarize(db, release)
    parent = release["parent"]
    previous = _summarize(db, releases.get_release(db, parent)) if parent is not None else None
    return {**current, "previous": previous, "delta": _delta(current, previous) if previous is not None else None}
