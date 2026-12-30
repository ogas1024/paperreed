from __future__ import annotations

import hashlib
import math
from pathlib import Path
from typing import Any


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 4)
    idx = (len(ordered) - 1) * (pct / 100.0)
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return round(ordered[lo], 4)
    val = ordered[lo] + (ordered[hi] - ordered[lo]) * (idx - lo)
    return round(val, 4)


def compute_latency_summary(values_ms: list[float]) -> dict[str, float]:
    if not values_ms:
        return {"mean_ms": 0.0, "p50_ms": 0.0, "p95_ms": 0.0}
    return {
        "mean_ms": round(sum(values_ms) / len(values_ms), 4),
        "p50_ms": _percentile(values_ms, 50.0),
        "p95_ms": _percentile(values_ms, 95.0),
    }


def score_question_retrieval(
    *,
    ranked_blocks: list[dict[str, Any]],
    gold_groups: list[list[dict[str, Any]]],
    ks: list[int],
) -> dict[str, Any]:
    """Compute deduplicated-block retrieval metrics for one answerable question (Architecture §7.3).

    Each `gold_group` is a list of equivalent references `{doc_id, page_no, block_id}`.
    A group is satisfied at rank r if any ref in that group matches a block in `ranked_blocks[:r]`:
    - Block match: `block_id` matches when gold has resolved `block_id`
    - Page match: `(doc_id, page_no)` matches
    - Doc match: `doc_id` matches
    """
    # Build sets per group for block/page/doc granularities
    group_block_sets: list[set[str]] = []
    group_page_sets: list[set[tuple[str, int]]] = []
    group_doc_sets: list[set[str]] = []
    all_relevant_blocks: set[str] = set()

    for grp in gold_groups:
        bset: set[str] = set()
        pset: set[tuple[str, int]] = set()
        dset: set[str] = set()
        for ref in grp:
            did = str(ref["doc_id"])
            pno = int(ref["page_no"])
            bid = ref.get("block_id")
            dset.add(did)
            pset.add((did, pno))
            if bid:
                bset.add(str(bid))
                all_relevant_blocks.add(str(bid))
        group_block_sets.append(bset)
        group_page_sets.append(pset)
        group_doc_sets.append(dset)

    num_groups = len(gold_groups)

    # First rank completing any required group (for MRR)
    first_hit_rank: int | None = None
    for idx, blk in enumerate(ranked_blocks):
        bid = str(blk["block_id"])
        did = str(blk["doc_id"])
        pno = int(blk["page_no"])
        for g_idx in range(num_groups):
            bset = group_block_sets[g_idx]
            if bset:
                if bid in bset:
                    first_hit_rank = idx + 1
                    break
            elif (did, pno) in group_page_sets[g_idx]:
                first_hit_rank = idx + 1
                break
        if first_hit_rank is not None:
            break

    mrr = (1.0 / first_hit_rank) if first_hit_rank is not None else 0.0
    out: dict[str, Any] = {
        "mrr": round(mrr, 6),
        "first_hit_rank": first_hit_rank,
        "required_groups": num_groups,
    }

    for k in sorted(set(ks)):
        top_k = ranked_blocks[:k]
        top_bids = {str(b["block_id"]) for b in top_k}
        top_pages = {(str(b["doc_id"]), int(b["page_no"])) for b in top_k}
        top_docs = {str(b["doc_id"]) for b in top_k}

        completed_groups = 0
        block_hit_groups = 0
        page_hit_groups = 0
        doc_hit_groups = 0
        for g_idx in range(num_groups):
            bset = group_block_sets[g_idx]
            pset = group_page_sets[g_idx]
            dset = group_doc_sets[g_idx]
            is_block_hit = bool(bset & top_bids) if bset else bool(pset & top_pages)
            is_page_hit = bool(pset & top_pages)
            is_doc_hit = bool(dset & top_docs)
            if is_block_hit:
                completed_groups += 1
                block_hit_groups += 1
            if is_page_hit:
                page_hit_groups += 1
            if is_doc_hit:
                doc_hit_groups += 1

        hit_k = 1.0 if completed_groups > 0 else 0.0
        recall_k = (completed_groups / num_groups) if num_groups > 0 else 0.0
        rel_in_top_k = len(top_bids & all_relevant_blocks)
        precision_k = (rel_in_top_k / k) if k > 0 else 0.0

        out[f"hit@{k}"] = round(hit_k, 6)
        out[f"recall@{k}"] = round(recall_k, 6)
        out[f"precision@{k}"] = round(precision_k, 6)
        out[f"block_hit@{k}"] = round(1.0 if block_hit_groups > 0 else 0.0, 6)
        out[f"page_hit@{k}"] = round(1.0 if page_hit_groups > 0 else 0.0, 6)
        out[f"doc_hit@{k}"] = round(1.0 if doc_hit_groups > 0 else 0.0, 6)
        out[f"completed_groups@{k}"] = completed_groups
        out[f"relevant_blocks@{k}"] = rel_in_top_k

    return out


