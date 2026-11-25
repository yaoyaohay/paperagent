"""Per-paper fact layer: datasets, train protocol, main vs ablation metrics.

Solidifies numbers before compare so reports do not mix abstract OA with
ablation OA (a real failure mode observed in light eval).
"""

from __future__ import annotations

import re
from typing import Any

from app.services.paper_profile import extract_datasets

# "OAs of 98.98%, 99.30%, and 95.65% on ... datasets of A, B, and C"
# also "accuracies of 96.11%, 98.03%, 97.06%, 95.34%, and 82.35% respectively"
_OA_LIST = re.compile(
    r"(?P<label>overall\s+accurac(?:y|ies)\s*\(OAs?\)|accuracies|OAs?)\s+"
    r"(?:of|reach|are|were)\s*"
    # allow "98.98%, 99.30%, and 95.65%"
    r"(?P<nums>\d{1,2}\.\d{1,2}\s*%?(?:\s*,\s*(?:and\s+)?\d{1,2}\.\d{1,2}\s*%?)+)"
    r"(?:\s*respectively)?",
    re.I,
)

# "on the PaviaU dataset ... 98.50%" / "PaviaU ... OA 98.50%"
_DATASET_LOCAL_OA = re.compile(
    r"(?:on\s+(?:the\s+)?)?(?P<ds>Pavia\s+University|PaviaU|Paviau|Salinas(?:\s+Valley)?"
    r"|Hong\s*Hu|Indian\s+Pines|Kennedy\s+Space(?:\s+Center)?|Houston(?:2018)?"
    r"|Han\s*Chuan|Long\s*Kou|\bPU\b|\bIP\b|\bKSC\b)"
    r"(?:\s+dataset)?[^%]{0,160}?(?:OA(?:\s*[=:])?\s*)?(?P<val>\d{2}\.\d{2})\s*%",
    re.I,
)

# "obtaining 96.11% OA ... Indian Pines" (number before OA, dataset nearby)
_NUM_OA_NEAR_DS = re.compile(
    r"(?P<val>\d{2}\.\d{2})\s*%\s*OA.{0,100}?(?P<ds>Indian\s+Pines|Pavia\s+University|"
    r"PaviaU|Salinas|Hong\s*Hu|Kennedy\s+Space|Houston|Han\s*Chuan|Long\s*Kou)",
    re.I,
)

_TRAIN_PER_CLASS = re.compile(
    r"(\d{1,3})\s+labeled\s+samples?\s+(?:from\s+each\s+class|per\s+class)",
    re.I,
)

_ABLATION_HINT = re.compile(
    r"ablation|incorporat|after\s+adding|without\s+|w/\s*o|"
    r"baseline|消融|移除|加入|module\s+ablation",
    re.I,
)

_OTHER_METHOD_HINT = re.compile(
    r"\b(?:cnn\s+deep|DualPath|HyperspectralMamba|MambaHSI|ATN|WaveMamba|"
    r"second-best|compared\s+to|among\s+traditional)\b",
    re.I,
)

_PCT_RE = re.compile(r"\b(\d{1,2}\.\d{1,2})\s*%")

# Markers that mean "this number came from the fact bank, not free LLM recall"
_FACT_MARK_RE = re.compile(
    r"〔fact〕|\[Fact Bank\]|Fact Bank|〔fact\b",
    re.I,
)


def is_fact_marked(text: str) -> bool:
    return bool(text and _FACT_MARK_RE.search(text))


def fact_bank_oa_values(paper_facts: dict[str, dict[str, Any]]) -> set[float]:
    """All main + ablation OA values known to the fact layer."""
    known: set[float] = set()
    for facts in (paper_facts or {}).values():
        for role in ("main", "ablation"):
            known |= _role_values(facts, role)
    return known


def sentence_oas_covered_by_facts(text: str, paper_facts: dict[str, dict[str, Any]]) -> bool:
    """True when every OA-like xx.xx% in text is in the fact bank (no free numbers)."""
    if not text or not paper_facts:
        return False
    nums = {float(x) for x in _PCT_RE.findall(text)}
    if not nums:
        return False
    known = fact_bank_oa_values(paper_facts)
    if not known:
        return False
    return nums <= known

