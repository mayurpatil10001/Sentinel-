"""Plain-text explanation of an AI assessment (build-prompt Phase 5, principle 5). Honest wording only."""
from __future__ import annotations

from app.nirikshak_ai.forecast import DISCLAIMER as FORECAST_DISCLAIMER
from app.nirikshak_ai.network import DISCLAIMER


def explain(a: dict) -> str:
    parts = []
    if a["status"] == "active":
        parts.append(f"Estimated probability an analyst/SEBI would confirm: {a['probability']:.0%} "
                     f"(learned from {a['trained_on_n']} human/SEBI verdicts for this pattern, KB v{a['kb_version']}).")
        if a["top_features"]:
            parts.append("Main factors: " + ", ".join(
                f"{f['name']} ({'+' if f['contribution'] >= 0 else '−'}{abs(f['contribution']):.2f})"
                for f in a["top_features"]) + ".")
    else:
        parts.append(f"AI not yet trained for this pattern ({a['trained_on_n']}/{a['needed']} verdicts, "
                     f"at least {a['min_per_class']} of each outcome); only the rule score applies.")
    if a["similar_cases"]["cases"]:
        parts.append(a["similar_cases"]["reason"] + ".")
    if a.get("weak_probability") is not None:
        parts.append(f"Separate weak-label head (exchange surveillance lists / price-band cuts, not verdicts): "
                     f"{a['weak_probability']:.0%}.")
    if a.get("network_proximity"):
        parts.append(f"Linked through public disclosures to entities in SEBI orders or to a top cluster "
                     f"(network proximity {a['network_proximity']:.2f}). {DISCLAIMER}")
    if a.get("fingerprint_match"):
        parts.append(f"Resembles a past confirmed case (fingerprint match {a['fingerprint_match']:.2f}). {DISCLAIMER}")
    if a.get("forecast_prior"):
        parts.append(f"Ranks higher than {a['forecast_prior']:.0%} of stocks in the risk forecast. {FORECAST_DISCLAIMER}")
    if a.get("trained_on_demo"):
        parts.append("Trained on synthetic/demo verdicts.")
    if a.get("drift"):
        parts.append("Warning: drift detected recently for this pattern; the model is re-adapting.")
    parts.append("Not a legal determination.")
    return " ".join(parts)
