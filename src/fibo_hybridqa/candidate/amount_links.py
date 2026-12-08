"""Link report revenue amounts only after source-backed semantic and numeric checks."""
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
import re

from ..table_interpretation import compact
from .arithmetic import CELL, YEAR, _source_value
from .comparison_rows import words

YEAR_IN_LABEL = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")

REVENUE = re.compile(r"(?:total\s+)?revenues?", re.I)
REVENUE_SHARE = re.compile(r"(?:%|percentage)\s+of\s+(?:total\s+)?revenues?", re.I)
TABLE_CONTEXT = re.compile(r"\b(?:table|below)\b.{0,120}\brevenues? by line of business\b.{0,180}\byears ended\b", re.I)
CURRENCY = re.compile(r"(?<![A-Za-z])(?P<currency>RMB|CNY|US\$|USD|GBP|£|EUR|€|\$)\s*(?=\d|\b)", re.I)
STATED = re.compile(
    r"^(?P<metric>(?:total\s+)?revenues?)\s+(?:from\s+(?P<category>.+?)\s+)?"
    r"(?:was|were|amounted to|(?:increased|decreased|grew)\b[^;:]{0,85}?\bto)\s+"
    r"(?P<currency>RMB|CNY|US\$|USD|GBP|£|EUR|€|\$)\s*"
    r"(?P<number>(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s+"
    r"(?P<scale>thousand|million|billion)\b", re.I,
)
ALIASES = {"RMB": "CNY", "US$": "USD", "£": "GBP", "€": "EUR", "$": "unspecified_dollar"}
SCALE = {"thousand": 1000, "million": 1000000, "billion": 1000000000}
QUARTER = re.compile(r"\b(first|second|third|fourth) quarter of ((?:19|20)\d{2})\b", re.I)
MONTH = re.compile(r"\b(march|june|september|december)\b", re.I)
QUARTER_BY_MONTH = {"march": "first", "june": "second", "september": "third", "december": "fourth"}
DATE_MONTH = "January|February|March|April|May|June|July|August|September|October|November|December"
DATE_WORDS = re.compile(rf"\b(\d{{1,2}}) ({DATE_MONTH})\b|\b({DATE_MONTH}) (\d{{1,2}})\b", re.I)


def _closing_date(text):
    dates = set()
    for match in DATE_WORDS.finditer(text):
        day, month = (match[1], match[2]) if match[1] else (match[4], match[3])
        try:
            dates.add(datetime.strptime(f"{month} {day} 2000", "%B %d %Y").strftime("%m-%d"))
        except ValueError:
            continue
    return next(iter(dates)) if len(dates) == 1 else None


TIME_TAIL = re.compile(
    r"(?:\s+(?:in (?:fiscal )?\d{4}|for the (?:year ended (?:[A-Za-z]+ \d{1,2},? |\d{1,2} [A-Za-z]+ )\d{4}"
    r"|(?:first|second|third|fourth) quarter of \d{4})))?"
    r"(?:\s+on a (?:year-on-year|quarter-on-quarter) basis)?\s*[.!?]?", re.I,
)
PARTIAL = re.compile(r"\b(?:excluding|includes?|only|portion|subset|constant.currency|pro forma)\b", re.I)


def _statements(source):
    result = []
    for i, paragraph in enumerate(source["paragraphs"]):
        for quote in re.split(r"(?<=[.!?])\s+(?=[A-Z(])", paragraph["text"].strip()):
            match = STATED.match(quote)
            if not match or PARTIAL.search(quote) or not TIME_TAIL.fullmatch(quote[match.end():]):
                continue
            value = Decimal(match["number"].replace(",", ""))
            factor = SCALE[match["scale"].casefold()]
            years = set(YEAR.findall(quote))
            quarter = QUARTER.search(quote)
            result.append({"paragraph": f"p{i}", "quote": quote, "position": i,
                           "category": match["category"], "year": next(iter(years)) if len(years) == 1 else None,
                           "quarter": quarter[1].casefold() if quarter and len(years) == 1 else None,
                           "annual_end": _closing_date(quote) if "year ended" in quote.casefold() else None,
                           "amount": value * factor, "quantum": Decimal(factor).scaleb(value.as_tuple().exponent),
                           "currency": _currency(match["currency"])})
    # A table introduction names all reporting years. The preceding total disclosure establishes the
    # current year only for explicitly year-on-year segment statements that follow that introduction.
    anchors = []
    for item in result:
        p = source["paragraphs"][item["position"]]["text"]
        if (not item["category"] and item["year"] and not item["quarter"] and TABLE_CONTEXT.search(p)
                and re.search(r"\byear ended\b", item["quote"], re.I)):
            anchors.append(item)
    for item in result:
        if (item["year"] is None and item["category"] and len(anchors) == 1
                and item["position"] > anchors[0]["position"] and re.search(r"\byear.on.year\b", item["quote"], re.I)
                and not YEAR.search(item["quote"])):
            item["year"] = anchors[0]["year"]
            item["period_context"] = anchors[0]["paragraph"]
            item["annual_end"] = anchors[0]["annual_end"]
    return result


def _currency(token):
    return ALIASES.get(token.upper(), token.upper())


def _currency_of(row, unit):
    if row.get("currency"):
        return row["currency"]
    values = {_currency(m["currency"]) for ev in unit["evidence"] for m in CURRENCY.finditer(ev["quote"])}
    return next(iter(values)) if len(values) == 1 else None


