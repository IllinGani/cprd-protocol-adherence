"""Coverage, temporal lag, linkage, adherence synthesis, and publication figures."""

from __future__ import annotations

import importlib.util
import json
import math
import os
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from cprd_adherence.config import (
    PROJECT_ROOT as DEFAULT_PROJECT_ROOT,
    read_csv_records,
    read_json,
    read_jsonl,
    utc_now_iso,
    write_csv_records,
    write_json,
)

_THEME_SCRIPT = (
    Path.home()
    / ".gemini"
    / "config"
    / "plugins"
    / "brummie-researcher-lab"
    / "skills"
    / "scientific-figure-generator"
    / "scripts"
    / "brummie_plot_theme.py"
)

_FALLBACK_OKABE_ITO = {
    "blue": "#0072B2",
    "vermilion": "#D55E00",
    "green": "#009E73",
    "purple": "#CC79A7",
    "orange": "#E69F00",
    "sky": "#56B4E9",
    "charcoal": "#222222",
    "grey": "#7F7F7F",
}

_DOMAINS = (
    ("d1_data_linkages", "D1. Data & Linkages"),
    ("d2_design_population", "D2. Design & Population"),
    ("d3_exposure", "D3. Exposure"),
    ("d4_comparator", "D4. Comparator"),
    ("d5_outcomes", "D5. Outcomes"),
    ("d6_methods", "D6. Analytical Methods"),
)

_ADHERENCE_CLASSES = ("aligned", "partially_aligned", "discrepant", "unverifiable")
_TIERS = ("Tier 1A", "Tier 1B", "Tier 2A", "Tier 2B")
_BIB_STRATA = ("pre_2015", "2015_2024", "2025_2027", "year_missing")
_APP_STRATA = ("2015_2021", "2022_2024", "2025_2026", "year_missing")
_CONTENT_TYPES = (
    "original_research",
    "hta_nihr_report",
    "published_protocol",
    "preprint",
    "letter_comment_editorial",
    "erratum_corrigendum",
    "conference_poster_abstract",
)
_RESULTS_CONTENT_TYPES = frozenset({"original_research", "hta_nihr_report"})
_DRIFT_CLASSES = (
    "aligned_complete",
    "preparatory_or_substudy",
    "true_protocol_drift",
    "unverifiable_insufficient_text",
)
_PROTOCOL_DRIFT_STATUSES = (
    "aligned",
    "partially_aligned_or_substudy",
    "true_protocol_drift",
    "unverifiable",
)
_LINK_ORIGINS = (
    "internal_existing",
    "internal_recovered",
    "external_epmc",
    "external_openalex",
    "external_epmc_openalex",
)


def _load_plot_theme() -> Any:
    """Load Brummie Researcher Lab plot theme module if available."""
    if _THEME_SCRIPT.is_file():
        spec = importlib.util.spec_from_file_location("brummie_plot_theme", _THEME_SCRIPT)
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    return None


def resolve_paths(project_root: Path | None = None) -> dict[str, Path]:
    """Resolve workspace paths for a given project root or CPRD_PROJECT_ROOT."""
    if project_root is not None:
        root = Path(project_root).resolve()
    else:
        env_root = os.environ.get("CPRD_PROJECT_ROOT")
        root = Path(env_root).resolve() if env_root else DEFAULT_PROJECT_ROOT

    data_dir = root / "data"
    outputs_dir = root / "outputs"
    return {
        "project_root": root,
        "data_dir": data_dir,
        "raw_dir": data_dir / "raw",
        "processed_dir": data_dir / "processed",
        "outputs_dir": outputs_dir,
        "figures_dir": outputs_dir / "figures",
        "tables_dir": outputs_dir / "tables",
        "supervisor_dir": outputs_dir / "supervisor_pack",
        "reports_dir": root / "reports",
    }


def _parse_int(val: Any) -> int | None:
    if val is None:
        return None
    s = str(val).strip()
    if not s:
        return None
    try:
        f = float(s)
        if math.isnan(f) or math.isinf(f):
            return None
        return int(round(f))
    except ValueError:
        return None


def _parse_float(val: Any) -> float | None:
    if val is None:
        return None
    s = str(val).strip()
    if not s:
        return None
    try:
        f = float(s)
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    except ValueError:
        return None


def _parse_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in {"1", "true", "yes", "y"}


def _safe_pct(num: int | float, denom: int | float, decimals: int = 1) -> float:
    if denom <= 0:
        return 0.0
    return round(100.0 * float(num) / float(denom), decimals)


def _norm_tier(raw: Any) -> str:
    s = str(raw or "").strip().upper().replace("_", " ")
    for code in ("1A", "1B", "2A", "2B"):
        if s == code or s == f"TIER {code}" or s.endswith(code):
            return f"Tier {code}"
    if "3" in s:
        return "Tier 3"
    return str(raw or "").strip() or "Unknown"


def _norm_study_type(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    if not s:
        return "Unspecified"
    if "feasibility" in s:
        return "Feasibility Study"
    if "protocol" in s:
        return "Protocol"
    return str(raw).strip()


def _norm_adherence_label(raw: Any) -> str:
    s = str(raw or "").strip().lower().replace(" ", "_")
    if s in _ADHERENCE_CLASSES:
        return s
    return "unverifiable"


def _norm_evidence_depth(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    if s in {"full_text_oa", "abstract_only", "metadata_only"}:
        return s
    if "full" in s:
        return "full_text_oa"
    if "abstract" in s:
        return "abstract_only"
    return "metadata_only"


def _bib_temporal_stratum(year: int | None) -> str:
    if year is None:
        return "year_missing"
    if year < 2015:
        return "pre_2015"
    if year <= 2024:
        return "2015_2024"
    return "2025_2027"


def _app_temporal_stratum(year: int | None) -> str:
    if year is None:
        return "year_missing"
    if year <= 2021:
        return "2015_2021"
    if year <= 2024:
        return "2022_2024"
    return "2025_2026"


def _compute_lag_stats(values: list[float]) -> dict[str, Any]:
    if not values:
        return {
            "n": 0,
            "median": None,
            "q25": None,
            "q75": None,
            "iqr": None,
            "min": None,
            "max": None,
            "mean": None,
            "negative_lag_count": 0,
        }
    arr = np.array(values, dtype=float)
    q25, med, q75 = np.percentile(arr, [25.0, 50.0, 75.0])
    return {
        "n": int(len(arr)),
        "median": round(float(med), 1),
        "q25": round(float(q25), 1),
        "q75": round(float(q75), 1),
        "iqr": round(float(q75 - q25), 1),
        "min": round(float(np.min(arr)), 1),
        "max": round(float(np.max(arr)), 1),
        "mean": round(float(np.mean(arr)), 1),
        "negative_lag_count": int(np.sum(arr < 0)),
    }


def _read_optional_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    return read_csv_records(path)


def _read_optional_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    data = read_json(path)
    return data if isinstance(data, dict) else {}


def _read_optional_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return read_jsonl(path)


def _wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float, float]:
    """Return (rate_pct, ci_low_pct, ci_high_pct) rounded to 1 decimal place."""
    if n <= 0:
        return 0.0, 0.0, 0.0
    p = float(k) / float(n)
    denom = 1.0 + (z * z) / n
    centre = (p + (z * z) / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * n)) / n)) / denom
    return (
        round(p * 100.0, 1),
        round(max(0.0, (centre - half) * 100.0), 1),
        round(min(100.0, (centre + half) * 100.0), 1),
    )


def _compute_overall_from_domains(domain_vals: list[str]) -> tuple[str, int]:
    """Deterministic §5.3 overall adherence precedence from D1..D6 values."""
    normed = [_norm_adherence_label(v) for v in domain_vals]
    evaluable = [v for v in normed if v != "unverifiable"]
    n_eval = len(evaluable)
    if "discrepant" in evaluable:
        return "discrepant", n_eval
    if n_eval < 2:
        return "unverifiable", n_eval
    if "partially_aligned" in evaluable:
        return "partially_aligned", n_eval
    return "aligned", n_eval


def _union_domain_rating(values: list[str]) -> str:
    """Protocol-level union across linked papers: aligned > partially_aligned > discrepant > unverifiable."""
    normed = [_norm_adherence_label(v) for v in values]
    if "aligned" in normed:
        return "aligned"
    if "partially_aligned" in normed:
        return "partially_aligned"
    if "discrepant" in normed:
        return "discrepant"
    return "unverifiable"


def _worst_overall_rating(values: list[str]) -> str:
    """Unadjusted worst-pair overall adherence: discrepant > partially_aligned > aligned > unverifiable."""
    normed = [_norm_adherence_label(v) for v in values]
    if "discrepant" in normed:
        return "discrepant"
    if "partially_aligned" in normed:
        return "partially_aligned"
    if "aligned" in normed:
        return "aligned"
    return "unverifiable"


def _cohens_kappa(y1: list[str], y2: list[str], labels: tuple[str, ...]) -> float | None:
    if not y1 or len(y1) != len(y2):
        return None
    n = len(y1)
    idx = {lbl: i for i, lbl in enumerate(labels)}
    k = len(labels)
    mat = np.zeros((k, k), dtype=float)
    valid = 0
    for a, b in zip(y1, y2):
        if a in idx and b in idx:
            mat[idx[a], idx[b]] += 1.0
            valid += 1
    if valid == 0:
        return None
    po = float(np.trace(mat)) / valid
    row_m = np.sum(mat, axis=1) / valid
    col_m = np.sum(mat, axis=0) / valid
    pe = float(np.sum(row_m * col_m))
    if math.isclose(1.0 - pe, 0.0, abs_tol=1e-12):
        return 1.0 if math.isclose(po, 1.0, abs_tol=1e-12) else 0.0
    return round((po - pe) / (1.0 - pe), 3)


def _weighted_kappa_ordinal(y1: list[str], y2: list[str]) -> float | None:
    ord_labels = ("aligned", "partially_aligned", "discrepant")
    pairs = [(a, b) for a, b in zip(y1, y2) if a in ord_labels and b in ord_labels]
    if not pairs:
        return None
    n = len(pairs)
    k = len(ord_labels)
    idx = {lbl: i for i, lbl in enumerate(ord_labels)}
    obs = np.zeros((k, k), dtype=float)
    for a, b in pairs:
        obs[idx[a], idx[b]] += 1.0
    obs /= n
    row_m = np.sum(obs, axis=1)
    col_m = np.sum(obs, axis=0)
    exp = np.outer(row_m, col_m)
    w = np.zeros((k, k), dtype=float)
    for i in range(k):
        for j in range(k):
            w[i, j] = ((i - j) ** 2) / ((k - 1) ** 2)
    denom = float(np.sum(w * exp))
    if math.isclose(denom, 0.0, abs_tol=1e-12):
        return 1.0 if math.isclose(float(np.sum(w * obs)), 0.0, abs_tol=1e-12) else 0.0
    return round(1.0 - float(np.sum(w * obs)) / denom, 3)


def _extract_metric_block(raw: Any, *, mode: str = "auto") -> dict[str, Any]:
    """Normalise an audit rate/CI block across M3 linkage_metrics.json and generic schemas."""
    if not isinstance(raw, dict):
        return {}

    if mode == "precision":
        est = raw.get("overall_precision", raw.get("precision", raw.get("rate", raw.get("estimate"))))
        ci_list = raw.get("overall_precision_ci_95", raw.get("precision_wilson_ci_95", raw.get("ci_95")))
        events = raw.get("tp_count", raw.get("events", raw.get("count")))
    elif mode == "recall":
        est = raw.get("overall_recall", raw.get("recall", raw.get("rate", raw.get("estimate"))))
        ci_list = raw.get("overall_recall_ci_95", raw.get("recall_wilson_ci_95", raw.get("ci_95")))
        events = raw.get("events", raw.get("count"))
    elif mode == "fp":
        est = raw.get("fp_rate", raw.get("rate", raw.get("estimate")))
        ci_list = raw.get("fp_rate_wilson_ci_95", raw.get("wilson_95_ci", raw.get("ci_95")))
        events = raw.get("fp_count", raw.get("events", raw.get("count")))
    elif mode == "fn":
        est = raw.get("fn_rate", raw.get("rate", raw.get("estimate")))
        ci_list = raw.get("fn_rate_wilson_ci_95", raw.get("wilson_95_ci", raw.get("ci_95")))
        events = raw.get("fn_count", raw.get("events", raw.get("count")))
    else:
        est = (
            raw.get("rate")
            if raw.get("rate") is not None
            else raw.get("estimate", raw.get("fp_rate", raw.get("fn_rate", raw.get("precision", raw.get("recall")))))
        )
        ci_list = raw.get("ci_95", raw.get("wilson_95_ci"))
        events = raw.get("events", raw.get("count", raw.get("fp_count", raw.get("fn_count"))))

    ci_low = raw.get("ci_low", raw.get("wilson_ci_low", raw.get("lower")))
    ci_high = raw.get("ci_high", raw.get("wilson_ci_high", raw.get("upper")))
    if ci_low is None and isinstance(ci_list, (list, tuple)) and len(ci_list) == 2:
        ci_low, ci_high = ci_list[0], ci_list[1]

    est_f = _parse_float(est)
    lo_f = _parse_float(ci_low)
    hi_f = _parse_float(ci_high)

    is_prop = (
        est_f is not None
        and 0.0 <= est_f <= 1.0
        and "pct" not in "".join(str(k) for k in raw.keys()).lower()
    )
    scale = 100.0 if is_prop else 1.0
    n_val = _parse_int(raw.get("evaluable_n", raw.get("n", raw.get("sample_n"))))
    return {
        "n": n_val,
        "sample_n": _parse_int(raw.get("sample_n", n_val)),
        "events": _parse_int(events),
        "pct": round(est_f * scale, 1) if est_f is not None else None,
        "ci_low_pct": round(lo_f * scale, 1) if lo_f is not None else None,
        "ci_high_pct": round(hi_f * scale, 1) if hi_f is not None else None,
    }


def _extract_audit_summary(linkage_metrics: dict[str, Any]) -> dict[str, Any]:
    if not linkage_metrics:
        return {"available": False, "strata": {}, "ipw_precision": {}, "ipw_recall": {}, "sample_total": 0}

    strata_raw = linkage_metrics.get("strata", linkage_metrics.get("stratum_metrics", {}))
    strata_out: dict[str, Any] = {}
    if isinstance(strata_raw, dict):
        for k, v in strata_raw.items():
            key_norm = str(k).strip().upper().replace("STRATUM ", "").replace("STRATUM_", "")[:1]
            if key_norm in {"A", "B", "C", "D"} and isinstance(v, dict):
                blk_mode = "fp" if key_norm in {"A", "B"} else "fn"
                strata_out[key_norm] = _extract_metric_block(v, mode=blk_mode)
                strata_out[key_norm]["label"] = str(v.get("label", k))
                strata_out[key_norm]["population_n"] = _parse_int(v.get("population_n", v.get("N")))
    elif isinstance(strata_raw, list):
        for item in strata_raw:
            if isinstance(item, dict):
                k = str(item.get("stratum", item.get("name", ""))).strip().upper()
                key_norm = k.replace("STRATUM ", "").replace("STRATUM_", "")[:1]
                if key_norm in {"A", "B", "C", "D"}:
                    blk_mode = "fp" if key_norm in {"A", "B"} else "fn"
                    strata_out[key_norm] = _extract_metric_block(item, mode=blk_mode)
                    strata_out[key_norm]["label"] = str(item.get("label", k))
                    strata_out[key_norm]["population_n"] = _parse_int(item.get("population_n", item.get("N")))

    ipw_raw = linkage_metrics.get("ipw_summary", linkage_metrics.get("ipw", linkage_metrics))
    if isinstance(ipw_raw, dict) and "overall_precision" in ipw_raw:
        ipw_prec = _extract_metric_block(ipw_raw, mode="precision")
    else:
        ipw_prec = _extract_metric_block(
            ipw_raw.get("precision", linkage_metrics.get("ipw_precision", {})) if isinstance(ipw_raw, dict) else {},
            mode="precision",
        )
    if isinstance(ipw_raw, dict) and "overall_recall" in ipw_raw:
        ipw_rec = _extract_metric_block(ipw_raw, mode="recall")
    else:
        ipw_rec = _extract_metric_block(
            ipw_raw.get("recall", linkage_metrics.get("ipw_recall", {})) if isinstance(ipw_raw, dict) else {},
            mode="recall",
        )

    sample_total = _parse_int(
        linkage_metrics.get("total_sampled", linkage_metrics.get("sample_size", linkage_metrics.get("n_total")))
    )
    if sample_total is None:
        sample_total = sum((v.get("sample_n") or v.get("n") or 0) for v in strata_out.values())

    return {
        "available": bool(strata_out or ipw_prec.get("pct") is not None or ipw_rec.get("pct") is not None),
        "audit_scope": str(linkage_metrics.get("audit_scope") or "baseline_pre_r1_internal_linkage"),
        "sample_total": sample_total or 0,
        "strata": strata_out,
        "ipw_precision": ipw_prec,
        "ipw_recall": ipw_rec,
    }


def _compute_adherence_breakdown(rows: list[dict[str, str]]) -> dict[str, Any]:
    total = len(rows)
    overall_counts = Counter(_norm_adherence_label(r.get("overall_adherence")) for r in rows)
    evaluable_n = total - overall_counts["unverifiable"]

    domains: dict[str, Any] = {}
    for col, label in _DOMAINS:
        c = Counter(_norm_adherence_label(r.get(col)) for r in rows)
        ev = total - c["unverifiable"]
        domains[col] = {
            "label": label,
            "total": total,
            "evaluable": ev,
            "counts": {cls: c[cls] for cls in _ADHERENCE_CLASSES},
            "pct_all": {cls: _safe_pct(c[cls], total) for cls in _ADHERENCE_CLASSES},
            "pct_evaluable": {
                cls: _safe_pct(c[cls], ev) for cls in ("aligned", "partially_aligned", "discrepant")
            },
        }

    single_arm_count = sum(1 for r in rows if _parse_bool(r.get("d4_single_arm_flag")))
    return {
        "total": total,
        "denominator": total,
        "evaluable_overall": evaluable_n,
        "overall_counts": {cls: overall_counts[cls] for cls in _ADHERENCE_CLASSES},
        "overall_pct_all": {cls: _safe_pct(overall_counts[cls], total) for cls in _ADHERENCE_CLASSES},
        "overall_pct_evaluable": {
            cls: _safe_pct(overall_counts[cls], evaluable_n)
            for cls in ("aligned", "partially_aligned", "discrepant")
        },
        "d4_single_arm_count": single_arm_count,
        "domains": domains,
    }


