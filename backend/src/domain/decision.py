"""Handoff criterion for 温室补光光照分箱."""


RULE = {"metric": 'min_bin_share', "operator": '>=', "threshold": 0.05,
        "success_action": 'apply_trial_bands', "fallback_action": 'extend_sunlight_sampling'}


def handoff(result):
    value = result["metrics"][RULE["metric"]]
    eligible = value >= RULE["threshold"]
    return {
        **RULE, "observed": value, "eligible": eligible,
        "action": RULE["success_action"] if eligible else RULE["fallback_action"],
        "review_ids": [row["id"] for row in result["records"] if row["review"]],
    }