_DS_ALIAS = {
    "pavia university": "PaviaU",
    "paviau": "PaviaU",
    "pu": "PaviaU",
    "salinas": "Salinas",
    "salinas valley": "Salinas",
    "honghu": "HongHu",
    "hong hu": "HongHu",
    "hh": "HongHu",
    "indian pines": "IP",
    "ip": "IP",
    "kennedy space": "KSC",
    "kennedy space center": "KSC",
    "ksc": "KSC",
    "houston": "Houston",
    "houston2018": "Houston",
    "hanchuan": "HanChuan",
    "han chuan": "HanChuan",
    "longkou": "LongKou",
    "long kou": "LongKou",
}


def extract_paper_facts(text: str, *, datasets: list[str] | None = None) -> dict[str, Any]:
    """Heuristic fact bank from full paper text."""
    ds = list(datasets or extract_datasets(text))
    if re.search(r"Han\s*Chuan", text, re.I) and "HanChuan" not in ds:
        ds.append("HanChuan")
    if re.search(r"Long\s*Kou", text, re.I) and "LongKou" not in ds:
        ds.append("LongKou")

    results: list[dict[str, Any]] = []

    for m in _OA_LIST.finditer(text):
        nums = [float(x) for x in re.findall(r"\d{1,2}\.\d{1,2}", m.group("nums"))]
        if len(nums) < 2:
            continue
        # Drop implausible OA-like values (e.g. page noise); keep Houston-ish lows ≥40
        if any(n < 40 or n > 100 for n in nums):
            continue
        # Narrow window for role — later "incorporating…" must not poison abstract OA.
        role_window = text[max(0, m.start() - 80) : m.end() + 40]
        label = m.group("label").lower()
        if _OTHER_METHOD_HINT.search(role_window) and "overall" not in label:
            role = "other"
        elif _ABLATION_HINT.search(role_window):
            role = "ablation"
        elif "overall" in label:
            role = "main"
        elif not any(r.get("role") == "main" for r in results):
            role = "main"
        else:
            role = "other"

        values = _nums_to_dataset_values(
            nums,
            text,
            ds,
            anchor=m.start() + (m.end() - m.start()) // 2,
        )
        if not values:
            continue
        if any(_same_values(values, r.get("values") or []) for r in results):
            continue
        results.append(
            {
                "role": role,
                "metric": "OA",
                "values": values,
                "evidence": _clip(m.group(0) + " " + text[m.end() : m.end() + 80]),
            }
        )

    # Promote first non-other list to main if none
    if results and not any(r.get("role") == "main" for r in results):
        for r in results:
            if r.get("role") != "ablation":
                r["role"] = "main"
                break

    # Per-dataset local OA (helps HSCov-style prose) when main missing or incomplete
    local_vals = _extract_local_dataset_oa(text, ds)
    main = next((r for r in results if r.get("role") == "main"), None)
    if local_vals:
        if main is None:
            results.insert(
                0,
                {
                    "role": "main",
                    "metric": "OA",
                    "values": local_vals,
                    "evidence": "per-dataset OA mentions",
                },
            )
        else:
            have = {v.get("dataset") for v in main.get("values") or []}
            merged = list(main.get("values") or [])
            for v in local_vals:
                if v["dataset"] not in have:
                    merged.append(v)
            main["values"] = merged

    train: dict[str, Any] = {}
    tm = _TRAIN_PER_CLASS.search(text)
    if tm:
        train = {
            "samples_per_class": int(tm.group(1)),
            "evidence": _clip(tm.group(0)),
        }

    params: dict[str, Any] = {}
    pm = re.search(r"\b(\d+(?:\.\d+)?)\s*M\s+parameters\b", text, re.I)
    if pm:
        params = {"params_m": float(pm.group(1)), "evidence": _clip(pm.group(0))}

    # Ensure only one main block
    mains = [r for r in results if r.get("role") == "main"]
    if len(mains) > 1:
        keep = mains[0]
        results = [keep] + [r for r in results if r.get("role") != "main"]

    return {
        "schema_version": "1.0",
        "datasets": ds,
        "train_protocol": train,
        "results": results,
        "params": params,
    }