def _extract_agreement_summary(
    adherence_summary: dict[str, Any],
    reconciled_rows: list[dict[str, str]],
) -> dict[str, Any]:
    reviewed = [
        r for r in reconciled_rows if str(r.get("reviewer_overall", "")).strip()
    ]
    if not reviewed and not adherence_summary:
        return {"available": False, "sample_n": 0, "overall": {}, "domains": {}, "adjudicated_overall": {}}

    # Prefer metrics from adherence_summary.json if populated, else compute deterministically
    agreement_raw = adherence_summary.get(
        "inter_rater_agreement", adherence_summary.get("agreement", {})
    )
    domain_kappas: dict[str, Any] = {}
    rev_col_map = {
        "d1_data_linkages": ("reviewer_d1", "d1"),
        "d2_design_population": ("reviewer_d2", "d2"),
        "d3_exposure": ("reviewer_d3", "d3"),
        "d4_comparator": ("reviewer_d4", "d4"),
        "d5_outcomes": ("reviewer_d5", "d5"),
        "d6_methods": ("reviewer_d6", "d6"),
    }

    for col, label in _DOMAINS:
        rcol, short_key = rev_col_map[col]
        raw_dom = {}
        if isinstance(agreement_raw.get("domains"), dict):
            raw_dom = agreement_raw["domains"].get(
                short_key, agreement_raw["domains"].get(col, {})
            )
        elif isinstance(agreement_raw, dict) and col in agreement_raw:
            raw_dom = agreement_raw[col]

        if reviewed:
            y1 = [_norm_adherence_label(r.get(col)) for r in reviewed]
            y2 = [_norm_adherence_label(r.get(rcol)) for r in reviewed]
            pct_ag = _safe_pct(sum(1 for a, b in zip(y1, y2) if a == b), len(reviewed))
            kap = _cohens_kappa(y1, y2, _ADHERENCE_CLASSES)
            wkap = _weighted_kappa_ordinal(y1, y2)
        else:
            pct_ag = _parse_float(raw_dom.get("percent_agreement", raw_dom.get("agreement_pct")))
            kap = _parse_float(raw_dom.get("unweighted_kappa", raw_dom.get("cohens_kappa", raw_dom.get("kappa"))))
            wkap = _parse_float(raw_dom.get("quadratic_weighted_kappa", raw_dom.get("weighted_kappa")))

        domain_kappas[col] = {
            "label": label,
            "agreement_pct": round(pct_ag, 1) if pct_ag is not None else None,
            "cohens_kappa": round(kap, 3) if kap is not None else None,
            "weighted_kappa": round(wkap, 3) if wkap is not None else None,
        }

    overall_raw = (
        agreement_raw.get("overall_adherence", agreement_raw.get("overall", {}))
        if isinstance(agreement_raw, dict)
        else {}
    )
    if reviewed:
        yo1 = [_norm_adherence_label(r.get("overall_adherence")) for r in reviewed]
        yo2 = [_norm_adherence_label(r.get("reviewer_overall")) for r in reviewed]
        o_ag = _safe_pct(sum(1 for a, b in zip(yo1, yo2) if a == b), len(reviewed))
        o_kap = _cohens_kappa(yo1, yo2, _ADHERENCE_CLASSES)
        o_wkap = _weighted_kappa_ordinal(yo1, yo2)
    else:
        o_ag = _parse_float(overall_raw.get("percent_agreement", overall_raw.get("agreement_pct")))
        o_kap = _parse_float(overall_raw.get("unweighted_kappa", overall_raw.get("cohens_kappa", overall_raw.get("kappa"))))
        o_wkap = _parse_float(overall_raw.get("quadratic_weighted_kappa", overall_raw.get("weighted_kappa")))

    adj_counts = Counter(
        _norm_adherence_label(r.get("adjudicated_overall"))
        for r in reviewed
        if str(r.get("adjudicated_overall", "")).strip()
    )
    sample_n = (
        len(reviewed)
        or _parse_int(
            agreement_raw.get(
                "n_reviewed",
                agreement_raw.get("sample_n", adherence_summary.get("review_sample_n")),
            )
        )
        or 0
    )
    return {
        "available": sample_n > 0 or o_kap is not None,
        "sample_n": sample_n,
        "overall": {
            "agreement_pct": round(o_ag, 1) if o_ag is not None else None,
            "cohens_kappa": round(o_kap, 3) if o_kap is not None else None,
            "weighted_kappa": round(o_wkap, 3) if o_wkap is not None else None,
        },
        "domains": domain_kappas,
        "adjudicated_overall": {cls: adj_counts[cls] for cls in _ADHERENCE_CLASSES},
    }


def _extract_external_verification_audit(ext_audit: dict[str, Any]) -> dict[str, Any]:
    if not ext_audit:
        return {"available": False, "sample_n": 0, "confirmed_valid_n": 0, "precision_pct": None, "ci_low_pct": None, "ci_high_pct": None, "by_source": {}}
    sample_list = ext_audit.get("stratified_sample") if isinstance(ext_audit.get("stratified_sample"), list) else []
    sample_n = _parse_int(
        ext_audit.get(
            "sample_n",
            ext_audit.get("stratified_sample_n", ext_audit.get("n_sampled", ext_audit.get("total_sampled"))),
        )
    )
    if sample_n is None:
        sample_n = len(sample_list)
    sample_n = sample_n or 0

    explicit_valid = ext_audit.get("confirmed_valid_n", ext_audit.get("tp_count", ext_audit.get("valid_count")))
    valid_n = _parse_int(explicit_valid)
    prec_raw = ext_audit.get("precision_pct")
    if prec_raw is None:
        prec_prop = _parse_float(ext_audit.get("precision", ext_audit.get("confirmed_valid_rate", ext_audit.get("true_positive_rate"))))
        prec_raw = round(prec_prop * 100.0, 1) if (prec_prop is not None and prec_prop <= 1.0) else prec_prop
    ci_list = ext_audit.get("wilson_ci_95", ext_audit.get("ci_95", ext_audit.get("precision_wilson_ci_95")))
    lo = _parse_float(ext_audit.get("ci_low_pct"))
    hi = _parse_float(ext_audit.get("ci_high_pct"))
    if lo is None and isinstance(ci_list, (list, tuple)) and len(ci_list) == 2:
        lo_v, hi_v = _parse_float(ci_list[0]), _parse_float(ci_list[1])
        if lo_v is not None and hi_v is not None:
            lo = round(lo_v * 100.0, 1) if hi_v <= 1.0 else round(lo_v, 1)
            hi = round(hi_v * 100.0, 1) if hi_v <= 1.0 else round(hi_v, 1)

    if valid_n is None and sample_list:
        valid_n = sum(1 for item in sample_list if item.get("corroboration_passed") is True)
    valid_n = valid_n or 0
    if prec_raw is None and sample_n > 0:
        prec_raw, lo, hi = _wilson_ci(valid_n, sample_n)

    text_grounded_n = (
        sum(1 for item in sample_list if str(item.get("id_match_context", "")) != "api_fulltext_index_unverified_text")
        if sample_list
        else valid_n
    )
    return {
        "available": sample_n > 0,
        "sample_n": sample_n,
        "confirmed_valid_n": valid_n,
        "text_grounded_n": text_grounded_n,
        "precision_pct": round(float(prec_raw), 1) if prec_raw is not None else None,
        "ci_low_pct": round(float(lo), 1) if lo is not None else None,
        "ci_high_pct": round(float(hi), 1) if hi is not None else None,
        "by_source": ext_audit.get("by_source", ext_audit.get("strata", {})),
    }


def _synthesise_protocol_adherence_summary(
    proto_adh_rows: list[dict[str, str]],
    app_year_by_slug: dict[str, int | None],
    app_year_by_ref: dict[str, int | None],
) -> list[dict[str, str]]:
    """Deterministically synthesise protocol-level multiplicity summary when CSV is absent."""
    by_proto: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    for r in proto_adh_rows:
        slug = str(r.get("study_slug", "")).strip()
        ref = str(r.get("study_reference_id", "")).strip()
        by_proto[(slug, ref)].append(r)

    out: list[dict[str, str]] = []
    for (slug, ref), rows in sorted(by_proto.items(), key=lambda x: (x[0][1], x[0][0])):
        yr = app_year_by_slug.get(slug) or app_year_by_ref.get(ref)
        union_domains: list[str] = []
        union_map: dict[str, str] = {}
        for idx, (col, _) in enumerate(_DOMAINS, 1):
            uval = _union_domain_rating([str(rr.get(col, "")) for rr in rows])
            union_domains.append(uval)
            union_map[f"union_d{idx}"] = uval
        u_overall, u_neval = _compute_overall_from_domains(union_domains)
        w_overall = _worst_overall_rating([str(rr.get("overall_adherence", "")) for rr in rows])

        drifts = [str(rr.get("drift_classification", "")).strip() for rr in rows]
        has_prep = any(d == "preparatory_or_substudy" for d in drifts)
        has_true_drift = any(d == "true_protocol_drift" for d in drifts)
        if not any(drifts):
            # Fallback if drift_classification is not yet populated
            has_true_drift = w_overall == "discrepant"
        if has_true_drift:
            p_drift_status = "true_protocol_drift"
        elif has_prep or any(_norm_adherence_label(rr.get("overall_adherence")) == "partially_aligned" for rr in rows) or u_overall == "partially_aligned":
            p_drift_status = "partially_aligned_or_substudy"
        elif u_overall == "aligned":
            p_drift_status = "aligned"
        else:
            p_drift_status = "unverifiable"

        origins = sorted({str(rr.get("link_origin", "")).strip() or "internal_existing" for rr in rows})
        pub_ids = [
            str(rr.get("external_pub_id", "")).strip() or str(rr.get("bibcite_id", "")).strip()
            for rr in rows
        ]
        out.append(
            {
                "study_slug": slug,
                "study_reference_id": ref,
                "approval_year": str(yr) if yr is not None else "",
                "temporal_stratum": _app_temporal_stratum(yr),
                "n_linked_original_research": str(len(rows)),
                "link_origins_json": json.dumps(origins),
                "linked_pub_ids_json": json.dumps(pub_ids),
                **union_map,
                "union_n_evaluable_domains": str(u_neval),
                "union_overall_adherence": u_overall,
                "worst_overall_adherence": w_overall,
                "has_preparatory_substudy": str(has_prep),
                "has_true_protocol_drift": str(has_true_drift),
                "protocol_drift_status": p_drift_status,
                "multiplicity_notes": "",
            }
        )
    return out


def _compute_multiplicity_summary(
    proto_adh_summary_rows: list[dict[str, str]],
    proto_adh_rows: list[dict[str, str]],
) -> dict[str, Any]:
    """Compute protocol-level union, worst-pair, drift-adjusted, and multiplicity-stratified stats."""
    n_proto = len(proto_adh_summary_rows)
    counts_by_n: dict[str, int] = {"1": 0, "2": 0, "3": 0, "4+": 0}
    union_counts: Counter[str] = Counter()
    worst_counts: Counter[str] = Counter()
    drift_status_counts: Counter[str] = Counter()
    union_domain_counts: dict[str, Counter[str]] = {f"union_d{i}": Counter() for i in range(1, 7)}

    for r in proto_adh_summary_rows:
        n_linked = _parse_int(r.get("n_linked_original_research")) or 1
        bucket = "4+" if n_linked >= 4 else str(n_linked)
        counts_by_n[bucket] = counts_by_n.get(bucket, 0) + 1
        union_counts[_norm_adherence_label(r.get("union_overall_adherence"))] += 1
        worst_counts[_norm_adherence_label(r.get("worst_overall_adherence"))] += 1
        ds = str(r.get("protocol_drift_status", "")).strip()
        if ds not in _PROTOCOL_DRIFT_STATUSES:
            ds = "unverifiable"
        drift_status_counts[ds] += 1
        for i in range(1, 7):
            k = f"union_d{i}"
            union_domain_counts[k][_norm_adherence_label(r.get(k))] += 1

    multi_n = sum(v for k, v in counts_by_n.items() if k != "1")
    pair_drift_counts = Counter(
        str(r.get("drift_classification", "")).strip() or "unclassified"
        for r in proto_adh_rows
    )

    def _dist_with_ci(c: Counter[str], keys: tuple[str, ...], denom: int) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k in keys:
            pct, lo, hi = _wilson_ci(c[k], denom)
            out[k] = {"count": c[k], "pct": pct, "ci_low_pct": lo, "ci_high_pct": hi}
        return out

    return {
        "unique_protocols_n": n_proto,
        "multi_paper_protocols_n": multi_n,
        "multi_paper_pct": _safe_pct(multi_n, n_proto),
        "by_linked_paper_count": {
            k: {"count": v, "pct": _safe_pct(v, n_proto)} for k, v in counts_by_n.items()
        },
        "union_overall": _dist_with_ci(union_counts, _ADHERENCE_CLASSES, n_proto),
        "worst_overall": _dist_with_ci(worst_counts, _ADHERENCE_CLASSES, n_proto),
        "protocol_drift_status": _dist_with_ci(drift_status_counts, _PROTOCOL_DRIFT_STATUSES, n_proto),
        "union_domains": {
            f"union_d{i}": {
                "counts": {cls: union_domain_counts[f"union_d{i}"][cls] for cls in _ADHERENCE_CLASSES},
                "pct": {cls: _safe_pct(union_domain_counts[f"union_d{i}"][cls], n_proto) for cls in _ADHERENCE_CLASSES},
            }
            for i in range(1, 7)
        },
        "pair_drift_classification": {
            dc: {
                "count": pair_drift_counts[dc],
                "pct": _safe_pct(pair_drift_counts[dc], len(proto_adh_rows)),
            }
            for dc in _DRIFT_CLASSES
        },
    }


def _build_cohort_flow_rows(
    *,
    app_rows: list[dict[str, str]],
    bib_rows: list[dict[str, str]],
    bib_cls_rows: list[dict[str, str]],
    link_pairs: list[dict[str, Any]],
    adh_by_pair: dict[str, dict[str, str]],
    proto_adh_summary_rows: list[dict[str, str]],
    ext_hits_rows: list[dict[str, str]],
    t1b_audit_rows: list[dict[str, str]],
    r2_r5_enabled: bool,
) -> list[dict[str, Any]]:
    """Build exact integer reconciliation flow across studies, bibliography, external hits, and adherence."""
    rows: list[dict[str, Any]] = []
    order = 0

    def _add(stream: str, stage: str, count: int, delta: int | str, denom: int, note: str = "") -> None:
        nonlocal order
        order += 1
        rows.append(
            {
                "stage_order": str(order),
                "cohort_stream": stream,
                "stage": stage,
                "count": str(count),
                "delta": str(delta),
                "denominator": str(denom),
                "percentage": f"{_safe_pct(count, denom):.1f}",
                "reconciliation_note": note,
            }
        )

    app_n = len(app_rows)
    proto_total = sum(1 for r in app_rows if _norm_study_type(r.get("study_type")) == "Protocol")
    feas_total = sum(1 for r in app_rows if _norm_study_type(r.get("study_type")) == "Feasibility Study")
    other_app = app_n - proto_total - feas_total

    proto_refs_by_origin: dict[str, set[str]] = defaultdict(set)
    proto_refs_any: set[str] = set()
    proto_refs_primary: set[str] = set()
    proto_refs_2015_2021_total: set[str] = set()
    proto_refs_2015_2021_linked: set[str] = set()

    for r in app_rows:
        if _norm_study_type(r.get("study_type")) == "Protocol":
            key = str(r.get("study_slug") or r.get("study_reference_id") or "").strip()
            yr = _parse_int(r.get("approval_year"))
            if yr is not None and yr <= 2021 and key:
                proto_refs_2015_2021_total.add(key)

    for p in link_pairs:
        if p["_study_type"] != "Protocol":
            continue
        key = str(p.get("study_slug") or p.get("study_reference_id") or "").strip()
        if not key:
            continue
        proto_refs_any.add(key)
        proto_refs_by_origin[p["_link_origin"]].add(key)
        if p["_include_in_primary"]:
            proto_refs_primary.add(key)
            yr = _parse_int(p.get("approval_year"))
            if yr is not None and yr <= 2021:
                proto_refs_2015_2021_linked.add(key)

    p_int_ex = proto_refs_by_origin["internal_existing"]
    p_int_rec_only = proto_refs_by_origin["internal_recovered"] - p_int_ex
    p_ext_only = (
        proto_refs_by_origin["external_epmc"]
        | proto_refs_by_origin["external_openalex"]
        | proto_refs_by_origin["external_epmc_openalex"]
    ) - p_int_ex - proto_refs_by_origin["internal_recovered"]
    p_non_res_only = proto_refs_any - proto_refs_primary

    _add("approved_studies", "approved_studies_total", app_n, 0, app_n, "All scraped records in cprd_approved_studies.csv")
    _add("approved_studies", "approved_feasibility_excluded", feas_total, -feas_total, app_n, "Feasibility studies excluded from primary protocol evaluation")
    if other_app:
        _add("approved_studies", "approved_unspecified_type_excluded", other_app, -other_app, app_n, "Unspecified study type excluded")
    _add("approved_studies", "approved_protocols_total", proto_total, 0, app_n, f"{app_n} - {feas_total} = {proto_total}")
    _add("approved_studies", "protocols_linked_internal_existing", len(p_int_ex), len(p_int_ex), proto_total, "Protocols with >=1 cleaned baseline internal link")
    _add("approved_studies", "protocols_linked_internal_recovered_only", len(p_int_rec_only), len(p_int_rec_only), proto_total, "Additional protocols newly linked via internal ID recovery")
    _add("approved_studies", "protocols_linked_external_only", len(p_ext_only), len(p_ext_only), proto_total, "Additional protocols newly linked solely via Europe PMC / OpenAlex")
    _add("approved_studies", "protocols_linked_any_item", len(proto_refs_any), 0, proto_total, "Unique protocols with >=1 linked publication of any content type")
    _add("approved_studies", "protocols_linked_non_results_only", len(p_non_res_only), -len(p_non_res_only), proto_total, "Protocols whose only linked items are non-results (protocols/preprints/letters/etc.)")
    _add("approved_studies", "protocols_linked_primary_results", len(proto_refs_primary), 0, proto_total, "Unique protocols with >=1 primary results publication (matches protocol_adherence_summary)")
    _add("approved_studies", "protocols_unlinked_primary_results", proto_total - len(proto_refs_primary), -(proto_total - len(proto_refs_primary)), proto_total, f"{proto_total} - {len(proto_refs_primary)} = {proto_total - len(proto_refs_primary)}")
    _add("approved_studies", "protocols_2015_2021_mature_linked", len(proto_refs_2015_2021_linked), 0, len(proto_refs_2015_2021_total), "Mature 2015-2021 protocols with >=1 primary results publication")

    # Stream 2: Bibliography & External Discovery
    bib_n = len(bib_rows)
    if bib_cls_rows:
        bib_results = sum(1 for r in bib_cls_rows if _parse_bool(r.get("is_results_publication")))
        bib_non_res = len(bib_cls_rows) - bib_results
    else:
        bib_results = bib_n
        bib_non_res = 0
    _add("bibliography_and_external", "cprd_bibliography_total", bib_n, 0, bib_n, "All scraped entries in cprd_bibliography.csv")
    _add("bibliography_and_external", "bibliography_results_publications", bib_results, 0, bib_n, "original_research + hta_nihr_report")
    _add("bibliography_and_external", "bibliography_non_results_items", bib_non_res, -bib_non_res, bib_n, "Published protocols, preprints, letters/editorials, errata, posters, placeholders")

    ext_total = len(ext_hits_rows)
    ext_rec_int = sum(1 for r in ext_hits_rows if _parse_bool(r.get("in_cprd_bibliography")))
    ext_outside = ext_total - ext_rec_int
    ext_excluded_nonres = sum(
        1 for r in ext_hits_rows
        if not _parse_bool(r.get("in_cprd_bibliography")) and not _parse_bool(r.get("include_in_linkage"))
    )
    ext_included_res = sum(
        1 for r in ext_hits_rows
        if not _parse_bool(r.get("in_cprd_bibliography")) and _parse_bool(r.get("include_in_linkage"))
    )
    _add("bibliography_and_external", "external_hits_validated_total", ext_total, 0, max(ext_total, 1), "Validated protocol-ID external search hits")
    _add("bibliography_and_external", "external_hits_recovered_internal", ext_rec_int, -ext_rec_int, max(ext_total, 1), "Validated hits already in CPRD Bibliography (promoted as recovered internal)")
    _add("bibliography_and_external", "external_hits_outside_bibliography", ext_outside, 0, max(ext_total, 1), "Validated hits outside CPRD Bibliography")
    _add("bibliography_and_external", "external_hits_excluded_non_research", ext_excluded_nonres, -ext_excluded_nonres, max(ext_outside, 1), "Excluded external non-research / uncorroborated hits")
    _add("bibliography_and_external", "external_hits_included_results", ext_included_res, 0, max(ext_outside, 1), "Included external original research / HTA hits")

    # Stream 3: Linkage pairs -> Primary adherence pairs -> Protocol summary
    t1b_removed = sum(1 for r in t1b_audit_rows if str(r.get("disposition", "")).strip() == "removed_cross_format_collision")
    n_int_ex = sum(1 for p in link_pairs if p["_link_origin"] == "internal_existing")
    n_int_rec = sum(1 for p in link_pairs if p["_link_origin"] == "internal_recovered")
    n_ext_pairs = sum(1 for p in link_pairs if p["_link_origin"].startswith("external"))
    n_unified = len(link_pairs)
    n_primary = sum(1 for p in link_pairs if p["_include_in_primary"])
    n_excl_pairs = n_unified - n_primary
    n_orig_res_primary = sum(1 for p in link_pairs if p["_include_in_primary"] and p["_content_type"] == "original_research")
    n_hta_primary = sum(1 for p in link_pairs if p["_include_in_primary"] and p["_content_type"] == "hta_nihr_report")
    n_proto_summary = len(proto_adh_summary_rows)

    _add("linkage_to_adherence", "tier1b_cross_format_collisions_removed", t1b_removed, -t1b_removed, max(n_int_ex + t1b_removed, 1), "Uncorroborated Tier 1B zero-padded ID collisions removed by R1 repair")
    _add("linkage_to_adherence", "pairs_internal_existing", n_int_ex, n_int_ex, max(n_unified, 1), "Cleaned baseline internal protocol-publication pairs")
    _add("linkage_to_adherence", "pairs_internal_recovered", n_int_rec, n_int_rec, max(n_unified, 1), "Recovered internal pairs (expanded ISAC/RDG/MHRA context + XML scan)")
    _add("linkage_to_adherence", "pairs_external_discovered", n_ext_pairs, n_ext_pairs, max(n_unified, 1), "Newly linked external results pairs (Europe PMC / OpenAlex)")
    _add("linkage_to_adherence", "unified_linkage_pairs_total", n_unified, 0, max(n_unified, 1), f"{n_int_ex} + {n_int_rec} + {n_ext_pairs} = {n_unified}")
    _add("linkage_to_adherence", "pairs_excluded_non_results_or_feasibility", n_excl_pairs, -n_excl_pairs, max(n_unified, 1), "Non-results items & feasibility studies excluded from primary adherence")
    _add("linkage_to_adherence", "primary_adherence_pairs_total", n_primary, 0, max(n_unified, 1), f"Primary empirical-results protocol pairs (include_in_primary_adherence == True; scored={len([p for p in link_pairs if p['_include_in_primary'] and p.get('pair_id', '') in adh_by_pair]) if r2_r5_enabled else n_primary})")
    _add("linkage_to_adherence", "primary_adherence_original_research_pairs", n_orig_res_primary, 0, max(n_primary, 1), "Primary adherence pairs classified as original_research")
    _add("linkage_to_adherence", "primary_adherence_hta_nihr_pairs", n_hta_primary, 0, max(n_primary, 1), "Primary adherence pairs classified as hta_nihr_report")
    _add("linkage_to_adherence", "protocol_adherence_summary_unique_protocols", n_proto_summary, 0, proto_total, "Unique approved protocols in protocol_adherence_summary.csv")

    return rows


