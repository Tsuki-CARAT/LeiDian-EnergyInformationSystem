"""Check tool observations before exposing them to the graph, chat or report consumers."""

import json
import re
from datetime import timedelta

from jsonschema import Draft202012Validator

from agent import local_forecasts
from agent.data_provider import DataError, align, data_source, parse_time
from agent.forecast import validity
from agent.lightning import aggregate
from agent.measures import MOCK_PRIORITIES, library, select_measures
from agent.summaries import RENDERERS, caveats, report_markdown, verdict

PREDICTIONS = {"query_grid_probability", "assess_line_risk", "rank_risk_lines", "build_report"}
FIELD_KEYS = (
    "is_mock",
    "frame_time",
    "product",
    "head",
    "valid_start",
    "valid_end",
    "model_version",
)
EXPORT_KEYS = (
    "frame_sha256",
    "sidecar_sha256",
    "threshold",
    "threshold_source",
    "calibration_version",
    "calibration_source",
    "stage",
    "data_version",
)


def field_key(data):
    """Only predictions share this key. Observation versions are independent."""
    keys = FIELD_KEYS if data.get("is_mock") else FIELD_KEYS + EXPORT_KEYS
    return tuple(data.get(key) for key in keys)


def matches_request(name, args, data):
    if name != "search_measures" and data.get("is_mock") is not (data_source() == "mock"):
        return False
    if name in {"assess_line_risk", "query_lightning", "query_grid_probability", "build_report"}:
        if data.get("line_id") != args.get("line_id"):
            return False
    if name == "get_data_capabilities":
        heads = data.get("synthetic_heads", {})
        return (
            isinstance(data.get("available_tools"), list)
            and isinstance(data.get("line_ids"), list)
            and all(isinstance(line, str) for line in data["line_ids"])
            and isinstance(heads, dict)
            and all(type(n) is int for n in heads.values())
        )
    if name not in PREDICTIONS:
        return True
    if data.get("frame_time") != align(parse_time(args["time"])).isoformat():
        return False
    if name == "assess_line_risk" and data["verdict"] != verdict(data):
        return False
    if name == "rank_risk_lines" and any(
        row.get("verdict") != verdict(row) for row in data["rank"]
    ):
        return False
    if name == "query_grid_probability":
        cells = data["top_cells"]
        if (
            data.get("cell_id") != args.get("cell_id")
            or not cells
            or not all(isinstance(c, dict) for c in cells)
        ):
            return False
        if args.get("cell_id") is not None and [c.get("cell_id") for c in cells] != [
            args["cell_id"]
        ]:
            return False
    if forecast := args.get("forecast"):
        expected = {**forecast, **validity(args["time"], **forecast)}
        return (
            type(data.get("head")) is int
            and isinstance(data.get("model_version"), str)
            and bool(data["model_version"].strip())
            and all(data.get(k) == v for k, v in expected.items())
        )
    # The legacy shared frame has no head or validity metadata.
    return data.get("product") == "1h_24" and all(
        data.get(k) is None for k in ("head", "valid_start", "valid_end", "model_version")
    )