def _category_matches(label, statement):
    title = words(label)
    if statement is None:
        return REVENUE.fullmatch(label.strip()) is not None
    named = words(statement)
    if named[:1] == ("our",):
        named = named[1:]
    return bool(title and (title == named or (named[-1:] == ("business",) and title == named[:-1])))


def _period_of(period, source, col):
    label = period["label"] + " " + " ".join(ev["quote"] for ev in period.get("evidence", []))
    years = set(YEAR_IN_LABEL.findall(label))
    if len(years) != 1:
        return None, None, None
    if re.search(r"\b(?:six|nine) months\b|六个月|九个月", label, re.I):
        return None, None, None
    months = set(m[1].casefold() for m in MONTH.finditer(label))
    quarter_header = any(re.search(r"\bthree months ended\b", c["raw_text"], re.I) for c in source["table"]["cells"]
                         if c["row"] < 4 and c["column"] <= col)
    calendar_quarter = QUARTER_BY_MONTH[next(iter(months))] if quarter_header and len(months) == 1 else None
    if quarter_header and calendar_quarter is None:
        return None, None, None
    return next(iter(years)), calendar_quarter, _closing_date(label) if not calendar_quarter else None


def with_amount_links(graph, source):
    """Bind direct exact/rounded amounts, and remove proven amount/share mismatches."""
    if graph["context_id"] != source["context_id"]:
        raise ValueError("Amount link source belongs to a different context")
    statements = [s for s in _statements(source) if s["year"]]
    if not statements:
        return graph, []
    loc, _ = compact(source)
    dimensions = {d["id"]: d for d in graph["dimensions"]}
    revised, events = [], []
    for row in graph["observations"]:
        p = CELL.fullmatch(row["cell_id"])
        if not p or row.get("source_type") != "table_cell":
            revised.append(row)
            continue
        metric = [dimensions[k]["label"] for k in row["bindings"]["metric"]]
        years = [dimensions[k] for k in row["bindings"]["period"]]
        unit = [dimensions[k] for k in row["bindings"]["unit"]]
        raw_label = loc.get(f"r{p[1]}c0", {}).get("text", "")
        amount_metric = len(metric) == 1 and REVENUE.fullmatch(metric[0])
        share_metric = len(metric) == 1 and REVENUE_SHARE.fullmatch(metric[0])
        if len(years) != 1 or len(unit) != 1 or not (amount_metric or share_metric):
            revised.append(row)
            continue
        period, quarter, annual_end = _period_of(years[0], source, int(p[2]))
        relevant = [s for s in statements if _category_matches(raw_label, s["category"])]
        links = list(row.get("text_links", []))
        # Remove only a specific old description whose source sentence reports a different measurement or period.
        invalid = {(s["paragraph"], s["quote"]) for s in relevant
                   if share_metric or (period and ((period, quarter) != (s["year"], s["quarter"])))}
        retained = [link for link in links if link["relation"] != "description" or
                    not any(link["evidence"]["source"] == sid and link["evidence"]["quote"].strip() in quote
                            for sid, quote in invalid)]
        for link in links:
            if link not in retained:
                events.append({"cell": row["cell_id"], "paragraph": link["evidence"]["source"],
                               "kind": "removed_measurement_or_period_mismatch", "previous": link})
        verified = []
        if (amount_metric and unit[0]["unit_kind"] == "money" and not row["bindings"]["scope"]
                and not row.get("scope_qualifiers") and _source_value(row, loc[row["cell_id"]])):
            value = Decimal(row["normalized_value"])
            currency = _currency_of(row, unit[0])
            for s in relevant:
                if ((period, quarter) != (s["year"], s["quarter"]) or not currency or currency != s["currency"]
                        or (s["annual_end"] and s["annual_end"] != annual_end)):
                    continue
                rounded = (value / s["quantum"]).quantize(Decimal(1), rounding=ROUND_HALF_UP) * s["quantum"]
                if value == s["amount"] or rounded == s["amount"]:
                    verified.append((s, "exact" if value == s["amount"] else "rounded"))
        if verified:
            evidence = list(row["evidence"])
            used = set()
            for s, kind in verified:
                key = s["paragraph"]
                if key in used or loc[key]["text"].count(s["quote"]) != 1:
                    continue
                used.add(key)
                proof = {"match": kind, "table_value": row["normalized_value"], "reported_text_value": str(s["amount"]),
                         "rounding_quantum": str(s["quantum"]), "currency": s["currency"], "year": s["year"],
                         "quarter": s["quarter"], "annual_end": s["annual_end"],
                         "period_context": s.get("period_context")}
                link = {"relation": "description", "applicability": "direct", "cell_ids": [row["cell_id"]],
                        "evidence": {"source": key, "quote": s["quote"]}, "amount_alignment": proof,
                        "reason": "Source states the revenue amount for the verified category and reporting period."}
                retained = [old for old in retained if not (old["relation"] == "description" and old["evidence"]["source"] == key)]
                retained.append(link)
                for location in [key, *([s["period_context"]] if s.get("period_context") else [])]:
                    item = {"source_id": loc[location]["source_id"], "quote": loc[location]["text"]}
                    if item not in evidence:
                        evidence.append(item)
                events.append({"cell": row["cell_id"], "paragraph": key, "kind": f"direct_{kind}", "link": link})
            row = {**row, "evidence": evidence}
        revised.append({**row, "text_links": retained} if retained != links else row)
    return ({**graph, "observations": revised}, events) if events else (graph, [])