def _build_denominator_sensitivity_rows(
    *,
    app_rows: list[dict[str, str]],
    link_pairs: list[dict[str, Any]],
    adh_by_pair: dict[str, dict[str, str]],
) -> list[dict[str, Any]]:
    """Compute linkage & adherence sensitivity across cohort/denominator definitions with Wilson 95% CIs."""
    proto_rows = [r for r in app_rows if _norm_study_type(r.get("study_type")) == "Protocol"]
    proto_year_map = {
        str(r.get("study_slug") or r.get("study_reference_id") or "").strip(): _parse_int(r.get("approval_year"))
        for r in proto_rows
    }

    def _pair_proto_key(p: dict[str, Any]) -> str:
        return str(p.get("study_slug") or p.get("study_reference_id") or "").strip()

    def _pair_year(p: dict[str, Any]) -> int | None:
        yr = _parse_int(p.get("approval_year"))
        if yr is None:
            yr = proto_year_map.get(_pair_proto_key(p))
        return yr

    specs: list[tuple[str, str, Any, Any]] = [
        (
            "results_publications",
            "Primary cohort: original_research + hta_nihr_report across all link origins and years (2015-2026)",
            lambda r: True,
            lambda p: p["_study_type"] == "Protocol" and p["_is_results"],
        ),
        (
            "original_research_only",
            "Excludes hta_nihr_report monographs and all non-results items (all years 2015-2026)",
            lambda r: True,
            lambda p: p["_study_type"] == "Protocol" and p["_content_type"] == "original_research",
        ),
        (
            "all_linked_items",
            "Includes internal non-results items (published protocols, preprints, letters/editorials, errata, posters)",
            lambda r: True,
            lambda p: p["_study_type"] == "Protocol",
        ),
        (
            "internal_only_results",
            "Internal CPRD Bibliography results only (internal_existing + internal_recovered)",
            lambda r: True,
            lambda p: p["_study_type"] == "Protocol" and p["_is_results"] and p["_link_origin"].startswith("internal"),
        ),
        (
            "internal_existing_only_results",
            "Cleaned baseline internal CPRD Bibliography results only (internal_existing)",
            lambda r: True,
            lambda p: p["_study_type"] == "Protocol" and p["_is_results"] and p["_link_origin"] == "internal_existing",
        ),
        (
            "internal_plus_external_results",
            "Combined internal + external results publications (equivalent to primary results_publications)",
            lambda r: True,
            lambda p: p["_study_type"] == "Protocol" and p["_is_results"],
        ),
        (
            "mature_2015_2021",
            "Primary results publications restricted to mature 2015-2021 approved protocols",
            lambda r: (_parse_int(r.get("approval_year")) or 9999) <= 2021,
            lambda p: p["_study_type"] == "Protocol" and p["_is_results"] and (_pair_year(p) or 9999) <= 2021,
        ),
        (
            "mature_2015_2022",
            "Primary results publications restricted to mature 2015-2022 approved protocols",
            lambda r: (_parse_int(r.get("approval_year")) or 9999) <= 2022,
            lambda p: p["_study_type"] == "Protocol" and p["_is_results"] and (_pair_year(p) or 9999) <= 2022,
        ),
        (
            "all_years_2015_2026",
            "Primary results publications across all approval years (2015-2026)",
            lambda r: True,
            lambda p: p["_study_type"] == "Protocol" and p["_is_results"],
        ),
        (
            "recent_2022_2024",
            "Primary results publications for 2022-2024 approved protocols",
            lambda r: 2022 <= (_parse_int(r.get("approval_year")) or 0) <= 2024,
            lambda p: p["_study_type"] == "Protocol" and p["_is_results"] and 2022 <= (_pair_year(p) or 0) <= 2024,
        ),
        (
            "recent_2025_2026",
            "Primary results publications for 2025-2026 approved protocols",
            lambda r: (_parse_int(r.get("approval_year")) or 0) >= 2025,
            lambda p: p["_study_type"] == "Protocol" and p["_is_results"] and (_pair_year(p) or 0) >= 2025,
        ),
    ]

    out_rows: list[dict[str, Any]] = []
    for code, desc, app_pred, pair_pred in specs:
        eligible_protos = [r for r in proto_rows if app_pred(r)]
        eligible_keys = {
            str(r.get("study_slug") or r.get("study_reference_id") or "").strip()
            for r in eligible_protos
        }
        matched_pairs = [p for p in link_pairs if pair_pred(p) and _pair_proto_key(p) in eligible_keys]
        linked_proto_keys = {_pair_proto_key(p) for p in matched_pairs}
        p_denom = len(eligible_protos)
        p_linked = len(linked_proto_keys)
        lnk_pct, lnk_lo, lnk_hi = _wilson_ci(p_linked, p_denom)

        scored = [adh_by_pair[p["pair_id"]] for p in matched_pairs if p.get("pair_id", "") in adh_by_pair]
        n_scored = len(scored)
        cls_counts = Counter(_norm_adherence_label(r.get("overall_adherence")) for r in scored)
        al_pct, al_lo, al_hi = _wilson_ci(cls_counts["aligned"], n_scored)
        pa_pct, pa_lo, pa_hi = _wilson_ci(cls_counts["partially_aligned"], n_scored)
        di_pct, di_lo, di_hi = _wilson_ci(cls_counts["discrepant"], n_scored)
        un_pct, un_lo, un_hi = _wilson_ci(cls_counts["unverifiable"], n_scored)
        n_eval = n_scored - cls_counts["unverifiable"]
        de_pct, de_lo, de_hi = _wilson_ci(cls_counts["discrepant"], n_eval)

        out_rows.append(
            {
                "cohort_definition": code,
                "description": desc,
                "protocols_denominator": str(p_denom),
                "protocols_linked": str(p_linked),
                "linkage_rate_pct": f"{lnk_pct:.1f}",
                "linkage_ci_low_pct": f"{lnk_lo:.1f}",
                "linkage_ci_high_pct": f"{lnk_hi:.1f}",
                "linked_pairs_n": str(len(matched_pairs)),
                "scored_pairs_n": str(n_scored),
                "aligned_n": str(cls_counts["aligned"]),
                "aligned_pct": f"{al_pct:.1f}",
                "aligned_ci_low_pct": f"{al_lo:.1f}",
                "aligned_ci_high_pct": f"{al_hi:.1f}",
                "partially_aligned_n": str(cls_counts["partially_aligned"]),
                "partially_aligned_pct": f"{pa_pct:.1f}",
                "partially_aligned_ci_low_pct": f"{pa_lo:.1f}",
                "partially_aligned_ci_high_pct": f"{pa_hi:.1f}",
                "discrepant_n": str(cls_counts["discrepant"]),
                "discrepant_pct": f"{di_pct:.1f}",
                "discrepant_ci_low_pct": f"{di_lo:.1f}",
                "discrepant_ci_high_pct": f"{di_hi:.1f}",
                "unverifiable_n": str(cls_counts["unverifiable"]),
                "unverifiable_pct": f"{un_pct:.1f}",
                "unverifiable_ci_low_pct": f"{un_lo:.1f}",
                "unverifiable_ci_high_pct": f"{un_hi:.1f}",
                "evaluable_pairs_n": str(n_eval),
                "discrepant_evaluable_pct": f"{de_pct:.1f}",
                "discrepant_evaluable_ci_low_pct": f"{de_lo:.1f}",
                "discrepant_evaluable_ci_high_pct": f"{de_hi:.1f}",
            }
        )
    return out_rows


def _build_multiplicity_sensitivity_rows(
    *,
    proto_adh_rows: list[dict[str, str]],
    proto_adh_summary_rows: list[dict[str, str]],
) -> list[dict[str, Any]]:
    """Build multiplicity_sensitivity.csv rows across pair-level, union, worst-pair, and drift-adjusted."""
    proto_size_map: dict[tuple[str, str], int] = {}
    for r in proto_adh_summary_rows:
        slug = str(r.get("study_slug", "")).strip()
        ref = str(r.get("study_reference_id", "")).strip()
        proto_size_map[(slug, ref)] = _parse_int(r.get("n_linked_original_research")) or 1

    # Fallback count if summary missing a pair
    pair_counts: Counter[tuple[str, str]] = Counter(
        (str(r.get("study_slug", "")).strip(), str(r.get("study_reference_id", "")).strip())
        for r in proto_adh_rows
    )

    def _bucket(n: int) -> str:
        return "4+" if n >= 4 else str(max(1, n))

    def _make_row(
        level: str,
        stratum: str,
        n_units: int,
        al_n: int,
        pa_n: int,
        di_n: int,
        un_n: int,
        prep_pairs: int,
        true_drift_pairs: int,
        notes: str,
    ) -> dict[str, Any]:
        al_p, al_lo, al_hi = _wilson_ci(al_n, n_units)
        pa_p, pa_lo, pa_hi = _wilson_ci(pa_n, n_units)
        di_p, di_lo, di_hi = _wilson_ci(di_n, n_units)
        un_p, un_lo, un_hi = _wilson_ci(un_n, n_units)
        return {
            "analysis_level": level,
            "multiplicity_stratum": stratum,
            "n_units": str(n_units),
            "aligned_n": str(al_n),
            "aligned_pct": f"{al_p:.1f}",
            "aligned_ci_low_pct": f"{al_lo:.1f}",
            "aligned_ci_high_pct": f"{al_hi:.1f}",
            "partially_aligned_or_substudy_n": str(pa_n),
            "partially_aligned_or_substudy_pct": f"{pa_p:.1f}",
            "partially_ci_low_pct": f"{pa_lo:.1f}",
            "partially_ci_high_pct": f"{pa_hi:.1f}",
            "discrepant_or_true_drift_n": str(di_n),
            "discrepant_or_true_drift_pct": f"{di_p:.1f}",
            "discrepant_ci_low_pct": f"{di_lo:.1f}",
            "discrepant_ci_high_pct": f"{di_hi:.1f}",
            "unverifiable_n": str(un_n),
            "unverifiable_pct": f"{un_p:.1f}",
            "unverifiable_ci_low_pct": f"{un_lo:.1f}",
            "unverifiable_ci_high_pct": f"{un_hi:.1f}",
            "preparatory_or_substudy_pairs_n": str(prep_pairs),
            "true_protocol_drift_pairs_n": str(true_drift_pairs),
            "notes": notes,
        }

    strata_order = ("all", "1", "2", "3", "4+")
    out: list[dict[str, Any]] = []

    # 1. Pair-level unadjusted & pair-level drift-adjusted
    for strat in strata_order:
        if strat == "all":
            sub_pairs = proto_adh_rows
        else:
            sub_pairs = [
                r
                for r in proto_adh_rows
                if _bucket(
                    proto_size_map.get(
                        (str(r.get("study_slug", "")).strip(), str(r.get("study_reference_id", "")).strip()),
                        pair_counts[(str(r.get("study_slug", "")).strip(), str(r.get("study_reference_id", "")).strip())],
                    )
                )
                == strat
            ]
        c = Counter(_norm_adherence_label(r.get("overall_adherence")) for r in sub_pairs)
        prep_n = sum(1 for r in sub_pairs if str(r.get("drift_classification", "")).strip() == "preparatory_or_substudy")
        true_n = sum(1 for r in sub_pairs if str(r.get("drift_classification", "")).strip() == "true_protocol_drift")
        al_dc = sum(1 for r in sub_pairs if str(r.get("drift_classification", "")).strip() == "aligned_complete")
        un_dc = sum(1 for r in sub_pairs if str(r.get("drift_classification", "")).strip() == "unverifiable_insufficient_text")
        out.append(
            _make_row(
                "pair_level_unadjusted",
                strat,
                len(sub_pairs),
                c["aligned"],
                c["partially_aligned"],
                c["discrepant"],
                c["unverifiable"],
                prep_n,
                true_n,
                "Primary adherence pairs using overall_adherence",
            )
        )
        if al_dc + prep_n + true_n + un_dc == len(sub_pairs) and len(sub_pairs) > 0:
            out.append(
                _make_row(
                    "pair_level_drift_adjusted",
                    strat,
                    len(sub_pairs),
                    al_dc,
                    prep_n,
                    true_n,
                    un_dc,
                    prep_n,
                    true_n,
                    "Primary adherence pairs using drift_classification (aligned_complete vs preparatory_or_substudy vs true_protocol_drift)",
                )
            )

    # 2. Protocol-level union, worst-pair, and drift-adjusted
    for level_key, field_name, cls_tuple, note in (
        ("protocol_union", "union_overall_adherence", _ADHERENCE_CLASSES, "Protocol-level domain union (complementary papers combined)"),
        ("protocol_worst_pair", "worst_overall_adherence", _ADHERENCE_CLASSES, "Protocol-level unadjusted worst-pair rating"),
        ("protocol_drift_adjusted", "protocol_drift_status", _PROTOCOL_DRIFT_STATUSES, "Protocol-level drift-adjusted status separating preparatory/sub-study from true protocol drift"),
    ):
        for strat in strata_order:
            if strat == "all":
                sub_p = proto_adh_summary_rows
                sub_pairs = proto_adh_rows
            else:
                sub_p = [
                    r for r in proto_adh_summary_rows
                    if _bucket(_parse_int(r.get("n_linked_original_research")) or 1) == strat
                ]
                sub_keys = {
                    (str(r.get("study_slug", "")).strip(), str(r.get("study_reference_id", "")).strip())
                    for r in sub_p
                }
                sub_pairs = [
                    r for r in proto_adh_rows
                    if (str(r.get("study_slug", "")).strip(), str(r.get("study_reference_id", "")).strip()) in sub_keys
                ]
            c = Counter(str(r.get(field_name, "")).strip() or "unverifiable" for r in sub_p)
            prep_n = sum(1 for r in sub_pairs if str(r.get("drift_classification", "")).strip() == "preparatory_or_substudy")
            true_n = sum(1 for r in sub_pairs if str(r.get("drift_classification", "")).strip() == "true_protocol_drift")
            out.append(
                _make_row(
                    level_key,
                    strat,
                    len(sub_p),
                    c[cls_tuple[0]],
                    c[cls_tuple[1]],
                    c[cls_tuple[2]],
                    c[cls_tuple[3]],
                    prep_n,
                    true_n,
                    note,
                )
            )

    return out