def format_facts_block(
    paper_facts: dict[str, dict[str, Any]],
    *,
    short_name_fn=None,
) -> str:
    """Prompt section: canonical facts the model must not contradict."""
    if not paper_facts:
        return ""
    lines = [
        "CANONICAL FACT BANK (authoritative; do NOT mix main OA with ablation OA):",
        "Use these numbers for 数据集 / 实验结果 cells. Label ablation explicitly if used.",
    ]
    for filename, facts in paper_facts.items():
        if not facts:
            continue
        name = short_name_fn(filename) if short_name_fn else filename
        lines.append(f"### {name} (`{filename}`)")
        ds = facts.get("datasets") or []
        if ds:
            lines.append(f"- datasets: {', '.join(ds)}")
        train = facts.get("train_protocol") or {}
        if train.get("samples_per_class"):
            lines.append(f"- train: {train['samples_per_class']} labeled samples / class")
        params = facts.get("params") or {}
        if params.get("params_m") is not None:
            lines.append(f"- params: {params['params_m']}M")
        for block in facts.get("results") or []:
            role = block.get("role") or "other"
            metric = block.get("metric") or "OA"
            parts = [
                f"{v.get('dataset')} {v.get('value')}{v.get('unit') or '%'}"
                for v in block.get("values") or []
            ]
            if parts:
                lines.append(f"- {role} {metric}: " + "; ".join(parts))
    return "\n".join(lines)


def apply_facts_to_report(report: Any, paper_facts: dict[str, dict[str, Any]]) -> Any:
    """Overwrite dataset/results table cells from fact bank (deterministic)."""
    from dataclasses import replace

    if not paper_facts:
        return report

    table = {k: dict(v) for k, v in (report.table or {}).items()}
    detail = {
        k: dict(v) if isinstance(v, dict) else v for k, v in (report.detail or {}).items()
    }

    ds_dim = _match_dim_key(table, "dataset")
    res_dim = _match_dim_key(table, "results")

    for filename, facts in paper_facts.items():
        ds_cell = _format_dataset_cell(facts)
        res_cell = _format_results_cell(facts)
        for dim, cell in ((ds_dim, ds_cell), (res_dim, res_cell)):
            if not dim or not cell or dim not in table:
                continue
            for key in list(table[dim].keys()):
                if _names_match(key, filename):
                    table[dim][key] = cell
        if ds_dim and ds_dim in detail and isinstance(detail[ds_dim], dict) and ds_cell:
            for key in list(detail[ds_dim].keys()):
                if _names_match(key, filename):
                    detail[ds_dim][key] = ds_cell
        if res_dim and res_dim in detail and isinstance(detail[res_dim], dict) and res_cell:
            for key in list(detail[res_dim].keys()):
                if _names_match(key, filename):
                    detail[res_dim][key] = res_cell

    return replace(report, table=table, detail=detail)


def _match_dim_key(table: dict[str, Any], kind: str) -> str | None:
    """Map logical kind → actual table key (titles vary: 数据集 vs 数据与任务（Dataset）)."""
    prefer: list[str] = []
    for k in table:
        kl = str(k).lower()
        if kind == "dataset":
            if "dataset" in kl or "数据" in str(k):
                prefer.append(k)
        elif kind == "results":
            if "result" in kl or "实验" in str(k) or "表现" in str(k):
                prefer.append(k)
    if not prefer:
        return None
    # Prefer exact legacy short titles when present
    legacy = {"dataset": ("数据集",), "results": ("实验结果",)}[kind]
    for name in legacy:
        if name in prefer:
            return name
    return prefer[0]


