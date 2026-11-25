"""Lightweight paper metadata heuristics for the library UI."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any


_YEAR_RE = re.compile(r"\b(20\d{2}|19\d{2})\b")

# (pattern, canonical alias). Short codes use word boundaries to avoid
# false positives like matching "ip" inside unrelated words.
_DATASET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bindian\s+pines\b", re.I), "IP"),
    (re.compile(r"\bIP\s+dataset\b"), "IP"),
    (re.compile(r"\bPavia\s+University\b", re.I), "PaviaU"),
    (re.compile(r"\bPaviaU\b", re.I), "PaviaU"),
    (re.compile(r"\bPaviau\b"), "PaviaU"),
    (re.compile(r"\bPU\s+dataset\b"), "PaviaU"),
    (re.compile(r"\b\(PU\)"), "PaviaU"),
    # Bare PU/SA/HH are common table abbreviations in HSI papers.
    (re.compile(r"\bPU\b"), "PaviaU"),
    (re.compile(r"\bSalinas(?:\s+Valley)?\b", re.I), "Salinas"),
    (re.compile(r"\bSAs\b"), "Salinas"),
    (re.compile(r"\bSA\s+dataset\b"), "Salinas"),
    (re.compile(r"\bHouston(?:\s+dataset)?\b", re.I), "Houston"),
    (re.compile(r"\bHong\s*Hu\b", re.I), "HongHu"),
    (re.compile(r"\bHH\s+dataset\b"), "HongHu"),
    (re.compile(r"\bHH\b"), "HongHu"),
    (re.compile(r"\bWHU-?Hi\b", re.I), "WHU-Hi"),
    (re.compile(r"\bKennedy\s+Space(?:\s+Center)?\b", re.I), "KSC"),
    (re.compile(r"\bKSC\b"), "KSC"),
]


def extract_datasets(text: str) -> list[str]:
    """Find benchmark datasets mentioned anywhere in the paper text."""
    found: list[str] = []
    for pattern, alias in _DATASET_PATTERNS:
        if pattern.search(text) and alias not in found:
            found.append(alias)
    return found


def extract_paper_profile(
    *,
    filename: str,
    title: str = "",
    text_sample: str = "",
) -> dict[str, Any]:
    stem = Path(filename).stem
    short = stem.split("_")[0] if "_" in stem else (stem.split()[0] if stem.split() else stem)
    # Head snippet is enough for task/method/year; datasets need full text
    # because they usually appear in the Experiments section.
    head = f"{title}\n{stem}\n{text_sample[:6000]}"
    lower_head = head.lower()
    full = f"{title}\n{stem}\n{text_sample}"

    year = ""
    m = _YEAR_RE.search(head)
    if m:
        year = m.group(1)

    task = "Other"
    if "hyperspectral" in lower_head or "hsi" in lower_head or "高光谱" in head:
        task = "HSI Classification"
    elif "remote sensing" in lower_head or "遥感" in head:
        task = "Remote Sensing"

    method = "Other"
    if "mamba" in lower_head or "ssm" in lower_head or "state space" in lower_head:
        method = "Mamba"
    elif "transformer" in lower_head or "vit" in lower_head or "attention" in lower_head:
        method = "Transformer"
    elif "cnn" in lower_head or "convolution" in lower_head:
        method = "CNN"
    elif "graph" in lower_head or "gcn" in lower_head:
        method = "Graph"

    datasets = extract_datasets(full)

    display_title = (title or stem).strip()
    # Prefer short method-like name when title is a long filename dump
    if len(display_title) > 80 and short:
        display_title = short

    # Fact layer (datasets / train / main vs ablation OA) — see paper_facts.py
    from app.services.paper_facts import extract_paper_facts

    facts = extract_paper_facts(full, datasets=datasets)

    return {
        "short_name": short,
        "display_title": display_title,
        "year": year,
        "task": task,
        "method": method,
        "datasets": datasets,
        "facts": facts,
    }