def aggregate_variant_metrics(
    per_question_rows: list[dict[str, Any]],
    *,
    ks: list[int],
) -> dict[str, Any]:
    """Macro-average retrieval metrics over answerable questions; track unanswerable separately."""
    answerable = [r for r in per_question_rows if r.get("answerable", True)]
    unanswerable = [r for r in per_question_rows if not r.get("answerable", True)]

    n_ans = len(answerable)
    agg: dict[str, Any] = {
        "total_questions": len(per_question_rows),
        "answerable_questions": n_ans,
        "unanswerable_questions": len(unanswerable),
    }

    if n_ans > 0:
        agg["mrr"] = round(sum(float(r["mrr"]) for r in answerable) / n_ans, 6)
        for k in sorted(set(ks)):
            for metric in ("hit", "recall", "precision", "block_hit", "page_hit", "doc_hit"):
                key = f"{metric}@{k}"
                agg[key] = round(sum(float(r[key]) for r in answerable) / n_ans, 6)
    else:
        agg["mrr"] = 0.0
        for k in sorted(set(ks)):
            for metric in ("hit", "recall", "precision", "block_hit", "page_hit", "doc_hit"):
                agg[f"{metric}@{k}"] = 0.0

    # Latency & token summaries
    bm25_lat = [float(r["bm25_latency_ms"]) for r in per_question_rows if "bm25_latency_ms" in r]
    vec_lat = [float(r["vector_latency_ms"]) for r in per_question_rows if "vector_latency_ms" in r]
    tot_lat = [float(r["total_latency_ms"]) for r in per_question_rows if "total_latency_ms" in r]
    ctx_toks = [int(r["context_tokens"]) for r in per_question_rows if "context_tokens" in r]
    agg["bm25_latency"] = compute_latency_summary(bm25_lat)
    agg["vector_latency"] = compute_latency_summary(vec_lat)
    agg["total_latency"] = compute_latency_summary(tot_lat)
    agg["avg_context_tokens"] = round(sum(ctx_toks) / len(ctx_toks), 2) if ctx_toks else 0.0

    # Layer 2 generation / honesty stats if present
    gen_rows = [r for r in per_question_rows if r.get("has_answer")]
    if gen_rows:
        ans_gen = [r for r in gen_rows if r.get("answerable", True)]
        unans_gen = [r for r in gen_rows if not r.get("answerable", True)]
        unans_honest = sum(1 for r in unans_gen if r.get("started_with_insufficient"))
        ans_false_refusal = sum(1 for r in ans_gen if r.get("started_with_insufficient"))
        total_valid_cites = sum(int(r.get("valid_citation_count", 0)) for r in gen_rows)
        total_invalid_cites = sum(int(r.get("invalid_citation_count", 0)) for r in gen_rows)
        agg["generation"] = {
            "evaluated_count": len(gen_rows),
            "unanswerable_honest_num": unans_honest,
            "unanswerable_honest_den": len(unans_gen),
            "unanswerable_honest_rate": (
                round(unans_honest / len(unans_gen), 6) if unans_gen else None
            ),
            "answerable_false_refusal_num": ans_false_refusal,
            "answerable_false_refusal_den": len(ans_gen),
            "answerable_false_refusal_rate": (
                round(ans_false_refusal / len(ans_gen), 6) if ans_gen else None
            ),
            "valid_citation_count": total_valid_cites,
            "invalid_citation_count": total_invalid_cites,
        }

    return agg


def write_sha256sums(run_dir: Path) -> Path:
    """Compute SHA256SUMS over all files under run_dir (excluding SHA256SUMS itself)."""
    lines: list[str] = []
    for path in sorted(run_dir.rglob("*")):
        if not path.is_file() or path.name == "SHA256SUMS":
            continue
        rel = path.relative_to(run_dir).as_posix()
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        lines.append(f"{digest}  {rel}")
    out_path = run_dir / "SHA256SUMS"
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path


def verify_sha256sums(run_dir: Path) -> tuple[bool, list[str]]:
    sums_path = run_dir / "SHA256SUMS"
    if not sums_path.is_file():
        return False, ["Missing SHA256SUMS"]
    errors: list[str] = []
    for line in sums_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        parts = stripped.split("  ", 1)
        if len(parts) != 2:
            errors.append(f"Malformed SHA256SUMS line: {stripped}")
            continue
        expected_hex, rel = parts
        target = run_dir / rel
        if not target.is_file():
            errors.append(f"Missing file: {rel}")
            continue
        actual_hex = hashlib.sha256(target.read_bytes()).hexdigest()
        if actual_hex != expected_hex:
            errors.append(f"Checksum mismatch for {rel}")
    return len(errors) == 0, errors