def fact_conflict_issues(
    report: Any,
    paper_facts: dict[str, dict[str, Any]],
) -> list[dict[str, str]]:
    """Return issue dicts when report mixes unlabeled ablation OA as if main."""
    issues: list[dict[str, str]] = []
    if not paper_facts:
        return issues

    texts = _report_texts(report)
    for filename, facts in paper_facts.items():
        main_vals = _role_values(facts, "main")
        abl_vals = _role_values(facts, "ablation")
        if not abl_vals:
            continue
        aliases = {_short(filename), filename, *_stem_aliases(filename)}
        for location, text in texts:
            if not text:
                continue
            mentions = any(a and a.lower() in text.lower() for a in aliases)
            if not mentions and not location.startswith("analysis."):
                continue
            nums = {float(x) for x in _PCT_RE.findall(text)}
            leaked = nums & abl_vals
            if not leaked:
                continue
            if leaked & main_vals:
                continue
            # Skip fact-bank cells themselves
            if is_fact_marked(text):
                continue
            if _ABLATION_HINT.search(text) or re.search(r"消融|模块结果|ablation", text):
                continue
            issues.append(
                {
                    "severity": "error",
                    "code": "fact_ablation_as_main",
                    "message": (
                        f"{_short(filename)} 使用了消融指标 {sorted(leaked)}，"
                        f"但未标明消融；主结果应为 {sorted(main_vals)}"
                    ),
                    "location": location,
                }
            )
    return issues


def _nums_to_dataset_values(
    nums: list[float],
    text: str,
    fallback_ds: list[str],
    *,
    anchor: int,
) -> list[dict[str, Any]]:
    # Prefer the dataset name cluster closest to the OA number list.
    ds_hit = _datasets_near_anchor(text, anchor, len(nums))
    if len(ds_hit) != len(nums):
        if len(fallback_ds) == len(nums):
            ds_hit = fallback_ds
        elif len(fallback_ds) >= len(nums) and not ds_hit:
            ds_hit = fallback_ds[: len(nums)]
        else:
            return []
    return [
        {"dataset": ds_hit[i], "value": nums[i], "unit": "%"} for i in range(len(nums))
    ]


def _datasets_near_anchor(text: str, anchor: int, n: int) -> list[str]:
    """Return n dataset aliases in reading order, from the cluster nearest anchor."""
    if n <= 0:
        return []
    patterns = [
        (re.compile(r"Pavia\s+University|\bPaviaU\b|\bPU\b", re.I), "PaviaU"),
        (re.compile(r"\bSalinas(?:\s+Valley)?\b|\bSAs\b", re.I), "Salinas"),
        (re.compile(r"Hong\s*Hu|\bHH\b", re.I), "HongHu"),
        (re.compile(r"Indian\s+Pines|\bIP\b", re.I), "IP"),
        (re.compile(r"Kennedy\s+Space(?:\s+Center)?|\bKSC\b", re.I), "KSC"),
        (re.compile(r"\bHouston(?:2018)?\b", re.I), "Houston"),
        (re.compile(r"Han\s*Chuan", re.I), "HanChuan"),
        (re.compile(r"Long\s*Kou", re.I), "LongKou"),
    ]
    hits: list[tuple[int, str]] = []
    for pattern, alias in patterns:
        for m in pattern.finditer(text):
            hits.append((m.start(), alias))
    hits.sort(key=lambda x: x[0])
    best: list[str] = []
    best_dist = 10**9
    for i, (pos, _alias) in enumerate(hits):
        seq: list[str] = []
        start = pos
        last = pos
        for j in range(i, len(hits)):
            p, a = hits[j]
            if a in seq:
                continue
            if p - start > 320:
                break
            seq.append(a)
            last = p
            if len(seq) == n:
                dist = min(abs(start - anchor), abs(last - anchor))
                if dist < best_dist:
                    best_dist = dist
                    best = seq[:]
                break
    return best