def _build_external_discovery_rows(
    *,
    ext_status_rows: list[dict[str, Any]],
    ext_hits_rows: list[dict[str, str]],
    bib_cls_rows: list[dict[str, str]],
) -> list[dict[str, Any]]:
    """Build external_discovery_summary.csv rows covering API coverage, yield, and non-research exclusions."""
    rows: list[dict[str, Any]] = []

    def _add(cat: str, metric: str, count: int, denom: int, notes: str = "") -> None:
        rows.append(
            {
                "category": cat,
                "metric": metric,
                "count": str(count),
                "denominator": str(denom),
                "percentage": f"{_safe_pct(count, denom):.1f}",
                "notes": notes,
            }
        )

    # Deduplicate external_search_status.jsonl keeping latest per study_reference_id
    latest_status: dict[str, dict[str, Any]] = {}
    for rec in ext_status_rows:
        ref = str(rec.get("study_reference_id") or rec.get("study_slug") or "").strip()
        if ref:
            latest_status[ref] = rec
    n_target = len(latest_status)
    epmc_ok = sum(1 for r in latest_status.values() if str(r.get("epmc_status", "")).strip() == "ok")
    oa_ok = sum(1 for r in latest_status.values() if str(r.get("openalex_status", "")).strip() == "ok")
    both_ok = sum(
        1 for r in latest_status.values()
        if str(r.get("epmc_status", "")).strip() == "ok" and str(r.get("openalex_status", "")).strip() == "ok"
    )
    with_hit = sum(1 for r in latest_status.values() if (_parse_int(r.get("validated_hit_count")) or 0) > 0)
    with_ext_orig = sum(1 for r in latest_status.values() if (_parse_int(r.get("validated_external_original_count")) or 0) > 0)
    with_rec_int = sum(1 for r in latest_status.values() if (_parse_int(r.get("recovered_internal_count")) or 0) > 0)

    _add("search_coverage", "target_unmatched_protocols", n_target, max(n_target, 1), "Unique unmatched protocols queried in scaled search")
    _add("search_coverage", "epmc_status_ok", epmc_ok, max(n_target, 1), "Protocols completing Europe PMC search without error")
    _add("search_coverage", "openalex_status_ok", oa_ok, max(n_target, 1), "Protocols completing OpenAlex search without error")
    _add("search_coverage", "both_apis_ok", both_ok, max(n_target, 1), "Protocols completing both Europe PMC and OpenAlex")
    _add("search_coverage", "protocols_with_validated_hit", with_hit, max(n_target, 1), "Protocols with >=1 validated protocol-ID hit")
    _add("search_coverage", "protocols_with_external_original_research", with_ext_orig, max(n_target, 1), "Protocols with >=1 external results hit outside CPRD Bibliography")
    _add("search_coverage", "protocols_with_recovered_internal_link", with_rec_int, max(n_target, 1), "Protocols recovering >=1 missed internal CPRD Bibliography link")

    n_hits = len(ext_hits_rows)
    src_counts = Counter(str(r.get("source_apis", "")).strip().lower() for r in ext_hits_rows)
    rec_int_hits = [r for r in ext_hits_rows if _parse_bool(r.get("in_cprd_bibliography"))]
    ext_outside_hits = [r for r in ext_hits_rows if not _parse_bool(r.get("in_cprd_bibliography"))]
    ext_included = [r for r in ext_outside_hits if _parse_bool(r.get("include_in_linkage"))]
    ext_excluded = [r for r in ext_outside_hits if not _parse_bool(r.get("include_in_linkage"))]

    _add("hit_yield", "validated_hits_total", n_hits, max(n_hits, 1), "All validated protocol-ID hits across EPMC and OpenAlex")
    _add("hit_yield", "source_epmc_only", src_counts["epmc"], max(n_hits, 1), "Discovered via Europe PMC only")
    _add("hit_yield", "source_openalex_only", src_counts["openalex"], max(n_hits, 1), "Discovered via OpenAlex only")
    _add("hit_yield", "source_epmc_and_openalex", src_counts["epmc+openalex"], max(n_hits, 1), "Discovered independently in both Europe PMC and OpenAlex")
    _add("hit_yield", "recovered_internal_hits", len(rec_int_hits), max(n_hits, 1), "Matched back to existing CPRD Bibliography records")
    _add("hit_yield", "external_outside_bibliography_hits", len(ext_outside_hits), max(n_hits, 1), "Novel hits outside CPRD Bibliography")
    _add("hit_yield", "external_included_results_hits", len(ext_included), max(len(ext_outside_hits), 1), "External results hits included in linkage_pairs_unified.csv")
    _add("hit_yield", "external_excluded_non_research_hits", len(ext_excluded), max(len(ext_outside_hits), 1), "External non-research / uncorroborated hits excluded from linkage")

    inc_types = Counter(str(r.get("publication_content_type", "")).strip() or "original_research" for r in ext_included)
    for ct in ("original_research", "hta_nihr_report"):
        _add("external_included_by_type", f"included_{ct}", inc_types[ct], max(len(ext_included), 1), "External results papers included in adherence scoring")

    excl_types = Counter(str(r.get("publication_content_type", "")).strip() or "other" for r in ext_excluded)
    for ct in (
        "erratum_corrigendum",
        "conference_poster_abstract",
        "preprint",
        "published_protocol",
        "letter_comment_editorial",
    ):
        _add("external_excluded_by_type", f"excluded_{ct}", excl_types[ct], max(len(ext_excluded), 1), "External non-results hits logged and excluded from linkage")
    other_excl = sum(v for k, v in excl_types.items() if k not in {"erratum_corrigendum", "conference_poster_abstract", "preprint", "published_protocol", "letter_comment_editorial"})
    if other_excl:
        _add("external_excluded_by_type", "excluded_other", other_excl, max(len(ext_excluded), 1), "Other excluded external hits (e.g. failed corroboration)")

    ctx_counts = Counter(str(r.get("id_match_context", "")).strip() or "unknown" for r in ext_included)
    for ctx in ("fulltext_xml", "oa_html", "abstract", "title", "epmc_snippet", "api_fulltext_index_unverified_text"):
        if ctx_counts[ctx] or ctx in {"fulltext_xml", "oa_html", "abstract"}:
            _add("external_id_grounding", f"id_context_{ctx}", ctx_counts[ctx], max(len(ext_included), 1), "Protocol-ID confirmation context among included external hits")

    if bib_cls_rows:
        bib_ct = Counter(str(r.get("publication_content_type", "")).strip() or "original_research" for r in bib_cls_rows)
        for ct in _CONTENT_TYPES:
            _add("internal_bibliography_classification", f"bib_{ct}", bib_ct[ct], len(bib_cls_rows), "CPRD Bibliography deterministic content classification")

    return rows