def valid_report(args, result, schemas):
    """Check the report's own citations, including the requested line if present."""
    report = result["data"]
    markdown = report["markdown"]
    lookback = args["lookback_minutes"]
    if (
        markdown != result["summary"]
        or report.get("lookback_minutes") != lookback
        or report.get("top_n") != args.get("top_n", 3)
    ):
        return False
    frame = align(parse_time(args["time"]))
    forecast = dict(time=args["time"], forecast=args.get("forecast"))
    required = {
        "query_grid_probability": dict(forecast, line_id=None, cell_id=None),
        "rank_risk_lines": dict(
            forecast, top_n=20 if args.get("line_id") else args.get("top_n", 3)
        ),
        "query_lightning": dict(
            start_time=(frame - timedelta(minutes=lookback)).isoformat(),
            end_time=frame.isoformat(),
            line_id=None,
            top_n=5,
        ),
    }
    if args.get("line_id"):
        required["assess_line_risk"] = dict(forecast, line_id=args["line_id"])
        for tool in ("query_grid_probability", "query_lightning"):
            required[tool + "_line"] = dict(required[tool], line_id=args["line_id"])
    try:
        library()
        measures = iter(MOCK_PRIORITIES if report["is_mock"] else [True])
    except DataError:
        measures = iter(())
    focus = None
    ids = set()
    sources = set()
    body, _, mapping = markdown.partition("## 五、说明")
    for item in report["evidence"]:
        if not isinstance(item, dict):
            return False
        key, name = item.get("id"), item.get("tool")
        if not isinstance(key, str) or not re.fullmatch(r"E[1-9]\d*", key) or key in ids:
            return False
        ids.add(key)
        scope = name
        if name in ("query_grid_probability", "query_lightning") and item.get("query", {}).get(
            "line_id"
        ):
            scope += "_line"
        if name == "assess_line_risk":
            focus = item["data"]
        if name == "rank_risk_lines" and not args.get("line_id"):
            focus = item["data"]["rank"][0]
        if name == "search_measures":
            selection = next(measures, None)
            if selection is None or not focus:
                return False
            expected = (
                dict(
                    risk_level=selection,
                    query=None,
                    top_k=1,
                    line_id=None,
                    as_of=None,
                    forecast=None,
                )
                if report["is_mock"]
                else dict(
                    risk_level=focus["risk_level"],
                    query=None,
                    top_k=3,
                    line_id=focus["line_id"],
                    as_of=frame.isoformat(),
                    forecast=args.get("forecast"),lookback_minutes=lookback,
                )
            )
        elif scope in required:
            expected = required.pop(scope)
        else:
            return False
        if not valid_result(name, expected, item, schemas):
            return False
        if name in PREDICTIONS and field_key(item["data"]) != field_key(report):
            return False
        sources.update(item["sources"])
        if f"[{key}] {name} → {', '.join(item['sources'])}" not in mapping:
            return False
        if name == "rank_risk_lines":
            rows = item["data"]["rank"]
            if not rows or rows[0] != report["top_line"]:
                return False
        if name == "assess_line_risk":
            if f"{item['data']['verdict']} [{key}]" not in body:
                return False
        elif name == "search_measures":
            if f"[{key}] {item['summary']}" not in body:
                return False
        elif f"{item['summary']} [{key}]" not in body:
            return False
    from agent.warning_report import fingerprint, make_report

    if required:
        return False
    view = make_report(report, report["evidence"])
    return (
        report.get("report_id") == fingerprint(view)
        and report.get("references") == view["refs"]
        and report.get("citations") == view["citations"]
        and next(measures, None) is None
        and sources == set(result["sources"])
        and markdown == report_markdown(report, report["evidence"])
        and ids == set(re.findall(r"\[(E\d+)\]", body))
        and ids == set(re.findall(r"\[(E\d+)\]", markdown))
    )


def valid_measures(result):
    query = result["query"]
    data, summary, sources = select_measures(**query)
    return (
        all(type(row.get("priority")) is int for row in result["data"]["items"])
        and result["data"] == data
        and result["summary"] == summary
        and result["sources"] == sources
    )


def matches_source(name, args, result):
    if name == "query_lightning":
        # Re-read by the caller's scope, never by fields echoed in the evidence.
        data, sources = aggregate(**args)
        # Python equality treats True as 1, even inside nested frame/hotspot rows.
        return result["sources"] == sources and json.dumps(
            result["data"], sort_keys=True, allow_nan=False
        ) == json.dumps(data, sort_keys=True, allow_nan=False)

    # A report is a verified composition of local tool evidence. Its own
    # envelope is checked by valid_report below, so it has no separate export
    # lookup to compare against.
    if name == "build_report" or name not in PREDICTIONS or data_source() != "local":
        return True
    data, summary, sources = local_forecasts.result(name, args)
    return result["data"] == data and result["summary"] == summary and result["sources"] == sources


def valid_result(name, args, result, schemas):
    """Validate the envelope and data independently of the echoed arguments."""
    return (
        isinstance(result, dict)
        and result.get("ok") is True
        and result.get("tool") == name
        and isinstance(result.get("summary"), str)
        and bool(result["summary"])
        and isinstance(result.get("sources"), list)
        and bool(result["sources"])
        and all(isinstance(v, str) and v for v in result["sources"])
        and isinstance(result.get("query"), dict)
        and all(k in result["query"] and result["query"][k] == v for k, v in args.items())
        and Draft202012Validator(schemas[name]["output"]).is_valid(result.get("data"))
        and matches_request(name, args, result["data"])
        and matches_source(name, args, result)
        and result.get("caveats") == caveats(name, result["data"])
        and (name not in RENDERERS or RENDERERS[name](result["data"]) == result["summary"])
        and (name != "search_measures" or valid_measures(result))
        and (name != "build_report" or valid_report(args, result, schemas))
    )
