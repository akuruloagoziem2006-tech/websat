from itertools import zip_longest
from db import record_headlines, record_pass, last_analysis_age_hours
from news import run_pass
from pipeline import run_analysis
from verify import verify_due

ANALYSIS_EVERY_HOURS = 23
MAX_HEADLINES = 15

def fly_pass():
    """One orbit: visit every source, downlink what came back, analyze if a day has passed."""
    reports = run_pass()
    result = {"sources": [], "analysis": None, "analysis_error": None, "verified": 0}

    for rep in reports:
        new = record_headlines(rep["items"]) if rep["items"] else 0
        record_pass(rep["source"], rep["status"], len(rep["items"]), new, rep["ms"], rep["note"])
        result["sources"].append({
            "source": rep["source"], "status": rep["status"],
            "seen": len(rep["items"]), "new": new,
        })

    # Interleave sources so every planet contributes to the analysis.
    per_source = [[title for title, _ in rep["items"]] for rep in reports]
    headlines = [t for row in zip_longest(*per_source) for t in row if t][:MAX_HEADLINES]

    if headlines and last_analysis_age_hours() >= ANALYSIS_EVERY_HOURS:
        try:
            analysis_id, _ = run_analysis(headlines)
            result["analysis"] = analysis_id
        except Exception as e:
            result["analysis_error"] = str(e)[:300]

    result["verified"] = verify_due()
    return result