def compute_analysis_summary(project_root: Path | None = None) -> dict[str, Any]:
    """Compute complete coverage, temporal, linkage, lag, audit, and adherence synthesis."""
    paths = resolve_paths(project_root)
    pdir = paths["processed_dir"]
    tdir = paths["tables_dir"]

    bib_rows = _read_optional_csv(pdir / "cprd_bibliography.csv")
    app_rows = _read_optional_csv(pdir / "cprd_approved_studies.csv")
    ext_manifest = _read_optional_json(pdir / "extraction_manifest.json")

    enr_rows = _read_optional_csv(pdir / "bibliography_enriched.csv")
    enr_manifest = _read_optional_json(pdir / "enrichment_manifest.json")

    has_unified = (pdir / "linkage_pairs_unified.csv").is_file()
    has_bib_cls = (pdir / "bibliography_classified.csv").is_file()
    has_ext_hits = (pdir / "external_search_hits.csv").is_file()
    has_ext_status = (pdir / "external_search_status.jsonl").is_file()
    has_proto_adh = (pdir / "protocol_adherence_summary.csv").is_file()
    has_t1b_audit = (pdir / "tier1b_collision_audit.csv").is_file()
    r2_r5_enabled = any([has_unified, has_bib_cls, has_ext_hits, has_ext_status, has_proto_adh, has_t1b_audit])

    raw_link_pairs = _read_optional_csv(pdir / "linkage_pairs_unified.csv") if has_unified else _read_optional_csv(pdir / "linkage_pairs.csv")
    bib_cls_rows = _read_optional_csv(pdir / "bibliography_classified.csv")
    ext_hits_rows = _read_optional_csv(pdir / "external_search_hits.csv")
    ext_status_rows = _read_optional_jsonl(pdir / "external_search_status.jsonl")
    t1b_audit_rows = _read_optional_csv(pdir / "tier1b_collision_audit.csv")

    tier3_rows = _read_optional_csv(pdir / "linkage_candidates_tier3.csv")
    proto_link_rows = _read_optional_csv(pdir / "protocol_linkage_summary.csv")
    bib_link_rows = _read_optional_csv(pdir / "bibliography_linkage_summary.csv")
    linkage_metrics = _read_optional_json(tdir / "linkage_metrics.json")
    ext_verification_raw = _read_optional_json(tdir / "external_verification_audit.json")

    adh_scores = _read_optional_csv(pdir / "adherence_scores.csv")
    adh_reconciled = _read_optional_csv(pdir / "adherence_reconciled.csv")
    adherence_summary = _read_optional_json(tdir / "adherence_summary.json")
    proto_adh_summary_csv = _read_optional_csv(pdir / "protocol_adherence_summary.csv")

    # 1. Extraction & Coverage
    bib_src_meta = (ext_manifest.get("sources") or {}).get("bibliography", {})
    app_src_meta = (ext_manifest.get("sources") or {}).get("approved-studies", {})

    bib_n = len(bib_rows)
    app_n = len(app_rows)
    bib_declared = _parse_int(bib_src_meta.get("declared_header_total")) or bib_n
    app_declared = _parse_int(app_src_meta.get("declared_header_total")) or app_n

    bib_succeeded = sum(1 for r in bib_rows if str(r.get("detail_fetch_status", "ok")).strip() != "failed")
    bib_failed = bib_n - bib_succeeded
    app_succeeded = sum(1 for r in app_rows if str(r.get("detail_fetch_status", "ok")).strip() != "failed")
    app_failed = app_n - app_succeeded

    bib_years_all = [_parse_int(r.get("publication_year")) for r in bib_rows]
    bib_years_valid = [y for y in bib_years_all if y is not None]
    app_years_all = [_parse_int(r.get("approval_year")) for r in app_rows]
    app_years_valid = [y for y in app_years_all if y is not None]

    app_type_counts = Counter(_norm_study_type(r.get("study_type")) for r in app_rows)
    protocol_n = app_type_counts["Protocol"]
    feasibility_n = app_type_counts["Feasibility Study"]

    missing_bib = {
        "publication_year": sum(1 for r in bib_rows if not str(r.get("publication_year", "")).strip()),
        "journal": sum(1 for r in bib_rows if not str(r.get("journal", "")).strip()),
        "pmid": sum(1 for r in bib_rows if not str(r.get("pmid", "")).strip()),
        "doi": sum(1 for r in bib_rows if not str(r.get("doi", "")).strip()),
        "topics_raw": sum(1 for r in bib_rows if not str(r.get("topics_raw", "")).strip()),
    }
    missing_app = {
        "approval_year": sum(1 for r in app_rows if not str(r.get("approval_year", "")).strip()),
        "health_outcomes": sum(1 for r in app_rows if not str(r.get("health_outcomes", "")).strip()),
        "linkages": sum(1 for r in app_rows if not str(r.get("linkages", "")).strip()),
        "lay_summary": sum(1 for r in app_rows if not str(r.get("lay_summary", "")).strip()),
        "technical_summary": sum(1 for r in app_rows if not str(r.get("technical_summary", "")).strip()),
    }

    bib_max_page = _parse_int(bib_src_meta.get("max_page_seen"))

    extraction = {
        "run_started_utc": ext_manifest.get("run_started_utc", ""),
        "run_completed_utc": ext_manifest.get("run_completed_utc", ""),
        "limit_applied": ext_manifest.get("cli_args", {}).get("limit"),
        "bibliography": {
            "declared_header_total": bib_declared,
            "scraped_count": bib_n,
            "coverage_pct": _safe_pct(bib_n, bib_declared),
            "detail_succeeded": bib_succeeded,
            "detail_failed": bib_failed,
            "max_page_seen": bib_max_page,
            "min_year": min(bib_years_valid) if bib_years_valid else None,
            "max_year": max(bib_years_valid) if bib_years_valid else None,
            "missing_fields": missing_bib,
        },
        "approved_studies": {
            "declared_header_total": app_declared,
            "scraped_count": app_n,
            "coverage_pct": _safe_pct(app_n, app_declared),
            "detail_succeeded": app_succeeded,
            "detail_failed": app_failed,
            "protocol_count": protocol_n,
            "protocol_pct": _safe_pct(protocol_n, app_n),
            "feasibility_count": feasibility_n,
            "feasibility_pct": _safe_pct(feasibility_n, app_n),
            "unspecified_type_count": app_n - protocol_n - feasibility_n,
            "min_year": min(app_years_valid) if app_years_valid else None,
            "max_year": max(app_years_valid) if app_years_valid else None,
            "missing_fields": missing_app,
            "missing_health_outcomes_pct": _safe_pct(missing_app["health_outcomes"], app_n),
        },
    }

    # 2. Enrichment Coverage
    enr_source_rows = enr_rows if enr_rows else bib_rows
    enr_total = len(enr_source_rows)
    with_abstract = sum(1 for r in enr_source_rows if str(r.get("enriched_abstract", "")).strip())
    with_oa_fulltext = sum(
        1 for r in enr_source_rows if _parse_bool(r.get("enriched_oa_fulltext_available"))
    )
    with_pmcid = sum(1 for r in enr_source_rows if str(r.get("enriched_pmcid", "")).strip())
    with_protocol_id = sum(
        1
        for r in enr_source_rows
        if str(r.get("all_extracted_protocol_ids_json", "")).strip() not in {"", "[]", "null"}
        or str(r.get("protocol_ids_cprd_native_json", "")).strip() not in {"", "[]", "null"}
    )
    source_counter = Counter(
        (str(r.get("enriched_source", "")).strip().lower() or "none")
        for r in enr_source_rows
    )
    fallback_rejected_raw = (enr_manifest.get("epmc_title_year_fallback") or {}).get("rejected")
    if fallback_rejected_raw is None:
        fallback_rejected_raw = enr_manifest.get(
            "title_year_fallback_rejected",
            enr_manifest.get("fallback_rejected_count"),
        )
    fallback_rejected_count = _parse_int(fallback_rejected_raw)
    if fallback_rejected_count is None:
        fallback_rejected_count = 0

    enrichment = {
        "available": bool(enr_rows),
        "total_records": enr_total,
        "with_abstract": with_abstract,
        "with_abstract_pct": _safe_pct(with_abstract, enr_total),
        "with_oa_fulltext": with_oa_fulltext,
        "with_oa_fulltext_pct": _safe_pct(with_oa_fulltext, enr_total),
        "with_pmcid": with_pmcid,
        "with_protocol_id_extracted": with_protocol_id,
        "with_protocol_id_pct": _safe_pct(with_protocol_id, enr_total),
        "source_breakdown": dict(source_counter),
        "fallback_rejected_count": fallback_rejected_count,
    }

    # 3. Normalise linkage pairs & synthesise or read protocol/bibliography linkage summaries
    app_type_by_ref = {
        str(r.get("study_reference_id", "")).strip(): _norm_study_type(r.get("study_type"))
        for r in app_rows
        if str(r.get("study_reference_id", "")).strip()
    }
    app_type_by_slug = {
        str(r.get("study_slug", "")).strip(): _norm_study_type(r.get("study_type"))
        for r in app_rows
        if str(r.get("study_slug", "")).strip()
    }
    app_year_by_ref = {
        str(r.get("study_reference_id", "")).strip(): _parse_int(r.get("approval_year"))
        for r in app_rows
        if str(r.get("study_reference_id", "")).strip()
    }
    app_year_by_slug = {
        str(r.get("study_slug", "")).strip(): _parse_int(r.get("approval_year"))
        for r in app_rows
        if str(r.get("study_slug", "")).strip()
    }
    bib_cls_map = {
        str(r.get("bibcite_id", "")).strip(): r
        for r in bib_cls_rows
        if str(r.get("bibcite_id", "")).strip()
    }

    link_pairs: list[dict[str, Any]] = []
    for raw_p in raw_link_pairs:
        p = dict(raw_p)
        bid = str(p.get("bibcite_id", "")).strip()
        slug = str(p.get("study_slug", "")).strip()
        ref = str(p.get("study_reference_id", "")).strip()
        stype = _norm_study_type(
            app_type_by_slug.get(slug) or app_type_by_ref.get(ref) or "Protocol"
        )
        origin = str(p.get("link_origin", "")).strip() or "internal_existing"
        ext_pid = str(p.get("external_pub_id", "")).strip()
        ctype = str(p.get("publication_content_type", "")).strip()
        if not ctype and bid in bib_cls_map:
            ctype = str(bib_cls_map[bid].get("publication_content_type", "")).strip()
        ctype = ctype or "original_research"
        is_res_raw = str(p.get("is_results_publication", "")).strip()
        if is_res_raw:
            is_res = _parse_bool(is_res_raw)
        elif bid in bib_cls_map:
            is_res = _parse_bool(bib_cls_map[bid].get("is_results_publication", "True"))
        else:
            is_res = ctype in _RESULTS_CONTENT_TYPES
        inc_raw = str(p.get("include_in_primary_adherence", "")).strip()
        if inc_raw:
            inc_primary = _parse_bool(inc_raw)
        else:
            inc_primary = stype == "Protocol" and is_res

        p["_link_origin"] = origin
        p["_external_pub_id"] = ext_pid
        p["_bibcite_id"] = bid
        p["_study_type"] = stype
        p["_content_type"] = ctype
        p["_is_results"] = is_res
        p["_include_in_primary"] = inc_primary
        link_pairs.append(p)

    link_pairs_by_id = {
        str(p.get("pair_id", "")).strip(): p
        for p in link_pairs
        if str(p.get("pair_id", "")).strip()
    }
    primary_pairs = [p for p in link_pairs if p["_include_in_primary"]]

    if (not proto_link_rows or has_unified) and app_rows:
        # In R2-R5 unified mode, protocol linkage uses primary results pairs for Protocols and all pairs for Feasibility Studies
        eval_pairs = [
            p for p in link_pairs
            if (p["_include_in_primary"] if p["_study_type"] == "Protocol" else True)
        ] if has_unified else link_pairs
        linked_by_slug: dict[str, list[dict[str, Any]]] = defaultdict(list)
        linked_by_ref: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for p in eval_pairs:
            if str(p.get("study_slug", "")).strip():
                linked_by_slug[str(p["study_slug"]).strip()].append(p)
            if str(p.get("study_reference_id", "")).strip():
                linked_by_ref[str(p["study_reference_id"]).strip()].append(p)
        proto_link_rows = []
        for r in app_rows:
            slug = str(r.get("study_slug", "")).strip()
            ref_id = str(r.get("study_reference_id", "")).strip()
            matches = linked_by_slug.get(slug) or linked_by_ref.get(ref_id) or []
            yr = _parse_int(r.get("approval_year"))
            lags = [_parse_float(m.get("lag_years")) for m in matches]
            lags_clean = [x for x in lags if x is not None]
            proto_link_rows.append(
                {
                    "study_slug": slug,
                    "study_reference_id": ref_id,
                    "study_type": r.get("study_type", ""),
                    "approval_year": str(yr) if yr is not None else "",
                    "is_linked": "true" if matches else "false",
                    "n_linked_publications": str(len(matches)),
                    "best_match_tier": _norm_tier(matches[0].get("match_tier")) if matches else "",
                    "min_lag_years": str(min(lags_clean)) if lags_clean else "",
                    "temporal_stratum": _app_temporal_stratum(yr),
                }
            )

    if (not bib_link_rows or has_unified) and bib_rows:
        linked_by_bib: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for p in link_pairs:
            bid = str(p.get("bibcite_id", "")).strip()
            if bid:
                linked_by_bib[bid].append(p)
        bib_link_rows = []
        for r in bib_rows:
            bid = str(r.get("bibcite_id", "")).strip()
            matches = linked_by_bib.get(bid, [])
            yr = _parse_int(r.get("publication_year"))
            bib_link_rows.append(
                {
                    "bibcite_id": bid,
                    "publication_year": str(yr) if yr is not None else "",
                    "is_linked": "true" if matches else "false",
                    "n_linked_protocols": str(len(matches)),
                    "best_match_tier": _norm_tier(matches[0].get("match_tier")) if matches else "",
                    "temporal_stratum": _bib_temporal_stratum(yr),
                }
            )

    # 4. Linkage & Temporal Stratification
    tier_counts = Counter(_norm_tier(p.get("match_tier")) for p in link_pairs)
    conf_counts = Counter(str(p.get("match_confidence", "")).strip().lower() or "unknown" for p in link_pairs)
    tie_flag_count = sum(1 for p in link_pairs if _parse_bool(p.get("tie_flag")))
    unique_linked_studies = len(
        {
            str(p.get("study_reference_id") or p.get("study_slug") or "").strip()
            for p in link_pairs
            if str(p.get("study_reference_id") or p.get("study_slug") or "").strip()
        }
    )
    unique_linked_bibs = len(
        {str(p.get("bibcite_id", "")).strip() for p in link_pairs if str(p.get("bibcite_id", "")).strip()}
    )

    # Approved studies stratification & Protocol vs Feasibility Study
    app_strata_stats: dict[str, dict[str, Any]] = {}
    proto_strata_stats: dict[str, dict[str, Any]] = {}
    for st in _APP_STRATA:
        app_strata_stats[st] = {"total": 0, "linked": 0, "linkage_rate_pct": 0.0}
        proto_strata_stats[st] = {"total": 0, "linked": 0, "linkage_rate_pct": 0.0}

    app_by_year: dict[int, dict[str, int]] = defaultdict(
        lambda: {"total": 0, "linked": 0, "protocol_total": 0, "protocol_linked": 0, "feasibility_total": 0, "feasibility_linked": 0}
    )
    proto_linked_total = 0
    proto_total_summary = 0
    feas_linked_total = 0
    feas_total_summary = 0
    app_linked_total = 0

    for row in proto_link_rows:
        yr = _parse_int(row.get("approval_year"))
        st = str(row.get("temporal_stratum", "")).strip() or _app_temporal_stratum(yr)
        if st not in app_strata_stats:
            st = _app_temporal_stratum(yr)
        linked = _parse_bool(row.get("is_linked"))
        stype = _norm_study_type(
            row.get("study_type")
            or app_type_by_slug.get(str(row.get("study_slug", "")).strip(), "")
            or app_type_by_ref.get(str(row.get("study_reference_id", "")).strip(), "")
        )

        app_strata_stats[st]["total"] += 1
        if linked:
            app_strata_stats[st]["linked"] += 1
            app_linked_total += 1

        if stype == "Protocol":
            proto_total_summary += 1
            proto_strata_stats[st]["total"] += 1
            if linked:
                proto_linked_total += 1
                proto_strata_stats[st]["linked"] += 1
        elif stype == "Feasibility Study":
            feas_total_summary += 1
            if linked:
                feas_linked_total += 1

        if yr is not None:
            app_by_year[yr]["total"] += 1
            if linked:
                app_by_year[yr]["linked"] += 1
            if stype == "Protocol":
                app_by_year[yr]["protocol_total"] += 1
                if linked:
                    app_by_year[yr]["protocol_linked"] += 1
            elif stype == "Feasibility Study":
                app_by_year[yr]["feasibility_total"] += 1
                if linked:
                    app_by_year[yr]["feasibility_linked"] += 1

    for st in _APP_STRATA:
        app_strata_stats[st]["linkage_rate_pct"] = _safe_pct(
            app_strata_stats[st]["linked"], app_strata_stats[st]["total"]
        )
        proto_strata_stats[st]["linkage_rate_pct"] = _safe_pct(
            proto_strata_stats[st]["linked"], proto_strata_stats[st]["total"]
        )

    # Bibliography stratification
    bib_strata_stats: dict[str, dict[str, Any]] = {
        st: {"total": 0, "linked": 0, "linkage_rate_pct": 0.0} for st in _BIB_STRATA
    }
    bib_by_year: dict[int, dict[str, int]] = defaultdict(lambda: {"total": 0, "linked": 0})
    bib_linked_total = 0

    for row in bib_link_rows:
        yr = _parse_int(row.get("publication_year"))
        st = str(row.get("temporal_stratum", "")).strip() or _bib_temporal_stratum(yr)
        if st not in bib_strata_stats:
            st = _bib_temporal_stratum(yr)
        linked = _parse_bool(row.get("is_linked"))

        bib_strata_stats[st]["total"] += 1
        if linked:
            bib_strata_stats[st]["linked"] += 1
            bib_linked_total += 1
        if yr is not None:
            bib_by_year[yr]["total"] += 1
            if linked:
                bib_by_year[yr]["linked"] += 1

    for st in _BIB_STRATA:
        bib_strata_stats[st]["linkage_rate_pct"] = _safe_pct(
            bib_strata_stats[st]["linked"], bib_strata_stats[st]["total"]
        )

    annual_approved = []
    for yr in sorted(app_by_year):
        d = app_by_year[yr]
        annual_approved.append(
            {
                "year": yr,
                "total": d["total"],
                "linked": d["linked"],
                "linkage_rate_pct": _safe_pct(d["linked"], d["total"]),
                "protocol_total": d["protocol_total"],
                "protocol_linked": d["protocol_linked"],
                "protocol_linkage_rate_pct": _safe_pct(d["protocol_linked"], d["protocol_total"]),
                "feasibility_total": d["feasibility_total"],
                "feasibility_linked": d["feasibility_linked"],
            }
        )

    annual_bibliography = []
    for yr in sorted(bib_by_year):
        d = bib_by_year[yr]
        annual_bibliography.append(
            {
                "year": yr,
                "total": d["total"],
                "linked": d["linked"],
                "linkage_rate_pct": _safe_pct(d["linked"], d["total"]),
            }
        )

    # 5. Publication Lag (pair-level & protocol-level min lag)
    lag_eval_pairs = primary_pairs if has_unified else link_pairs
    pair_lags_all: list[float] = []
    pair_lags_protocol: list[float] = []
    pair_lags_feasibility: list[float] = []
    for p in lag_eval_pairs:
        lag = _parse_float(p.get("lag_years"))
        if lag is None:
            py = _parse_int(p.get("pub_year"))
            ay = _parse_int(p.get("approval_year"))
            if py is not None and ay is not None:
                lag = float(py - ay)
        if lag is None:
            continue
        stype = p["_study_type"]
        pair_lags_all.append(lag)
        if stype == "Protocol":
            pair_lags_protocol.append(lag)
        elif stype == "Feasibility Study":
            pair_lags_feasibility.append(lag)

    proto_min_lags_all: list[float] = []
    proto_min_lags_protocol: list[float] = []
    for row in proto_link_rows:
        if not _parse_bool(row.get("is_linked")):
            continue
        ml = _parse_float(row.get("min_lag_years"))
        if ml is None:
            continue
        proto_min_lags_all.append(ml)
        if _norm_study_type(row.get("study_type")) == "Protocol":
            proto_min_lags_protocol.append(ml)

    lag = {
        "pair_level_all": _compute_lag_stats(pair_lags_all),
        "pair_level_protocol": _compute_lag_stats(pair_lags_protocol),
        "pair_level_feasibility": _compute_lag_stats(pair_lags_feasibility),
        "protocol_min_lag_all": _compute_lag_stats(proto_min_lags_all),
        "protocol_min_lag_protocol_only": _compute_lag_stats(proto_min_lags_protocol),
    }

    origin_counts_all = Counter(p["_link_origin"] for p in link_pairs)
    origin_counts_primary = Counter(p["_link_origin"] for p in primary_pairs)
    unique_linked_ext = len({p["_external_pub_id"] for p in link_pairs if p["_external_pub_id"]})
    proto_any_linked = len({
        str(p.get("study_reference_id") or p.get("study_slug") or "").strip()
        for p in link_pairs
        if p["_study_type"] == "Protocol" and str(p.get("study_reference_id") or p.get("study_slug") or "").strip()
    })

    linkage = {
        "accepted_pairs_total": len(link_pairs),
        "primary_results_pairs_total": len(primary_pairs),
        "excluded_non_results_pairs_total": sum(1 for p in link_pairs if not p["_is_results"]),
        "unique_linked_studies": unique_linked_studies,
        "unique_linked_publications": unique_linked_bibs,
        "unique_linked_external_publications": unique_linked_ext,
        "tie_flag_count": tie_flag_count,
        "tier3_candidates_count": len(tier3_rows),
        "link_origin_breakdown": {
            orig: {"all_pairs": origin_counts_all[orig], "primary_pairs": origin_counts_primary[orig]}
            for orig in _LINK_ORIGINS
        },
        "tier_breakdown": {
            t: {"count": tier_counts[t], "pct": _safe_pct(tier_counts[t], len(link_pairs))}
            for t in _TIERS
        },
        "confidence_breakdown": {
            "definite": conf_counts["definite"],
            "probable": conf_counts["probable"],
        },
        "approved_studies_overall": {
            "total": len(proto_link_rows),
            "linked": app_linked_total,
            "unlinked": len(proto_link_rows) - app_linked_total,
            "linkage_rate_pct": _safe_pct(app_linked_total, len(proto_link_rows)),
        },
        "protocols_overall": {
            "total": proto_total_summary,
            "linked": proto_linked_total,
            "unlinked": proto_total_summary - proto_linked_total,
            "linkage_rate_pct": _safe_pct(proto_linked_total, proto_total_summary),
        },
        "protocols_overall_all_items": {
            "total": proto_total_summary,
            "linked": proto_any_linked,
            "unlinked": proto_total_summary - proto_any_linked,
            "linkage_rate_pct": _safe_pct(proto_any_linked, proto_total_summary),
        },
        "feasibility_overall": {
            "total": feas_total_summary,
            "linked": feas_linked_total,
            "unlinked": feas_total_summary - feas_linked_total,
            "linkage_rate_pct": _safe_pct(feas_linked_total, feas_total_summary),
        },
        "bibliography_overall": {
            "total": len(bib_link_rows),
            "linked": bib_linked_total,
            "unlinked": len(bib_link_rows) - bib_linked_total,
            "linkage_rate_pct": _safe_pct(bib_linked_total, len(bib_link_rows)),
        },
        "approved_strata": app_strata_stats,
        "protocol_strata": proto_strata_stats,
        "bibliography_strata": bib_strata_stats,
    }

    # 6. Audit Summary (Baseline Internal + Scaled External Verification)
    audit = _extract_audit_summary(linkage_metrics)
    external_verification_audit = _extract_external_verification_audit(ext_verification_raw)

    # 7. Adherence Breakdown (Primary on Protocol results publications, Exploratory on Feasibility Study)
    adh_source_rows = adh_scores
    if adh_reconciled:
        adj_map = {
            str(r.get("pair_id", "")).strip(): r
            for r in adh_reconciled
            if str(r.get("pair_id", "")).strip()
        }
        adj_col_pairs = (
            ("d1_data_linkages", "adjudicated_d1"),
            ("d2_design_population", "adjudicated_d2"),
            ("d3_exposure", "adjudicated_d3"),
            ("d4_comparator", "adjudicated_d4"),
            ("d5_outcomes", "adjudicated_d5"),
            ("d6_methods", "adjudicated_d6"),
            ("overall_adherence", "adjudicated_overall"),
        )
        extra_r2_r4_cols = (
            "link_origin",
            "external_pub_id",
            "publication_content_type",
            "is_results_publication",
            "include_in_primary_adherence",
            "multiplicity_group_size",
            "drift_classification",
            "drift_rationale",
        )
        merged_adh: list[dict[str, str]] = []
        seen_pids: set[str] = set()
        for rec_row in adh_reconciled:
            pid = str(rec_row.get("pair_id", "")).strip()
            if pid:
                seen_pids.add(pid)
            updated = dict(rec_row)
            for pcol, acol in adj_col_pairs:
                aval = str(rec_row.get(acol, "")).strip()
                if aval:
                    updated[pcol] = aval
            if pid in link_pairs_by_id:
                lp = link_pairs_by_id[pid]
                if not str(updated.get("link_origin", "")).strip():
                    updated["link_origin"] = lp["_link_origin"]
                if not str(updated.get("external_pub_id", "")).strip():
                    updated["external_pub_id"] = lp["_external_pub_id"]
                if not str(updated.get("publication_content_type", "")).strip():
                    updated["publication_content_type"] = lp["_content_type"]
                if not str(updated.get("is_results_publication", "")).strip():
                    updated["is_results_publication"] = str(lp["_is_results"])
                if not str(updated.get("include_in_primary_adherence", "")).strip():
                    updated["include_in_primary_adherence"] = str(lp["_include_in_primary"])
            merged_adh.append(updated)

        for r in adh_scores:
            pid = str(r.get("pair_id", "")).strip()
            if pid and pid in seen_pids:
                continue
            if has_unified and pid not in link_pairs_by_id:
                continue
            updated = dict(r)
            if pid in link_pairs_by_id:
                lp = link_pairs_by_id[pid]
                if not str(updated.get("link_origin", "")).strip():
                    updated["link_origin"] = lp["_link_origin"]
                if not str(updated.get("external_pub_id", "")).strip():
                    updated["external_pub_id"] = lp["_external_pub_id"]
                if not str(updated.get("publication_content_type", "")).strip():
                    updated["publication_content_type"] = lp["_content_type"]
                if not str(updated.get("is_results_publication", "")).strip():
                    updated["is_results_publication"] = str(lp["_is_results"])
                if not str(updated.get("include_in_primary_adherence", "")).strip():
                    updated["include_in_primary_adherence"] = str(lp["_include_in_primary"])
            merged_adh.append(updated)
        adh_source_rows = merged_adh

    has_primary_flag = any(str(r.get("include_in_primary_adherence", "")).strip() for r in adh_source_rows)
    if has_primary_flag:
        proto_adh_rows = [
            r for r in adh_source_rows
            if _norm_study_type(r.get("study_type")) == "Protocol"
            and _parse_bool(r.get("include_in_primary_adherence"))
        ]
        proto_non_res_adh_rows = [
            r for r in adh_source_rows
            if _norm_study_type(r.get("study_type")) == "Protocol"
            and not _parse_bool(r.get("include_in_primary_adherence"))
        ]
    else:
        proto_adh_rows = [
            r for r in adh_source_rows if _norm_study_type(r.get("study_type")) == "Protocol"
        ]
        proto_non_res_adh_rows = []

    feas_adh_rows = [
        r for r in adh_source_rows if _norm_study_type(r.get("study_type")) == "Feasibility Study"
    ]
    depth_groups_proto: dict[str, list[dict[str, str]]] = {
        "full_text_oa": [],
        "abstract_only": [],
        "metadata_only": [],
    }
    for r in proto_adh_rows:
        depth_groups_proto[_norm_evidence_depth(r.get("evidence_depth"))].append(r)

    adh_by_pair = {
        str(r.get("pair_id", "")).strip(): r
        for r in adh_source_rows
        if str(r.get("pair_id", "")).strip()
    }

    adherence = {
        "total_pairs_scored": len(adh_source_rows),
        "protocol_pairs_count": len(proto_adh_rows),
        "protocol_excluded_non_results_count": len(proto_non_res_adh_rows),
        "feasibility_pairs_count": len(feas_adh_rows),
        "all_pairs": _compute_adherence_breakdown(adh_source_rows),
        "protocol_primary": _compute_adherence_breakdown(proto_adh_rows),
        "feasibility_exploratory": _compute_adherence_breakdown(feas_adh_rows),
        "protocol_by_evidence_depth": {
            depth: {
                "count": len(grp),
                "pct_of_protocol_pairs": _safe_pct(len(grp), len(proto_adh_rows)),
                **_compute_adherence_breakdown(grp),
            }
            for depth, grp in depth_groups_proto.items()
        },
    }

    # 8. Inter-Rater Agreement
    agreement = _extract_agreement_summary(adherence_summary, adh_reconciled)

    # 9. R1-R4 Syntheses (Tier 1B Audit, Classification, External Discovery, Multiplicity)
    t1b_disp = Counter(str(r.get("disposition", "")).strip() for r in t1b_audit_rows)
    tier1b_audit = {
        "available": bool(t1b_audit_rows),
        "total_evaluated": len(t1b_audit_rows),
        "removed_cross_format_collision": t1b_disp["removed_cross_format_collision"],
        "retained_same_format_valid": t1b_disp["retained_same_format_valid"],
        "retained_cross_format_corroborated": t1b_disp["retained_cross_format_corroborated"],
    }

    bib_ct_counts = Counter(
        str(r.get("publication_content_type", "")).strip() or "original_research"
        for r in bib_cls_rows
    )
    classification = {
        "available": bool(bib_cls_rows),
        "total_classified": len(bib_cls_rows),
        "results_publications_count": sum(1 for r in bib_cls_rows if _parse_bool(r.get("is_results_publication"))),
        "non_results_count": sum(1 for r in bib_cls_rows if not _parse_bool(r.get("is_results_publication"))),
        "by_content_type": {ct: bib_ct_counts[ct] for ct in _CONTENT_TYPES},
    }

    ext_discovery_rows = _build_external_discovery_rows(
        ext_status_rows=ext_status_rows,
        ext_hits_rows=ext_hits_rows,
        bib_cls_rows=bib_cls_rows,
    )
    ext_disc_map = {(r["category"], r["metric"]): int(r["count"]) for r in ext_discovery_rows}
    external_search = {
        "available": bool(ext_status_rows or ext_hits_rows),
        "target_unmatched_protocols": ext_disc_map.get(("search_coverage", "target_unmatched_protocols"), 0),
        "both_apis_ok": ext_disc_map.get(("search_coverage", "both_apis_ok"), 0),
        "validated_hits_total": ext_disc_map.get(("hit_yield", "validated_hits_total"), 0),
        "recovered_internal_hits": ext_disc_map.get(("hit_yield", "recovered_internal_hits"), 0),
        "external_outside_bibliography_hits": ext_disc_map.get(("hit_yield", "external_outside_bibliography_hits"), 0),
        "external_included_results_hits": ext_disc_map.get(("hit_yield", "external_included_results_hits"), 0),
        "external_excluded_non_research_hits": ext_disc_map.get(("hit_yield", "external_excluded_non_research_hits"), 0),
        "excluded_by_type": {
            ct: ext_disc_map.get(("external_excluded_by_type", f"excluded_{ct}"), 0)
            for ct in (
                "erratum_corrigendum",
                "conference_poster_abstract",
                "preprint",
                "published_protocol",
                "letter_comment_editorial",
            )
        },
    }

    effective_proto_adh_summary = (
        proto_adh_summary_csv
        if proto_adh_summary_csv
        else _synthesise_protocol_adherence_summary(proto_adh_rows, app_year_by_slug, app_year_by_ref)
    )
    multiplicity = _compute_multiplicity_summary(effective_proto_adh_summary, proto_adh_rows)

    cohort_flow_rows = _build_cohort_flow_rows(
        app_rows=app_rows,
        bib_rows=bib_rows,
        bib_cls_rows=bib_cls_rows,
        link_pairs=link_pairs,
        adh_by_pair=adh_by_pair,
        proto_adh_summary_rows=effective_proto_adh_summary,
        ext_hits_rows=ext_hits_rows,
        t1b_audit_rows=t1b_audit_rows,
        r2_r5_enabled=r2_r5_enabled,
    )
    denominator_sensitivity_rows = _build_denominator_sensitivity_rows(
        app_rows=app_rows,
        link_pairs=link_pairs,
        adh_by_pair=adh_by_pair,
    )
    multiplicity_sensitivity_rows = _build_multiplicity_sensitivity_rows(
        proto_adh_rows=proto_adh_rows,
        proto_adh_summary_rows=effective_proto_adh_summary,
    )

    return {
        "generated_utc": utc_now_iso(),
        "r2_r5_enabled": r2_r5_enabled,
        "extraction": extraction,
        "enrichment": enrichment,
        "temporal": {
            "annual_approved_studies": annual_approved,
            "annual_bibliography": annual_bibliography,
        },
        "linkage": linkage,
        "lag": lag,
        "audit": audit,
        "external_verification_audit": external_verification_audit,
        "adherence": adherence,
        "agreement": agreement,
        "tier1b_audit": tier1b_audit,
        "classification": classification,
        "external_search": external_search,
        "multiplicity": multiplicity,
        "tables": {
            "cohort_flow_reconciliation": cohort_flow_rows,
            "denominator_sensitivity": denominator_sensitivity_rows,
            "multiplicity_sensitivity": multiplicity_sensitivity_rows,
            "external_discovery_summary": ext_discovery_rows,
        },
    }


