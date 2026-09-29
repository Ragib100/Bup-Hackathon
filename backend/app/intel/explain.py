"""Human-readable explanation. MVP: deterministic template. (SA-05 adds the Claude API with
this template as the fallback.)"""

from app.intel.greedy import RecommendationIn
from app.schemas import Alert
from app.sim.models import Snapshot


def explain(rec: RecommendationIn, snap: Snapshot) -> tuple[str, str]:
    st, dp = snap.station(rec.station_id), snap.depot(rec.depot_id)
    inv = st.inventory.get(rec.fuel, 0.0) if st else 0.0
    before, after = rec.impact["risk_before"] or 0.0, rec.impact["risk_after"] or 0.0
    hours = rec.impact["hours_before"]
    when = f"in about {hours:.1f} hours" if hours is not None else "within the forecast window"
    text = (
        f"{st.name if st else rec.station_id} may run out of {rec.fuel.lower()} {when} "
        f"(now {inv:,.0f} L). Sending {rec.quantity:,.0f} L from {dp.name if dp else rec.depot_id} "
        f"({rec.transit_ticks} ticks in transit) lowers stockout risk from {before:.0%} to {after:.0%}. "
        f"Quantity is limited by {rec.binding}."
    )
    return text, "template"


SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}


def summarize_incident(alerts: list[Alert], snap: Snapshot | None) -> tuple[str, str]:
    """Operator-level summary of the active alerts. Template now; SA-05 adds the LLM (cached, off the tick path)."""
    if not alerts:
        return "All clear: no active alerts.", "template"
    by_type: dict[str, int] = {}
    for a in alerts:
        by_type[a.type] = by_type.get(a.type, 0) + 1
    worst = sorted(alerts, key=lambda a: (SEVERITY_ORDER.get(a.severity, 9), a.id))[:3]
    crit = sum(a.severity == "critical" for a in alerts)
    counts = ", ".join(f"{n} {t.replace('_', ' ')}" for t, n in sorted(by_type.items(), key=lambda x: -x[1]))
    tick = f" at tick {snap.tick}" if snap else ""
    text = (f"{len(alerts)} active alerts{tick} ({crit} critical): {counts}. "
            f"Most urgent: " + "; ".join(a.message for a in worst) + ".")
    return text, "template"
