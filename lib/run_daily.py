import traceback
from db import init_schema
from mission import fly_pass
from notify import send

if __name__ == "__main__":
    try:
        init_schema()
        result = fly_pass()
        print(result, flush=True)
        sources = result["sources"]
        if sources and all(s["status"] == "failed" for s in sources):
            send("WebSat pass failed: no source responded.")
        if result.get("analysis_error"):
            send(f"WebSat analysis failed: {result['analysis_error']}")
    except Exception as e:
        detail = "".join(traceback.format_exception_only(type(e), e)).strip()
        send(f"WebSat pass FAILED: {detail}")
        raise
