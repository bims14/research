"""Conservative guard for driver-initiated price recommendations."""
from math import isfinite


def recommend(passenger_price, allowed_prices, predictions, min_hourly_gain=10.0):
    """Return a recommendation only if it beats the passenger price in every scenario.

    predictions[price][scenario] contains win, done (unconditional), margin and
    hourly, plus a supported flag established from the training data for the price.
    """
    def usable(value):
        numbers = [value.get(k) for k in ("win", "done", "margin", "hourly")]
        return (value.get("supported") is True
                and all(isinstance(number, (float, int)) and isfinite(number) for number in numbers)
                and 0 <= value["done"] <= value["win"] <= 1)

    def describe(price, reason, variants):
        return {"recommended_price": price, "reason": reason,
                "win_probability_range": [min(v["win"] for v in variants.values()), max(v["win"] for v in variants.values())],
                "hourly_margin_range": [min(v["hourly"] for v in variants.values()), max(v["hourly"] for v in variants.values())]}

    reference = predictions.get(passenger_price, {})
    allowed = set(allowed_prices)
    if passenger_price not in allowed or not reference or not all(map(usable, reference.values())):
        return {"recommended_price": None, "reason": "reference_unavailable"}
    if min(v["margin"] for v in reference.values()) <= 0:
        fallback = {"recommended_price": None, "reason": "consider_skipping"}
    else:
        fallback = describe(passenger_price, "no_robust_raise", reference)
    qualifying = []
    for price in sorted(allowed):
        variants = predictions.get(price, {})
        if price <= passenger_price or variants.keys() != reference.keys():
            continue
        if not all(map(usable, variants.values())):
            continue
        if any(value["margin"] < max(0, reference[name]["margin"])
               or value["done"] < reference[name]["done"]
               or value["win"] < reference[name]["win"]
               for name, value in variants.items()):
            continue
        lower_gain = min(value["hourly"]-reference[name]["hourly"] for name, value in variants.items())
        if lower_gain >= min_hourly_gain:
            qualifying.append((lower_gain, -price, variants))
    if not qualifying:
        return fallback
    gain, negative_price, variants = max(qualifying, key=lambda item: item[:2])
    result = describe(-negative_price, "robust_raise", variants)
    result["minimum_hourly_gain"] = gain
    return result