def _extract_local_dataset_oa(text: str, ds: list[str]) -> list[dict[str, Any]]:
    found: dict[str, float] = {}
    for m in _DATASET_LOCAL_OA.finditer(text):
        window = text[max(0, m.start() - 60) : m.end() + 40]
        if _OTHER_METHOD_HINT.search(window) or _ABLATION_HINT.search(window):
            continue
        alias = _norm_ds(m.group("ds"))
        val = float(m.group("val"))
        if val < 40 or val > 100:
            continue
        # Prefer first high-confidence mention; keep max if duplicates
        if alias not in found or val > found[alias]:
            found[alias] = val
    for m in _NUM_OA_NEAR_DS.finditer(text):
        window = text[max(0, m.start() - 60) : m.end() + 40]
        if _OTHER_METHOD_HINT.search(window):
            continue
        alias = _norm_ds(m.group("ds"))
        val = float(m.group("val"))
        if val < 40 or val > 100:
            continue
        if alias not in found or val > found[alias]:
            found[alias] = val
    # Prefer profile dataset order
    ordered = [d for d in ds if d in found] + [d for d in found if d not in ds]
    return [{"dataset": d, "value": found[d], "unit": "%"} for d in ordered]


def _norm_ds(raw: str) -> str:
    key = re.sub(r"\s+", " ", raw.strip().lower())
    return _DS_ALIAS.get(key, raw)


def _format_dataset_cell(facts: dict[str, Any]) -> str:
    ds = facts.get("datasets") or []
    train = facts.get("train_protocol") or {}
    if not ds and not train:
        return ""
    parts = [" / ".join(ds)] if ds else []
    if train.get("samples_per_class"):
        parts.append(f"train {train['samples_per_class']}/class")
    return "；".join(parts) + " 〔fact〕"


def _format_results_cell(facts: dict[str, Any]) -> str:
    main = next((r for r in facts.get("results") or [] if r.get("role") == "main"), None)
    if not main:
        return ""
    bits = [
        f"{v.get('dataset')} {v.get('value')}{v.get('unit') or '%'}"
        for v in main.get("values") or []
    ]
    if not bits:
        return ""
    cell = f"main OA: {'; '.join(bits)} 〔fact〕"
    abl = next((r for r in facts.get("results") or [] if r.get("role") == "ablation"), None)
    if abl and abl.get("values"):
        abits = [
            f"{v.get('dataset')} {v.get('value')}{v.get('unit') or '%'}"
            for v in abl["values"]
        ]
        cell += f"；ablation OA: {'; '.join(abits)} 〔fact〕"
    return cell


def _names_match(a: str, b: str) -> bool:
    return _short(a).lower() == _short(b).lower() or a == b


def _short(filename: str) -> str:
    from pathlib import Path

    stem = Path(filename).stem
    return stem.split()[0] if stem.split() else stem


def _stem_aliases(filename: str) -> list[str]:
    from pathlib import Path

    stem = Path(filename).stem
    return [stem, stem.split()[0] if stem.split() else stem]


def _role_values(facts: dict[str, Any], role: str) -> set[float]:
    out: set[float] = set()
    for block in facts.get("results") or []:
        if block.get("role") != role:
            continue
        for v in block.get("values") or []:
            try:
                out.add(float(v.get("value")))
            except (TypeError, ValueError):
                pass
    return out


def _same_values(a: list[dict[str, Any]], b: list[dict[str, Any]]) -> bool:
    sa = {(x.get("dataset"), float(x.get("value"))) for x in a}
    sb = {(x.get("dataset"), float(x.get("value"))) for x in b}
    return bool(sa) and sa == sb


def _clip(s: str, n: int = 220) -> str:
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def _report_texts(report: Any) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = [("thesis", getattr(report, "thesis", "") or "")]
    for k, v in (getattr(report, "analysis", None) or {}).items():
        out.append((f"analysis.{k}", v or ""))
    for dim, row in (getattr(report, "table", None) or {}).items():
        for paper, cell in (row or {}).items():
            out.append((f"table.{dim}.{paper}", cell or ""))
    for dim, text in (getattr(report, "cross_summary", None) or {}).items():
        out.append((f"cross.{dim}", text or ""))
    return out
