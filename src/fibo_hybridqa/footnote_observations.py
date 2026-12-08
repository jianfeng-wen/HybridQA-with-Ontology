"""Create monetary observations from explicit footnotes linked to a table row."""
from decimal import Decimal
import re

from .schema_workflow import digest


AMOUNT = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
CREDIT = re.compile(
    r"^\((?P<note>\d+)\)\s+Of the total available lines of credit,\s*"
    rf"(?P<amount>\$\s*{AMOUNT})\s+million were committed as of December 31,\s*(?P<year>\d{{4}})\.?$",
    re.I,
)
TAX = re.compile(
    r"^(?P<note>\d+)\s+Includes\b.*\((?P<charges>[^()]*)\)\s+relating to the combination of "
    r"Vodafone India with Idea Cellular\.?$", re.I,
)
CHARGE = re.compile(rf"(?P<year>\d{{4}})\s*:?\s*(?P<amount>€{AMOUNT})\s+million charge", re.I)


def linked_amounts(locations, observations, dimensions, root):
    """Yield uniquely anchored, period-specific component observations and their relations."""
    locations_by_source = {value["source_id"]: key for key, value in locations.items()}
    for paragraph, location in locations.items():
        if not paragraph.startswith("p"):
            continue
        text = location["text"].strip()
        credit = CREDIT.fullmatch(text)
        tax = TAX.fullmatch(text)
        if credit:
            note, facts = credit["note"], [credit]
            label_pattern = r"Total available lines of credit\s*\(" + note + r"\)"
            label, remainder, symbol = "Committed lines of credit", "Uncommitted lines of credit", "$"
        elif tax:
            note, facts = tax["note"], list(CHARGE.finditer(tax["charges"]))
            label_pattern = r"Deferred tax on overseas earnings\s*" + note
            label = "Vodafone India and Idea Cellular combination charge"
            remainder, symbol = "Deferred tax on overseas earnings excluding combination charge", "€"
        else:
            continue
        if len({fact["year"] for fact in facts}) != len(facts):
            continue
        for fact in facts:
            year = fact["year"]
            matches = []
            for row in observations:
                row_header = row["cell_id"].split("c")[0] + "c0"
                if not re.fullmatch(label_pattern, locations.get(row_header, {}).get("text", "").strip(), re.I):
                    continue
                period, = row["bindings"]["period"]
                unit, = row["bindings"]["unit"]
                period_evidence = " ".join(ref["quote"] for ref in dimensions[period]["evidence"])
                unit_evidence = " ".join(ref["quote"] for ref in dimensions[unit]["evidence"])
                if not re.search(r"\b" + year + r"\b", period_evidence):
                    continue
                if credit and ("December 31" not in period_evidence or not row["raw_value"].lstrip().startswith("$")):
                    continue
                if tax and "€" not in unit_evidence:
                    continue
                if dimensions[unit]["unit_kind"] == "money" and dimensions[unit]["scale"] == 1000000:
                    matches.append((row, row_header))
            if len(matches) != 1:
                continue
            total, row_header = matches[0]
            raw = fact["amount"]
            number = Decimal(raw.removeprefix(symbol).strip().replace(",", ""))
            value = number * 1000000
            if credit and not (0 <= value <= Decimal(total["normalized_value"])):
                continue
            key = f"footnote:{paragraph}:{year}"
            metric = {"id":key,"kind":"metric","label":label,
                      "evidence":[{"source":paragraph,"quote":text}],"unit_kind":None,"scale":None}
            bindings = {**total["bindings"], "metric":[key]}
            obs_id = root + "observation/" + key
            evidence_keys = list(dict.fromkeys([paragraph, row_header] + [
                locations_by_source[e["source_id"]] for e in total["evidence"]
            ]))
            part = {"id":obs_id,"cell_id":key,"source_id":location["source_id"],"source_type":"paragraph",
                    "raw_value":raw,"reported_number":str(number),"normalization_factor":"1000000",
                    "normalized_value":str(value),"currency":total.get("currency"),"bindings":bindings,
                    "text_links":[],"evidence":[{"source_id":locations[k]["source_id"],"quote":locations[k]["text"]}
                                                for k in evidence_keys],"status":"explicit_footnote"}
            rule = {"id":"decomposition:" + digest([total["id"],obs_id])[:20],
                    "result_metric":remainder,"whole":total["id"],"component":obs_id,
                    "evidence":[{"source_id":location["source_id"],"quote":text}]}
            yield metric, part, rule, evidence_keys