def build_coverage_rows(summary: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten key coverage, linkage, lag, and adherence stats into CSV rows."""
    rows: list[dict[str, Any]] = []

    def _add(
        section: str,
        metric: str,
        stratum: str,
        num: Any,
        denom: Any,
        pct: Any,
        notes: str = "",
    ) -> None:
        rows.append(
            {
                "section": section,
                "metric": metric,
                "stratum": stratum,
                "numerator": "" if num is None else str(num),
                "denominator": "" if denom is None else str(denom),
                "percentage": "" if pct is None else f"{float(pct):.1f}",
                "notes": notes,
            }
        )

    ext_bib = summary["extraction"]["bibliography"]
    ext_app = summary["extraction"]["approved_studies"]
    _add(
        "extraction",
        "bibliography_coverage",
        "all",
        ext_bib["scraped_count"],
        ext_bib["declared_header_total"],
        ext_bib["coverage_pct"],
        f"detail_succeeded={ext_bib['detail_succeeded']}; detail_failed={ext_bib['detail_failed']}",
    )
    _add(
        "extraction",
        "approved_studies_coverage",
        "all",
        ext_app["scraped_count"],
        ext_app["declared_header_total"],
        ext_app["coverage_pct"],
        f"protocols={ext_app['protocol_count']}; feasibility={ext_app['feasibility_count']}",
    )
    _add(
        "extraction",
        "approved_study_type",
        "Protocol",
        ext_app["protocol_count"],
        ext_app["scraped_count"],
        ext_app["protocol_pct"],
    )
    _add(
        "extraction",
        "approved_study_type",
        "Feasibility Study",
        ext_app["feasibility_count"],
        ext_app["scraped_count"],
        ext_app["feasibility_pct"],
    )
    _add(
        "extraction",
        "missing_health_outcomes",
        "approved_studies",
        ext_app["missing_fields"]["health_outcomes"],
        ext_app["scraped_count"],
        ext_app["missing_health_outcomes_pct"],
    )

    enr = summary["enrichment"]
    _add(
        "enrichment",
        "abstract_resolved",
        "all_bibliography",
        enr["with_abstract"],
        enr["total_records"],
        enr["with_abstract_pct"],
    )
    _add(
        "enrichment",
        "oa_fulltext_available",
        "all_bibliography",
        enr["with_oa_fulltext"],
        enr["total_records"],
        enr["with_oa_fulltext_pct"],
    )
    _add(
        "enrichment",
        "protocol_id_extracted",
        "all_bibliography",
        enr["with_protocol_id_extracted"],
        enr["total_records"],
        enr["with_protocol_id_pct"],
    )

    lnk = summary["linkage"]
    _add(
        "linkage",
        "approved_studies_linked",
        "all",
        lnk["approved_studies_overall"]["linked"],
        lnk["approved_studies_overall"]["total"],
        lnk["approved_studies_overall"]["linkage_rate_pct"],
    )
    _add(
        "linkage",
        "approved_protocols_linked",
        "Protocol",
        lnk["protocols_overall"]["linked"],
        lnk["protocols_overall"]["total"],
        lnk["protocols_overall"]["linkage_rate_pct"],
    )
    _add(
        "linkage",
        "approved_feasibility_linked",
        "Feasibility Study",
        lnk["feasibility_overall"]["linked"],
        lnk["feasibility_overall"]["total"],
        lnk["feasibility_overall"]["linkage_rate_pct"],
    )
    _add(
        "linkage",
        "bibliography_linked",
        "all",
        lnk["bibliography_overall"]["linked"],
        lnk["bibliography_overall"]["total"],
        lnk["bibliography_overall"]["linkage_rate_pct"],
    )
    for st in _APP_STRATA:
        s = lnk["protocol_strata"][st]
        _add("linkage_protocol_stratum", "protocols_linked", st, s["linked"], s["total"], s["linkage_rate_pct"])
    for st in _BIB_STRATA:
        s = lnk["bibliography_strata"][st]
        _add("linkage_bib_stratum", "bibliography_linked", st, s["linked"], s["total"], s["linkage_rate_pct"])
    for tier in _TIERS:
        tb = lnk["tier_breakdown"][tier]
        _add("linkage_tier", "accepted_pairs", tier, tb["count"], lnk["accepted_pairs_total"], tb["pct"])

    adh = summary["adherence"]
    p_prim = adh["protocol_primary"]
    for depth in ("full_text_oa", "abstract_only", "metadata_only"):
        d = adh["protocol_by_evidence_depth"][depth]
        _add(
            "adherence_depth",
            "protocol_pairs",
            depth,
            d["count"],
            adh["protocol_pairs_count"],
            d["pct_of_protocol_pairs"],
        )
    for cls in _ADHERENCE_CLASSES:
        _add(
            "adherence_overall",
            "protocol_overall_adherence",
            cls,
            p_prim["overall_counts"][cls],
            p_prim["total"],
            p_prim["overall_pct_all"][cls],
        )

    if summary.get("r2_r5_enabled"):
        orig_bd = lnk.get("link_origin_breakdown", {})
        for orig in _LINK_ORIGINS:
            ob = orig_bd.get(orig, {})
            _add(
                "linkage_origin",
                "primary_results_pairs",
                orig,
                ob.get("primary_pairs", 0),
                lnk.get("primary_results_pairs_total", 0),
                _safe_pct(ob.get("primary_pairs", 0), lnk.get("primary_results_pairs_total", 0)),
            )
        t1b = summary.get("tier1b_audit", {})
        if t1b.get("available"):
            _add(
                "tier1b_audit",
                "collisions_removed",
                "cross_format",
                t1b.get("removed_cross_format_collision", 0),
                t1b.get("total_evaluated", 0),
                _safe_pct(t1b.get("removed_cross_format_collision", 0), t1b.get("total_evaluated", 0)),
            )
        mult = summary.get("multiplicity", {})
        n_proto_u = mult.get("unique_protocols_n", 0)
        for cls in _ADHERENCE_CLASSES:
            ub = mult.get("union_overall", {}).get(cls, {})
            _add("multiplicity_union", "protocol_union_adherence", cls, ub.get("count", 0), n_proto_u, ub.get("pct", 0.0))
        for ds in _PROTOCOL_DRIFT_STATUSES:
            db = mult.get("protocol_drift_status", {}).get(ds, {})
            _add("multiplicity_drift", "protocol_drift_status", ds, db.get("count", 0), n_proto_u, db.get("pct", 0.0))

    return rows


def _fmt_int(n: int | None) -> str:
    if n is None:
        return "0"
    return f"{n:,}"


def _fmt_lag_summary(lag_block: dict[str, Any]) -> str:
    if not lag_block or not lag_block.get("n"):
        return "0 (not available)"
    return (
        f"{lag_block['median']:.1f} years (IQR {lag_block['q25']:.1f} to "
        f"{lag_block['q75']:.1f}; range {lag_block['min']:.1f} to {lag_block['max']:.1f})"
    )


def build_evidence_matrix(summary: dict[str, Any]) -> dict[str, Any]:
    """Build evidence_matrix.json with top-level locked_metrics for verify_numbers.py."""
    ext_bib = summary["extraction"]["bibliography"]
    ext_app = summary["extraction"]["approved_studies"]
    enr = summary["enrichment"]
    lnk = summary["linkage"]
    lag_proto = summary["lag"]["protocol_min_lag_protocol_only"]
    if not lag_proto.get("n"):
        lag_proto = summary["lag"]["pair_level_all"]
    audit = summary["audit"]
    adh = summary["adherence"]
    p_prim = adh["protocol_primary"]
    depths = adh["protocol_by_evidence_depth"]
    agr = summary["agreement"]

    locked_metrics: list[dict[str, str]] = [
        {"label": "Bibliography records extracted", "value": _fmt_int(ext_bib["scraped_count"])},
        {"label": "Bibliography declared header total", "value": _fmt_int(ext_bib["declared_header_total"])},
        {"label": "Bibliography extraction coverage", "value": f"{ext_bib['coverage_pct']:.1f}%"},
        {"label": "Approved studies extracted", "value": _fmt_int(ext_app["scraped_count"])},
        {"label": "Approved studies declared header total", "value": _fmt_int(ext_app["declared_header_total"])},
        {"label": "Approved studies extraction coverage", "value": f"{ext_app['coverage_pct']:.1f}%"},
        {"label": "Approved protocol records", "value": f"{_fmt_int(ext_app['protocol_count'])} ({ext_app['protocol_pct']:.1f}%)"},
        {"label": "Approved feasibility studies", "value": f"{_fmt_int(ext_app['feasibility_count'])} ({ext_app['feasibility_pct']:.1f}%)"},
        {"label": "Approved studies missing health outcomes", "value": f"{_fmt_int(ext_app['missing_fields']['health_outcomes'])} ({ext_app['missing_health_outcomes_pct']:.1f}%)"},
        {"label": "Bibliography enriched with abstract", "value": f"{_fmt_int(enr['with_abstract'])} ({enr['with_abstract_pct']:.1f}%)"},
        {"label": "Bibliography with OA full text", "value": f"{_fmt_int(enr['with_oa_fulltext'])} ({enr['with_oa_fulltext_pct']:.1f}%)"},
        {"label": "Title-year fallback candidates rejected", "value": _fmt_int(enr["fallback_rejected_count"])},
        {"label": "Accepted linked protocol-publication pairs", "value": _fmt_int(lnk["accepted_pairs_total"])},
        {"label": "Tier 1A exact protocol ID pairs", "value": f"{_fmt_int(lnk['tier_breakdown']['Tier 1A']['count'])} ({lnk['tier_breakdown']['Tier 1A']['pct']:.1f}%)"},
        {"label": "Tier 1B normalised protocol ID pairs", "value": f"{_fmt_int(lnk['tier_breakdown']['Tier 1B']['count'])} ({lnk['tier_breakdown']['Tier 1B']['pct']:.1f}%)"},
        {"label": "Tier 2A title and author pairs", "value": f"{_fmt_int(lnk['tier_breakdown']['Tier 2A']['count'])} ({lnk['tier_breakdown']['Tier 2A']['pct']:.1f}%)"},
        {"label": "Tier 2B near-exact title pairs", "value": f"{_fmt_int(lnk['tier_breakdown']['Tier 2B']['count'])} ({lnk['tier_breakdown']['Tier 2B']['pct']:.1f}%)"},
        {"label": "Tier 3 borderline unlinked candidates", "value": _fmt_int(lnk["tier3_candidates_count"])},
        {"label": "Approved studies linked overall", "value": f"{_fmt_int(lnk['approved_studies_overall']['linked'])} ({lnk['approved_studies_overall']['linkage_rate_pct']:.1f}%)"},
        {"label": "Approved protocols linked overall", "value": f"{_fmt_int(lnk['protocols_overall']['linked'])} ({lnk['protocols_overall']['linkage_rate_pct']:.1f}%)"},
        {
            "label": "Approved protocols linked 2015-2021",
            "value": f"{_fmt_int(lnk['protocol_strata']['2015_2021']['linked'])} ({lnk['protocol_strata']['2015_2021']['linkage_rate_pct']:.1f}%)",
        },
        {"label": "Approved feasibility studies linked", "value": f"{_fmt_int(lnk['feasibility_overall']['linked'])} ({lnk['feasibility_overall']['linkage_rate_pct']:.1f}%)"},
        {"label": "Bibliography publications linked overall", "value": f"{_fmt_int(lnk['bibliography_overall']['linked'])} ({lnk['bibliography_overall']['linkage_rate_pct']:.1f}%)"},
        {
            "label": "Bibliography publications linked 2015-2024",
            "value": f"{_fmt_int(lnk['bibliography_strata']['2015_2024']['linked'])} ({lnk['bibliography_strata']['2015_2024']['linkage_rate_pct']:.1f}%)",
        },
        {"label": "Protocol-to-publication median lag", "value": _fmt_lag_summary(lag_proto)},
        {"label": "Primary protocol pairs evaluated for adherence", "value": _fmt_int(adh["protocol_pairs_count"])},
        {"label": "Exploratory feasibility pairs evaluated for adherence", "value": _fmt_int(adh["feasibility_pairs_count"])},
        {"label": "Protocol pairs with full-text OA", "value": f"{_fmt_int(depths['full_text_oa']['count'])} ({depths['full_text_oa']['pct_of_protocol_pairs']:.1f}%)"},
        {"label": "Protocol pairs with abstract only", "value": f"{_fmt_int(depths['abstract_only']['count'])} ({depths['abstract_only']['pct_of_protocol_pairs']:.1f}%)"},
        {"label": "Protocol pairs metadata only", "value": f"{_fmt_int(depths['metadata_only']['count'])} ({depths['metadata_only']['pct_of_protocol_pairs']:.1f}%)"},
        {"label": "Protocol overall adherence aligned", "value": f"{_fmt_int(p_prim['overall_counts']['aligned'])} ({p_prim['overall_pct_all']['aligned']:.1f}%)"},
        {"label": "Protocol overall adherence partially aligned", "value": f"{_fmt_int(p_prim['overall_counts']['partially_aligned'])} ({p_prim['overall_pct_all']['partially_aligned']:.1f}%)"},
        {"label": "Protocol overall adherence discrepant", "value": f"{_fmt_int(p_prim['overall_counts']['discrepant'])} ({p_prim['overall_pct_all']['discrepant']:.1f}%)"},
        {"label": "Protocol overall adherence unverifiable", "value": f"{_fmt_int(p_prim['overall_counts']['unverifiable'])} ({p_prim['overall_pct_all']['unverifiable']:.1f}%)"},
    ]

    if audit.get("available"):
        locked_metrics.append({"label": "Linkage audit sample size", "value": _fmt_int(audit.get("sample_total"))})
        ipw_p = audit.get("ipw_precision", {})
        ipw_r = audit.get("ipw_recall", {})
        if ipw_p.get("pct") is not None:
            val = f"{ipw_p['pct']:.1f}%"
            if ipw_p.get("ci_low_pct") is not None and ipw_p.get("ci_high_pct") is not None:
                val += f" ({ipw_p['ci_low_pct']:.1f}% to {ipw_p['ci_high_pct']:.1f}%)"
            locked_metrics.append({"label": "IPW overall linkage precision", "value": val})
        if ipw_r.get("pct") is not None:
            val = f"{ipw_r['pct']:.1f}%"
            if ipw_r.get("ci_low_pct") is not None and ipw_r.get("ci_high_pct") is not None:
                val += f" ({ipw_r['ci_low_pct']:.1f}% to {ipw_r['ci_high_pct']:.1f}%)"
            locked_metrics.append({"label": "IPW overall linkage recall", "value": val})
        for code, lbl in (
            ("A", "Stratum A Tier 1 FP rate"),
            ("B", "Stratum B Tier 2 FP rate"),
            ("C", "Stratum C protocol FN rate"),
            ("D", "Stratum D bibliography FN rate"),
        ):
            s = audit["strata"].get(code, {})
            if s.get("pct") is not None:
                val = f"{s['pct']:.1f}%"
                if s.get("ci_low_pct") is not None and s.get("ci_high_pct") is not None:
                    val += f" ({s['ci_low_pct']:.1f}% to {s['ci_high_pct']:.1f}%)"
                locked_metrics.append({"label": lbl, "value": val})

    if agr.get("available"):
        locked_metrics.append({"label": "Adherence independent review sample size", "value": _fmt_int(agr.get("sample_n"))})
        ov = agr.get("overall", {})
        if ov.get("agreement_pct") is not None:
            locked_metrics.append({"label": "Overall adherence inter-rater agreement", "value": f"{ov['agreement_pct']:.1f}%"})
        if ov.get("cohens_kappa") is not None:
            locked_metrics.append({"label": "Overall adherence Cohen kappa", "value": f"{ov['cohens_kappa']:.3f}"})

    if summary.get("r2_r5_enabled"):
        t1b = summary.get("tier1b_audit", {})
        orig_bd = lnk.get("link_origin_breakdown", {})
        ext_pairs_n = sum(
            orig_bd.get(o, {}).get("primary_pairs", 0)
            for o in ("external_epmc", "external_openalex", "external_epmc_openalex")
        )
        rec_int_n = orig_bd.get("internal_recovered", {}).get("primary_pairs", 0)
        mult = summary.get("multiplicity", {})
        uo = mult.get("union_overall", {})
        wo = mult.get("worst_overall", {})
        pds = mult.get("protocol_drift_status", {})
        pdc = mult.get("pair_drift_classification", {})
        ext_audit = summary.get("external_verification_audit", {})

        locked_metrics.extend(
            [
                {"label": "Tier 1B collisions removed", "value": _fmt_int(t1b.get("removed_cross_format_collision", 0))},
                {"label": "Internal recovered links", "value": _fmt_int(rec_int_n)},
                {"label": "External results pairs", "value": _fmt_int(ext_pairs_n)},
                {"label": "Non-results items excluded from primary adherence", "value": _fmt_int(lnk.get("excluded_non_results_pairs_total", 0))},
                {"label": "Unique protocols with results publications", "value": _fmt_int(mult.get("unique_protocols_n", 0))},
                {"label": "Multi-paper protocols", "value": f"{_fmt_int(mult.get('multi_paper_protocols_n', 0))} ({mult.get('multi_paper_pct', 0.0):.1f}%)"},
                {"label": "Protocol union adherence aligned", "value": f"{_fmt_int(uo.get('aligned', {}).get('count', 0))} ({uo.get('aligned', {}).get('pct', 0.0):.1f}%)"},
                {"label": "Protocol union adherence partially aligned", "value": f"{_fmt_int(uo.get('partially_aligned', {}).get('count', 0))} ({uo.get('partially_aligned', {}).get('pct', 0.0):.1f}%)"},
                {"label": "Protocol union adherence discrepant", "value": f"{_fmt_int(uo.get('discrepant', {}).get('count', 0))} ({uo.get('discrepant', {}).get('pct', 0.0):.1f}%)"},
                {"label": "Protocol worst-pair discrepant", "value": f"{_fmt_int(wo.get('discrepant', {}).get('count', 0))} ({wo.get('discrepant', {}).get('pct', 0.0):.1f}%)"},
                {"label": "Protocol true drift status", "value": f"{_fmt_int(pds.get('true_protocol_drift', {}).get('count', 0))} ({pds.get('true_protocol_drift', {}).get('pct', 0.0):.1f}%)"},
                {"label": "Pair-level true protocol drift", "value": f"{_fmt_int(pdc.get('true_protocol_drift', {}).get('count', 0))} ({pdc.get('true_protocol_drift', {}).get('pct', 0.0):.1f}%)"},
                {"label": "Pair-level preparatory or sub-study", "value": f"{_fmt_int(pdc.get('preparatory_or_substudy', {}).get('count', 0))} ({pdc.get('preparatory_or_substudy', {}).get('pct', 0.0):.1f}%)"},
            ]
        )
        if ext_audit.get("available"):
            locked_metrics.append({"label": "External verification audit sample size", "value": _fmt_int(ext_audit.get("sample_n"))})
            if ext_audit.get("precision_pct") is not None:
                val = f"{ext_audit['precision_pct']:.1f}%"
                if ext_audit.get("ci_low_pct") is not None and ext_audit.get("ci_high_pct") is not None:
                    val += f" ({ext_audit['ci_low_pct']:.1f}% to {ext_audit['ci_high_pct']:.1f}%)"
                locked_metrics.append({"label": "External verification audit precision", "value": val})

    return {
        **summary,
        "locked_metrics": locked_metrics,
    }


def _apply_theme(theme_mod: Any) -> dict[str, str]:
    if theme_mod is not None:
        theme_mod.apply_brummie_theme(base_font_size=9.0, dpi=300)
        return dict(theme_mod.OKABE_ITO)
    plt.rcParams.update(
        {
            "figure.dpi": 300,
            "savefig.dpi": 300,
            "figure.facecolor": "white",
            "axes.facecolor": "white",
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.grid": True,
            "axes.grid.axis": "y",
            "grid.alpha": 0.4,
            "font.size": 9.0,
            "svg.fonttype": "none",
        }
    )
    return dict(_FALLBACK_OKABE_ITO)


def _save_fig(fig: plt.Figure, stem: Path, theme_mod: Any) -> tuple[Path, Path]:
    stem.parent.mkdir(parents=True, exist_ok=True)
    if theme_mod is not None:
        saved = theme_mod.save_publication_figure(fig, stem, dpi=300, formats=("png", "svg"))
        return Path(saved[0]), Path(saved[1])
    png_path = stem.with_suffix(".png")
    svg_path = stem.with_suffix(".svg")
    fig.savefig(png_path, dpi=300, bbox_inches="tight", facecolor="white")
    fig.savefig(svg_path, dpi=300, bbox_inches="tight", facecolor="white")
    return png_path, svg_path


def _plot_panel_label(ax: plt.Axes, letter: str, theme_mod: Any) -> None:
    if theme_mod is not None:
        theme_mod.add_panel_label(ax, letter, x=-0.18, y=1.12)
    else:
        ax.text(-0.18, 1.12, letter, transform=ax.transAxes, fontsize=11.5, fontweight="bold", va="top", ha="left")


def _plot_fig1_temporal(summary: dict[str, Any], out_stem: Path, theme_mod: Any, colors: dict[str, str]) -> tuple[Path, Path]:
    bib_ann = {d["year"]: d for d in summary["temporal"]["annual_bibliography"]}
    app_ann = {d["year"]: d for d in summary["temporal"]["annual_approved_studies"]}

    all_years = sorted(set(bib_ann) | set(app_ann))
    fig, (ax_a, ax_b) = plt.subplots(
        2,
        1,
        figsize=(7.4, 5.8),
        gridspec_kw={"height_ratios": [1.15, 1.0]},
    )

    if all_years:
        x = np.arange(len(all_years), dtype=float)
        bib_counts = [bib_ann.get(y, {}).get("total", 0) for y in all_years]
        proto_counts = [app_ann.get(y, {}).get("protocol_total", 0) for y in all_years]
        feas_counts = [app_ann.get(y, {}).get("feasibility_total", 0) for y in all_years]

        w = 0.38
        ax_a.bar(x - w / 2, bib_counts, width=w, color=colors["blue"], label="CPRD Bibliography Publications")
        ax_a.bar(x + w / 2, proto_counts, width=w, color=colors["vermilion"], label="Approved Studies: Protocol")
        ax_a.bar(
            x + w / 2,
            feas_counts,
            width=w,
            bottom=proto_counts,
            color=colors["orange"],
            label="Approved Studies: Feasibility Study",
        )
        if 2015 in all_years:
            idx_2015 = all_years.index(2015)
            ax_a.axvline(idx_2015 - 0.5, color=colors["charcoal"], linestyle="--", linewidth=0.9)
            ax_a.text(
                idx_2015 - 0.35,
                ax_a.get_ylim()[1] * 0.94,
                "Approved Studies Archive (2015+)",
                fontsize=7.5,
                color=colors["charcoal"],
                va="top",
            )

        step = 1 if len(all_years) <= 16 else max(2, len(all_years) // 12)
        tick_pos = x[::step]
        tick_lbl = [str(all_years[i]) for i in range(0, len(all_years), step)]
        ax_a.set_xticks(tick_pos)
        ax_a.set_xticklabels(tick_lbl, rotation=35 if len(all_years) > 10 else 0, ha="right" if len(all_years) > 10 else "center")
        ax_a.set_ylabel("Annual Record Count")
        ax_a.set_title("Annual Extraction Volume: CPRD Bibliography vs Approved Studies", pad=8)
        ax_a.legend(loc="upper left", fontsize=8.0)
    else:
        ax_a.text(0.5, 0.5, "No temporal data available", ha="center", va="center", transform=ax_a.transAxes)
    _plot_panel_label(ax_a, "A", theme_mod)

    app_years = sorted(app_ann)
    if app_years:
        xa = np.arange(len(app_years), dtype=float)
        rates = [app_ann[y]["linkage_rate_pct"] for y in app_years]
        bar_cols = [colors["sky"] if y >= 2025 else colors["green"] for y in app_years]
        bars = ax_b.bar(xa, rates, width=0.58, color=bar_cols)
        for xi, y, b in zip(xa, app_years, bars):
            d = app_ann[y]
            ax_b.text(
                xi,
                b.get_height() + 2.0,
                f"{d['linkage_rate_pct']:.1f}%\n({d['linked']}/{d['total']})",
                ha="center",
                va="bottom",
                fontsize=7.2,
                color=colors["charcoal"],
            )
        recent_idxs = [i for i, y in enumerate(app_years) if y >= 2025]
        if recent_idxs:
            ax_b.axvspan(min(recent_idxs) - 0.45, max(recent_idxs) + 0.45, color=colors["sky"], alpha=0.14)
        ax_b.set_xticks(xa)
        ax_b.set_xticklabels([str(y) for y in app_years])
        ax_b.set_ylim(0, max(108.0, max(rates) + 18.0))
        ax_b.set_ylabel("Linked to Publication (%)")
        ax_b.set_xlabel("Approval Year")
        ax_b.set_title("Approved Study Publication Linkage Rate by Approval Year", pad=8)
    else:
        ax_b.text(0.5, 0.5, "No approved study years available", ha="center", va="center", transform=ax_b.transAxes)
    _plot_panel_label(ax_b, "B", theme_mod)

    fig.tight_layout(h_pad=1.6)
    saved = _save_fig(fig, out_stem, theme_mod)
    plt.close(fig)
    return saved


def _plot_fig2_funnel(summary: dict[str, Any], out_stem: Path, theme_mod: Any, colors: dict[str, str]) -> tuple[Path, Path]:
    ext_app = summary["extraction"]["approved_studies"]
    ext_bib = summary["extraction"]["bibliography"]
    enr = summary["enrichment"]
    lnk = summary["linkage"]
    audit = summary["audit"]

    fig, (ax_a, ax_b) = plt.subplots(
        1,
        2,
        figsize=(7.8, 4.6),
        gridspec_kw={"width_ratios": [1.18, 1.0]},
    )

    stages = [
        ("Approved Studies Extracted", ext_app["scraped_count"], colors["blue"]),
        ("Bibliography Extracted", ext_bib["scraped_count"], colors["blue"]),
        ("Bibliography w/ Abstract", enr["with_abstract"], colors["sky"]),
        ("Bibliography w/ OA Full Text", enr["with_oa_fulltext"], colors["sky"]),
        ("Linked Pairs: Tier 1A", lnk["tier_breakdown"]["Tier 1A"]["count"], colors["green"]),
        ("Linked Pairs: Tier 1B", lnk["tier_breakdown"]["Tier 1B"]["count"], colors["green"]),
        ("Linked Pairs: Tier 2A", lnk["tier_breakdown"]["Tier 2A"]["count"], colors["orange"]),
        ("Linked Pairs: Tier 2B", lnk["tier_breakdown"]["Tier 2B"]["count"], colors["orange"]),
    ]
    if summary.get("r2_r5_enabled"):
        orig_bd = lnk.get("link_origin_breakdown", {})
        rec_n = orig_bd.get("internal_recovered", {}).get("all_pairs", 0)
        ext_n = sum(
            orig_bd.get(o, {}).get("all_pairs", 0)
            for o in ("external_epmc", "external_openalex", "external_epmc_openalex")
        )
        stages.append(("Recovered Internal Pairs", rec_n, colors["purple"]))
        stages.append(("External Results Pairs", ext_n, colors["purple"]))
    stages.append(("Tier 3 Unlinked Candidates", lnk["tier3_candidates_count"], colors["grey"]))
    labels = [s[0] for s in stages][::-1]
    vals = [s[1] for s in stages][::-1]
    bar_cols = [s[2] for s in stages][::-1]
    y_pos = np.arange(len(labels), dtype=float)

    ax_a.barh(y_pos, vals, color=bar_cols, height=0.66)
    max_val = max(vals) if vals and max(vals) > 0 else 1
    ax_a.set_xlim(0, max_val * 1.24)
    for yi, v in zip(y_pos, vals):
        ax_a.text(v + max_val * 0.02, yi, f"{v:,}", va="center", ha="left", fontsize=8.0, color=colors["charcoal"])
    ax_a.set_yticks(y_pos)
    ax_a.set_yticklabels(labels)
    ax_a.grid(axis="x", linestyle="--", alpha=0.4)
    ax_a.grid(axis="y", visible=False)
    ax_a.set_xlabel("Record / Pair Count")
    ax_a.set_title("Pipeline Extraction, Enrichment & Linkage Yield", pad=8)
    _plot_panel_label(ax_a, "A", theme_mod)

    ext_audit = summary.get("external_verification_audit", {})
    if audit.get("available"):
        audit_items: list[tuple[str, dict[str, Any], str]] = []
        if ext_audit.get("available") and ext_audit.get("precision_pct") is not None:
            audit_items.append(
                (
                    f"External Audit Precision (n={ext_audit.get('sample_n', 0)})",
                    {
                        "pct": ext_audit["precision_pct"],
                        "ci_low_pct": ext_audit.get("ci_low_pct"),
                        "ci_high_pct": ext_audit.get("ci_high_pct"),
                    },
                    colors["purple"],
                )
            )
        if audit.get("ipw_precision", {}).get("pct") is not None:
            audit_items.append(("Baseline IPW Precision", audit["ipw_precision"], colors["green"]))
        if audit.get("ipw_recall", {}).get("pct") is not None:
            audit_items.append(("Baseline IPW Recall", audit["ipw_recall"], colors["blue"]))
        for code, lbl, col in (
            ("A", "Stratum A: Tier 1 FP Rate", colors["vermilion"]),
            ("B", "Stratum B: Tier 2 FP Rate", colors["vermilion"]),
            ("C", "Stratum C: Protocol FN Rate", colors["orange"]),
            ("D", "Stratum D: Bib >=2016 FN Rate", colors["orange"]),
        ):
            s = audit["strata"].get(code, {})
            if s.get("pct") is not None:
                audit_items.append((lbl, s, col))

        if audit_items:
            audit_items_rev = audit_items[::-1]
            ya = np.arange(len(audit_items_rev), dtype=float)
            for yi, (lbl, blk, col) in enumerate(audit_items_rev):
                est = float(blk["pct"])
                lo = float(blk["ci_low_pct"]) if blk.get("ci_low_pct") is not None else est
                hi = float(blk["ci_high_pct"]) if blk.get("ci_high_pct") is not None else est
                xerr = [[max(0.0, est - lo)], [max(0.0, hi - est)]]
                ax_b.errorbar(
                    [est],
                    [yi],
                    xerr=xerr,
                    fmt="o",
                    color=col,
                    ecolor=col,
                    elinewidth=1.4,
                    capsize=3.5,
                    markersize=5.5,
                )
                ax_b.text(
                    hi + 3.0,
                    yi,
                    f"{est:.1f}%",
                    va="center",
                    ha="left",
                    fontsize=7.8,
                    color=colors["charcoal"],
                )
            ax_b.set_yticks(ya)
            ax_b.set_yticklabels([x[0] for x in audit_items_rev])
            ax_b.set_xlim(-2.0, 122.0)
            ax_b.grid(axis="x", linestyle="--", alpha=0.4)
            ax_b.grid(axis="y", visible=False)
            ax_b.set_xlabel("Percentage (95% CI)")
            ax_b.set_title(f"Stratified Linkage Audit (n = {audit.get('sample_total', 0)})", pad=10)
        else:
            ax_b.text(0.5, 0.5, "Audit metrics pending", ha="center", va="center", transform=ax_b.transAxes)
    else:
        ax_b.text(0.5, 0.5, "Audit sample not yet scored", ha="center", va="center", transform=ax_b.transAxes)
        ax_b.set_title("Stratified Linkage Audit", pad=10)
    _plot_panel_label(ax_b, "B", theme_mod)

    fig.tight_layout(w_pad=1.8)
    saved = _save_fig(fig, out_stem, theme_mod)
    plt.close(fig)
    return saved


def _plot_fig3_adherence(summary: dict[str, Any], out_stem: Path, theme_mod: Any, colors: dict[str, str]) -> tuple[Path, Path]:
    depths = summary["adherence"]["protocol_by_evidence_depth"]
    panels = [
        ("full_text_oa", f"Open-Access Full Text (n = {depths['full_text_oa']['count']})"),
        ("abstract_only", f"Abstract Only (n = {depths['abstract_only']['count']})"),
    ]

    row_keys = [col for col, _ in _DOMAINS] + ["overall_adherence"]
    row_labels = [lbl for _, lbl in _DOMAINS] + ["Overall Adherence"]
    # Plot D1 at top, Overall at bottom
    row_keys_rev = row_keys[::-1]
    row_labels_rev = row_labels[::-1]

    class_meta = [
        ("aligned", "Aligned", colors["green"]),
        ("partially_aligned", "Partially Aligned", colors["orange"]),
        ("discrepant", "Discrepant", colors["vermilion"]),
        ("unverifiable", "Unverifiable", colors["grey"]),
    ]

    fig, axes = plt.subplots(1, 2, figsize=(7.8, 4.7), sharey=True)
    y_pos = np.arange(len(row_keys_rev), dtype=float)

    for idx, (ax, (depth_key, panel_title)) in enumerate(zip(axes, panels)):
        blk = depths[depth_key]
        if blk["total"] == 0:
            ax.text(0.5, 0.5, "No protocol pairs\nin this stratum", ha="center", va="center", transform=ax.transAxes)
            ax.set_xlim(0, 100)
            ax.set_title(panel_title, pad=8)
            if idx == 0:
                ax.set_yticks(y_pos)
                ax.set_yticklabels(row_labels_rev)
            _plot_panel_label(ax, "A" if idx == 0 else "B", theme_mod)
            continue

        left = np.zeros(len(row_keys_rev), dtype=float)
        for cls_key, cls_lbl, cls_col in class_meta:
            widths = []
            for rk in row_keys_rev:
                if rk == "overall_adherence":
                    widths.append(float(blk["overall_pct_all"][cls_key]))
                else:
                    widths.append(float(blk["domains"][rk]["pct_all"][cls_key]))
            w_arr = np.array(widths, dtype=float)
            ax.barh(
                y_pos,
                w_arr,
                left=left,
                height=0.64,
                color=cls_col,
                label=cls_lbl if idx == 0 else "_nolegend_",
            )
            for yi, lval, wval in zip(y_pos, left, w_arr):
                if wval >= 9.0:
                    txt_col = "white" if cls_key in {"aligned", "discrepant", "grey"} else colors["charcoal"]
                    ax.text(
                        lval + wval / 2.0,
                        yi,
                        f"{wval:.0f}%",
                        ha="center",
                        va="center",
                        fontsize=7.3,
                        color=txt_col,
                        fontweight="bold",
                    )
            left += w_arr

        ax.set_xlim(0, 100)
        ax.set_xlabel("Protocol Pairs (%)")
        ax.set_title(panel_title, pad=8)
        ax.grid(axis="x", linestyle="--", alpha=0.4)
        ax.grid(axis="y", visible=False)
        if idx == 0:
            ax.set_yticks(y_pos)
            ax.set_yticklabels(row_labels_rev)
        _plot_panel_label(ax, "A" if idx == 0 else "B", theme_mod)

    handles, labels = axes[0].get_legend_handles_labels()
    if handles:
        fig.legend(handles, labels, loc="upper center", bbox_to_anchor=(0.5, 1.02), ncol=4, frameon=False)
    fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.93), w_pad=1.4)
    saved = _save_fig(fig, out_stem, theme_mod)
    plt.close(fig)
    return saved


def _plot_fig8_multiplicity(summary: dict[str, Any], out_stem: Path, theme_mod: Any, colors: dict[str, str]) -> tuple[Path, Path]:
    """Plot Fig 8: Pair-level vs Protocol-level Union vs Drift-adjusted adherence & multiplicity curve."""
    mult = summary.get("multiplicity", {})
    adh_prim = summary["adherence"]["protocol_primary"]
    ms_rows = summary.get("tables", {}).get("multiplicity_sensitivity", [])
    n_pairs = adh_prim["total"]
    n_protos = mult.get("unique_protocols_n", 0)

    fig, (ax_a, ax_b) = plt.subplots(
        1,
        2,
        figsize=(10.2, 4.8),
        gridspec_kw={"width_ratios": [1.12, 1.0]},
    )

    # Panel A: 100% stacked bars comparing analytical unit & drift adjustment
    uo = mult.get("union_overall", {})
    wo = mult.get("worst_overall", {})
    pds = mult.get("protocol_drift_status", {})

    unit_rows = [
        (
            f"Pair-level unadjusted\n(n = {n_pairs:,} pairs)",
            [
                adh_prim["overall_pct_all"]["aligned"],
                adh_prim["overall_pct_all"]["partially_aligned"],
                adh_prim["overall_pct_all"]["discrepant"],
                adh_prim["overall_pct_all"]["unverifiable"],
            ],
        ),
        (
            f"Protocol worst-pair\n(n = {n_protos:,} protocols)",
            [
                wo.get("aligned", {}).get("pct", 0.0),
                wo.get("partially_aligned", {}).get("pct", 0.0),
                wo.get("discrepant", {}).get("pct", 0.0),
                wo.get("unverifiable", {}).get("pct", 0.0),
            ],
        ),
        (
            f"Protocol domain union\n(n = {n_protos:,} protocols)",
            [
                uo.get("aligned", {}).get("pct", 0.0),
                uo.get("partially_aligned", {}).get("pct", 0.0),
                uo.get("discrepant", {}).get("pct", 0.0),
                uo.get("unverifiable", {}).get("pct", 0.0),
            ],
        ),
        (
            f"Protocol drift-adjusted\n(n = {n_protos:,} protocols)",
            [
                pds.get("aligned", {}).get("pct", 0.0),
                pds.get("partially_aligned_or_substudy", {}).get("pct", 0.0),
                pds.get("true_protocol_drift", {}).get("pct", 0.0),
                pds.get("unverifiable", {}).get("pct", 0.0),
            ],
        ),
    ]
    unit_rows_rev = unit_rows[::-1]
    y_a = np.arange(len(unit_rows_rev), dtype=float)
    seg_meta = [
        ("Aligned", colors["green"], True),
        ("Partially aligned / sub-study", colors["orange"], False),
        ("Discrepant / true drift", colors["vermilion"], True),
        ("Unverifiable", colors["grey"], False),
    ]
    left = np.zeros(len(unit_rows_rev), dtype=float)
    for seg_idx, (lbl, col, dark_bg) in enumerate(seg_meta):
        widths = np.array([float(r[1][seg_idx]) for r in unit_rows_rev], dtype=float)
        ax_a.barh(y_a, widths, left=left, height=0.58, color=col, edgecolor="white", linewidth=0.6, label=lbl)
        for yi, lv, wv in zip(y_a, left, widths):
            if wv >= 7.5:
                ax_a.text(
                    lv + wv / 2.0,
                    yi,
                    f"{wv:.1f}%",
                    ha="center",
                    va="center",
                    fontsize=7.6,
                    fontweight="bold",
                    color="white" if dark_bg else colors["charcoal"],
                )
        left += widths
    ax_a.set_yticks(y_a)
    ax_a.set_yticklabels([r[0] for r in unit_rows_rev], fontsize=8.4)
    ax_a.set_xlim(0, 100)
    ax_a.set_xlabel("Share of Units (%)")
    ax_a.set_title("Pair-Level vs Protocol-Level Adherence & Drift", pad=8)
    ax_a.grid(axis="x", linestyle="--", alpha=0.4)
    ax_a.grid(axis="y", visible=False)
    ax_a.legend(loc="upper center", bbox_to_anchor=(0.48, -0.20), ncol=2, frameon=False, fontsize=8.0)
    _plot_panel_label(ax_a, "A", theme_mod)

    # Panel B: Discrepancy rate by linked paper multiplicity (1, 2, 3, 4+)
    strata = ["1", "2", "3", "4+"]
    ms_lookup = {(r["analysis_level"], r["multiplicity_stratum"]): r for r in ms_rows}
    x_b = np.arange(len(strata), dtype=float)
    series_cfg = [
        ("protocol_worst_pair", "Worst-pair discrepant", colors["vermilion"], -0.18, "o"),
        ("protocol_union", "Protocol union discrepant", colors["blue"], 0.0, "s"),
        ("protocol_drift_adjusted", "True protocol drift", colors["green"], 0.18, "^"),
    ]
    max_y = 20.0
    for lvl, lbl, col, offset, marker in series_cfg:
        vals, err_lo, err_hi = [], [], []
        for st in strata:
            row = ms_lookup.get((lvl, st), {})
            p = float(row.get("discrepant_or_true_drift_pct", 0.0) or 0.0)
            lo = float(row.get("discrepant_ci_low_pct", p) or p)
            hi = float(row.get("discrepant_ci_high_pct", p) or p)
            vals.append(p)
            err_lo.append(max(0.0, p - lo))
            err_hi.append(max(0.0, hi - p))
            max_y = max(max_y, hi + 6.0)
        ax_b.errorbar(
            x_b + offset,
            vals,
            yerr=[err_lo, err_hi],
            fmt=marker,
            color=col,
            ecolor=col,
            elinewidth=1.2,
            capsize=3,
            markersize=5.5,
            label=lbl,
        )
    xtick_lbls = []
    for st in strata:
        n_u = int(ms_lookup.get(("protocol_union", st), {}).get("n_units", 0) or 0)
        xtick_lbls.append(f"{st} paper{'s' if st != '1' else ''}\n(n={n_u})")
    ax_b.set_xticks(x_b)
    ax_b.set_xticklabels(xtick_lbls, fontsize=8.2)
    ax_b.set_ylim(0, min(105.0, max(25.0, max_y)))
    ax_b.set_ylabel("Protocols Affected (% with 95% Wilson CI)")
    ax_b.set_xlabel("Linked Results Papers per Protocol")
    ax_b.set_title("Multiplicity Effect on Discrepancy Estimates", pad=8)
    ax_b.legend(loc="upper center", bbox_to_anchor=(0.5, -0.20), ncol=2, frameon=False, fontsize=8.0)
    _plot_panel_label(ax_b, "B", theme_mod)

    fig.tight_layout(rect=(0.0, 0.10, 1.0, 0.98), w_pad=1.8)
    saved = _save_fig(fig, out_stem, theme_mod)
    plt.close(fig)
    return saved


def _plot_fig9_cohort_flow(summary: dict[str, Any], out_stem: Path, theme_mod: Any, colors: dict[str, str]) -> tuple[Path, Path]:
    """Plot Fig 9: Cohort flow reconciliation and external discovery / non-results breakdown."""
    cf_rows = summary.get("tables", {}).get("cohort_flow_reconciliation", [])
    cf_map = {r["stage"]: int(r["count"]) for r in cf_rows}
    cls_bd = summary.get("classification", {}).get("by_content_type", {})
    ext_srch = summary.get("external_search", {})
    ext_excl = ext_srch.get("excluded_by_type", {})

    fig, (ax_a, ax_b) = plt.subplots(
        1,
        2,
        figsize=(10.6, 5.0),
        gridspec_kw={"width_ratios": [1.15, 1.0]},
    )

    flow_items = [
        ("Approved studies (total)", cf_map.get("approved_studies_total", 0), colors["blue"]),
        ("Approved protocols (excl. feasibility)", cf_map.get("approved_protocols_total", 0), colors["blue"]),
        ("Cleaned internal linked pairs", cf_map.get("pairs_internal_existing", 0), colors["sky"]),
        ("Recovered internal linked pairs", cf_map.get("pairs_internal_recovered", 0), colors["sky"]),
        ("External results pairs (EPMC/OpenAlex)", cf_map.get("pairs_external_discovered", 0), colors["green"]),
        ("Excluded non-results / feasibility pairs", cf_map.get("pairs_excluded_non_results_or_feasibility", 0), colors["vermilion"]),
        ("Primary adherence pairs", cf_map.get("primary_adherence_pairs_total", 0), colors["green"]),
        ("Unique protocols in union summary", cf_map.get("protocol_adherence_summary_unique_protocols", 0), colors["purple"]),
    ][::-1]

    y_a = np.arange(len(flow_items), dtype=float)
    vals_a = [x[1] for x in flow_items]
    max_a = max(vals_a) if vals_a and max(vals_a) > 0 else 1
    ax_a.barh(y_a, vals_a, color=[x[2] for x in flow_items], height=0.62)
    for yi, v in zip(y_a, vals_a):
        ax_a.text(v + max_a * 0.018, yi, f"{v:,}", va="center", ha="left", fontsize=8.0, color=colors["charcoal"])
    ax_a.set_yticks(y_a)
    ax_a.set_yticklabels([x[0] for x in flow_items], fontsize=8.2)
    ax_a.set_xlim(0, max_a * 1.22)
    ax_a.grid(axis="x", linestyle="--", alpha=0.4)
    ax_a.grid(axis="y", visible=False)
    ax_a.set_xlabel("Record / Pair Count")
    ax_a.set_title("Cohort Flow & Primary Adherence Reconciliation", pad=8)
    _plot_panel_label(ax_a, "A", theme_mod)

    # Panel B: Non-results items across Internal Bibliography vs External Search Exclusions
    ct_labels = [
        ("published_protocol", "Published protocols"),
        ("preprint", "Preprints (medRxiv/bioRxiv)"),
        ("letter_comment_editorial", "Letters / comments / editorials"),
        ("erratum_corrigendum", "Errata / corrigenda"),
        ("conference_poster_abstract", "Conference posters / abstracts"),
        ("hta_nihr_report", "HTA / NIHR monographs (included)"),
    ][::-1]
    int_vals = [cls_bd.get(k, 0) for k, _ in ct_labels]
    ext_vals = [
        (ext_srch.get("external_included_results_hits", 0) if k == "hta_nihr_report" else ext_excl.get(k, 0))
        for k, _ in ct_labels
    ]
    # Show exact HTA external count if available in external_discovery_summary
    ext_ds = summary.get("tables", {}).get("external_discovery_summary", [])
    ext_ds_map = {(r["category"], r["metric"]): int(r["count"]) for r in ext_ds}
    for i, (k, _) in enumerate(ct_labels):
        if k == "hta_nihr_report":
            ext_vals[i] = ext_ds_map.get(("external_included_by_type", "included_hta_nihr_report"), 0)

    y_b = np.arange(len(ct_labels), dtype=float)
    h = 0.36
    ax_b.barh(y_b + h / 2, int_vals, height=h, color=colors["blue"], label="CPRD Bibliography")
    ax_b.barh(y_b - h / 2, ext_vals, height=h, color=colors["orange"], label="External Search Hits")
    max_b = max(int_vals + ext_vals) if (int_vals + ext_vals) and max(int_vals + ext_vals) > 0 else 1
    for yi, iv, ev in zip(y_b, int_vals, ext_vals):
        ax_b.text(iv + max_b * 0.02, yi + h / 2, f"{iv:,}", va="center", ha="left", fontsize=7.6, color=colors["charcoal"])
        ax_b.text(ev + max_b * 0.02, yi - h / 2, f"{ev:,}", va="center", ha="left", fontsize=7.6, color=colors["charcoal"])
    ax_b.set_yticks(y_b)
    ax_b.set_yticklabels([lbl for _, lbl in ct_labels], fontsize=8.2)
    ax_b.set_xlim(0, max_b * 1.25)
    ax_b.grid(axis="x", linestyle="--", alpha=0.4)
    ax_b.grid(axis="y", visible=False)
    ax_b.set_xlabel("Item Count")
    ax_b.set_title("Non-Results & Monograph Item Classification", pad=8)
    ax_b.legend(loc="lower right", frameon=False, fontsize=8.0)
    _plot_panel_label(ax_b, "B", theme_mod)

    fig.tight_layout(w_pad=1.8)
    saved = _save_fig(fig, out_stem, theme_mod)
    plt.close(fig)
    return saved


def generate_figures(
    summary: dict[str, Any],
    figures_dir: Path | None = None,
) -> dict[str, tuple[Path, Path]]:
    """Generate fig1-fig3, plus fig8 and fig9 when R2-R5 data are present."""
    fdir = Path(figures_dir) if figures_dir is not None else resolve_paths()["figures_dir"]
    fdir.mkdir(parents=True, exist_ok=True)
    theme_mod = _load_plot_theme()
    colors = _apply_theme(theme_mod)

    out = {
        "fig1_temporal_coverage": _plot_fig1_temporal(
            summary, fdir / "fig1_temporal_coverage", theme_mod, colors
        ),
        "fig2_linkage_funnel": _plot_fig2_funnel(
            summary, fdir / "fig2_linkage_funnel", theme_mod, colors
        ),
        "fig3_adherence_breakdown": _plot_fig3_adherence(
            summary, fdir / "fig3_adherence_breakdown", theme_mod, colors
        ),
    }
    if summary.get("r2_r5_enabled"):
        out["fig8_pair_vs_protocol_union_adherence"] = _plot_fig8_multiplicity(
            summary, fdir / "fig8_pair_vs_protocol_union_adherence", theme_mod, colors
        )
        out["fig9_cohort_flow_and_external_yield"] = _plot_fig9_cohort_flow(
            summary, fdir / "fig9_cohort_flow_and_external_yield", theme_mod, colors
        )
    return out


def run_analysis(
    project_root: Path | None = None,
    *,
    render_figures: bool = True,
) -> dict[str, Any]:
    """Run full R5 synthesis: compute summary, write tables, and render figures."""
    paths = resolve_paths(project_root)
    tdir = paths["tables_dir"]
    tdir.mkdir(parents=True, exist_ok=True)
    paths["figures_dir"].mkdir(parents=True, exist_ok=True)

    # Preserve pre-R1 audit stats and explicitly tag baseline audit scope when linkage_metrics.json exists
    lm_path = tdir / "linkage_metrics.json"
    if lm_path.is_file():
        lm_data = _read_optional_json(lm_path)
        if lm_data and "audit_scope" not in lm_data:
            lm_data["audit_scope"] = "baseline_pre_r1_internal_linkage"
            write_json(lm_path, lm_data)

    summary = compute_analysis_summary(paths["project_root"])
    coverage_rows = build_coverage_rows(summary)
    write_csv_records(
        tdir / "coverage_summary.csv",
        coverage_rows,
        ["section", "metric", "stratum", "numerator", "denominator", "percentage", "notes"],
    )

    tables_data = summary.get("tables", {})
    cf_rows = tables_data.get("cohort_flow_reconciliation", [])
    write_csv_records(
        tdir / "cohort_flow_reconciliation.csv",
        cf_rows,
        ["stage_order", "cohort_stream", "stage", "count", "delta", "denominator", "percentage", "reconciliation_note"],
    )
    ds_rows = tables_data.get("denominator_sensitivity", [])
    write_csv_records(
        tdir / "denominator_sensitivity.csv",
        ds_rows,
        [
            "cohort_definition", "description", "protocols_denominator", "protocols_linked",
            "linkage_rate_pct", "linkage_ci_low_pct", "linkage_ci_high_pct",
            "linked_pairs_n", "scored_pairs_n",
            "aligned_n", "aligned_pct", "aligned_ci_low_pct", "aligned_ci_high_pct",
            "partially_aligned_n", "partially_aligned_pct", "partially_aligned_ci_low_pct", "partially_aligned_ci_high_pct",
            "discrepant_n", "discrepant_pct", "discrepant_ci_low_pct", "discrepant_ci_high_pct",
            "unverifiable_n", "unverifiable_pct", "unverifiable_ci_low_pct", "unverifiable_ci_high_pct",
            "evaluable_pairs_n", "discrepant_evaluable_pct", "discrepant_evaluable_ci_low_pct", "discrepant_evaluable_ci_high_pct",
        ],
    )
    ms_rows = tables_data.get("multiplicity_sensitivity", [])
    write_csv_records(
        tdir / "multiplicity_sensitivity.csv",
        ms_rows,
        [
            "analysis_level", "multiplicity_stratum", "n_units",
            "aligned_n", "aligned_pct", "aligned_ci_low_pct", "aligned_ci_high_pct",
            "partially_aligned_or_substudy_n", "partially_aligned_or_substudy_pct", "partially_ci_low_pct", "partially_ci_high_pct",
            "discrepant_or_true_drift_n", "discrepant_or_true_drift_pct", "discrepant_ci_low_pct", "discrepant_ci_high_pct",
            "unverifiable_n", "unverifiable_pct", "unverifiable_ci_low_pct", "unverifiable_ci_high_pct",
            "preparatory_or_substudy_pairs_n", "true_protocol_drift_pairs_n", "notes",
        ],
    )
    ed_rows = tables_data.get("external_discovery_summary", [])
    write_csv_records(
        tdir / "external_discovery_summary.csv",
        ed_rows,
        ["category", "metric", "count", "denominator", "percentage", "notes"],
    )

    evidence_matrix = build_evidence_matrix(summary)
    write_json(tdir / "evidence_matrix.json", evidence_matrix)

    if render_figures:
        generate_figures(summary, paths["figures_dir"])

    return evidence_matrix
