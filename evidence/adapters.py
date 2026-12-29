"""Read only selected fields from the two pinned, synthetic public formats."""
import re
from . import SCHEMA, check, decode, digest, require

PLATFORM = "853a5aa89ee1ec7a584b732df5f265afa57d3776"
COURSE = "2438f620688096ee38a12a091f91b208d15a72a7"


AXES = ("L", "T", "R", "I", "AR")
STATUSES = {"UNKNOWN", "NO_EXTREME", "LIQUIDITY_STRESS", "EASE",
            "DIVERGENT", "SEPARATE", "STRONG_UP", "STRONG_DOWN",
            "LOW", "MID", "HIGH"}


def adapt(source, raw, run, event, observed, provenance="operator_asserted"):
    require(provenance in ("operator_asserted", "bundled_synthetic"))
    # An ordinary JSON import is never authenticated by this local adapter.
    obj = decode(raw)
    require(source in ("market", "course") and obj["mode"] == "SYNTHETIC_ONLY")
    course = source == "course"
    d = obj["evidence" if course else "differences"]
    require(d["not_advice"] is True and d["observed_risk_exposure_change"] == "DISABLED"
            and d["observed_cost_proxy_change_or_unknown"] == "UNKNOWN")
    check(d["same_input_sha"], SCHEMA["properties"]["source_sha256"])
    before, after = d["before_axes"], d["after_axes"]
    require(type(before) is list and type(after) is list and 0 < len(before) == len(after))
    changes, seen = 0, set()
    for a, b in zip(before, after):
        require(a["id"] == b["id"] and a["id"] in AXES and a["id"] not in seen
                and all(type(row["status"]) is str and row["status"] in STATUSES for row in (a,b)))
        seen.add(a["id"])
        changes += a["status"] != b["status"]
    comparison = {k: d[k] for k in ("old_profile_sha", "new_profile_sha", "registry_hash", "snapshots")}
    comparison.update(platform_commit=PLATFORM, replay="unperformed")
    fields = dict(schema_version=1, run_id=run, event_id=event, observed_at=observed,
                  producer="Quant_Tutorial" if course else "MarketExpert",
                  task="Course replay" if course else "MarketExpert profile comparison",
                  kind="synthetic", commit=COURSE if course else PLATFORM,
                  environment="unknown", data_version=d["same_input_sha"],
                  source_sha256=digest(raw), source_provenance=provenance,
                  comparison=comparison, status="completed",
                  conclusion=f"{changes} axis status change(s) on the same synthetic input.",
                  counterexample="No independent sample or evidence of future returns.")
    if course:
        r = obj["replay"]
        require(obj["execution_allowed"] is False and obj["not_investment_advice"] is True
                and obj["actual_cost"] == obj["future_return_label"] == "UNKNOWN"
                and obj["risk_overlay"] == "DISABLED" and r["performed"] is True
                and r["independent_sample"] is False and type(r["equal"]) is bool)
        env = obj["environment"]
        versions = [env["python"], env["dependencies"]["numpy"], env["dependencies"]["scikit-learn"]]
        require(all(re.fullmatch(r"UNKNOWN|[0-9]{1,4}(?:\.[0-9]{1,4}){1,3}", v) for v in versions))
        fields["environment"] = "Python {} numpy {} scikit-learn {}".format(*versions)
        comparison["replay"] = "equal" if r["equal"] else "different"
        if not r["equal"]:
            fields.update(status="failed", failure_reason="Synthetic replay mismatch.")
    check(comparison, SCHEMA["properties"]["comparison"])
    return fields
