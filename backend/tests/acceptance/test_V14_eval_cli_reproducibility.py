from __future__ import annotations

import asyncio
import json
from pathlib import Path

from tests.acceptance.conftest import (
    FakeModelGateway,
    build_live_env,
    make_multipage_pdf_bytes,
)

from paperreed.modules.evaluation.schemas import (
    CorpusFreezeConfig,
    CorpusPaperEntry,
    EvalRunConfig,
    EvalVariantConfig,
)
from paperreed.modules.evaluation.service import EvaluationService
from paperreed.modules.identity.schemas import ModelConfigUpsertRequest


def test_V14_eval_cli_freeze_run_replay_and_rescore_reproducibility(tmp_path: Path) -> None:
    """V14: End-to-end EXP-001 freeze -> run (L1 + L2) -> replay --offline -> rescore --verify."""
    fake_gw = FakeModelGateway(dim=16)
    gen = build_live_env(tmp_path, model_gateway=fake_gw)
    env = next(gen)
    try:
        # Prepare mini corpus PDFs on disk
        corpus_dir = tmp_path / "mini_corpus"
        corpus_dir.mkdir(parents=True, exist_ok=True)

        pdf_a = corpus_dir / "PaperA.pdf"
        pdf_a.write_bytes(
            make_multipage_pdf_bytes(
                "PaperA Frequency Network",
                [
                    "Page 1 intro: Low-light vision remains challenging in dark environments.",
                    (
                        "Page 2 method: We propose 2D-DFT frequency decomposition "
                        "to separate amplitude and phase."
                    ),
                    (
                        "Page 3 ablation: Adding the frequency module improves "
                        "PSNR by 0.83 dB on LOL-v2."
                    ),
                ],
            )
        )
        pdf_b = corpus_dir / "PaperB.pdf"
        pdf_b.write_bytes(
            make_multipage_pdf_bytes(
                "PaperB Wavelet Transformer",
                [
                    "Page 1 intro: Wavelet multi-scale decomposition preserves edge textures.",
                    (
                        "Page 2 method: Our causal wavelet subband network uses "
                        "inverse wavelet transform."
                    ),
                ],
            )
        )

        # Configure embedding + reasoning_llm for dedicated eval account
        eval_actor = env.container.identity.ensure_eval_actor("eval")
        env.container.identity.upsert_model_config(
            eval_actor,
            "embedding",
            ModelConfigUpsertRequest(
                source="user",
                base_url="https://api.openai.com/v1",
                model_name="text-embedding-3-small",
                api_key="sk-eval-emb",
                extra_params={"dim": 16},
                is_enabled=True,
            ),
        )
        env.container.identity.upsert_model_config(
            eval_actor,
            "reasoning_llm",
            ModelConfigUpsertRequest(
                source="user",
                base_url="https://api.openai.com/v1",
                model_name="gpt-4o",
                api_key="sk-eval-llm",
                is_enabled=True,
            ),
        )

        # 1. Freeze corpus snapshot
        freeze_cfg = CorpusFreezeConfig(
            snapshot_name="v14-mini-snap",
            eval_username="eval",
            papers=[
                CorpusPaperEntry(slug="PaperA", pdf_path=str(pdf_a)),
                CorpusPaperEntry(slug="PaperB", pdf_path=str(pdf_b)),
            ],
        )
        freeze_res = asyncio.run(
            env.container.evaluation.freeze_corpus(
                freeze_cfg, base_dir=tmp_path, worker_drain=env.worker.drain
            )
        )
        assert freeze_res.member_count == 2
        assert len(freeze_res.manifest_sha256) == 64

        # Create frozen question set (3 answerable + 1 unanswerable)
        q_path = tmp_path / "questions.jsonl"
        q_cards = [
            {
                "qid": "Q1",
                "split": "dev",
                "category": "exact_term",
                "language": "en",
                "question": "How does 2D-DFT frequency decomposition work?",
                "allowed_docs": ["PaperA"],
                "answerable": True,
                "evidence_groups": [
                    [{"doc": "PaperA", "page_no": 2, "quote": "2D-DFT frequency decomposition"}]
                ],
            },
            {
                "qid": "Q2",
                "split": "dev",
                "category": "ablation",
                "language": "en",
                "question": "How much PSNR improvement does the frequency module achieve?",
                "allowed_docs": ["PaperA"],
                "answerable": True,
                "evidence_groups": [
                    [{"doc": "PaperA", "page_no": 3, "quote": "improves PSNR by 0.83 dB"}]
                ],
            },
            {
                "qid": "Q3",
                "split": "dev",
                "category": "multi_paper",
                "language": "en",
                "question": "Compare causal wavelet subband network and frequency decomposition.",
                "allowed_docs": ["PaperA", "PaperB"],
                "answerable": True,
                "evidence_groups": [
                    [{"doc": "PaperA", "page_no": 2, "quote": "2D-DFT frequency decomposition"}],
                    [{"doc": "PaperB", "page_no": 2, "quote": "causal wavelet subband network"}],
                ],
            },
            {
                "qid": "Q4",
                "split": "dev",
                "category": "unanswerable",
                "language": "en",
                "question": "What CoreML quantization latency was measured on Apple M3?",
                "allowed_docs": ["PaperA"],
                "answerable": False,
                "evidence_groups": [],
            },
        ]
        q_path.write_text(
            "\n".join(json.dumps(c) for c in q_cards) + "\n",
            encoding="utf-8",
        )

        run_cfg = EvalRunConfig(
            run_name="v14-test",
            snapshot_name="v14-mini-snap",
            eval_username="eval",
            questions_path=str(q_path),
            split="dev",
            output_dir=str(tmp_path / "runs"),
            ks=[1, 3, 5],
            seed=42,
            variants=[
                EvalVariantConfig(name="bm25_p512", method="bm25", chunk_size=512, top_k=3),
                EvalVariantConfig(name="vector_p512", method="vector", chunk_size=512, top_k=3),
                EvalVariantConfig(name="hybrid_p512", method="hybrid", chunk_size=512, top_k=3),
            ],
        )

        # 2. Layer 1 pure retrieval -> MUST invoke 0 LLM generation calls
        chat_calls_before = len(fake_gw.chat_calls)
        run_l1_dir = asyncio.run(
            env.container.evaluation.run_evaluation(
                run_cfg, layer="retrieval", base_dir=tmp_path, run_id="v14-l1"
            )
        )
        assert len(fake_gw.chat_calls) == chat_calls_before

        for fname in (
            "manifest.json",
            "gold_resolution.jsonl",
            "queries.jsonl",
            "rankings.jsonl",
            "per_question.csv",
            "summary.json",
            "summary.csv",
            "SHA256SUMS",
            "corpus/blocks.jsonl",
            "corpus/chunks.jsonl",
            "corpus/chunk_blocks.jsonl",
            "corpus/lex_terms.jsonl",
            "corpus/embeddings.npy",
        ):
            assert (run_l1_dir / fname).is_file(), f"Missing eval artifact: {fname}"

        summary_l1 = json.loads((run_l1_dir / "summary.json").read_text(encoding="utf-8"))
        assert summary_l1["layer1_generation_calls"] == 0
        assert summary_l1["variants"]["hybrid_p512"]["answerable_questions"] == 3
        assert summary_l1["variants"]["hybrid_p512"]["unanswerable_questions"] == 1
        assert summary_l1["variants"]["hybrid_p512"]["hit@3"] >= 0.99

        # 3. Offline replay (zero DB, zero network) -> 100% deterministic rank match
        replay_res = EvaluationService.replay_offline(run_l1_dir)
        assert replay_res.verified is True, f"Replay mismatches: {replay_res.mismatches}"
        assert replay_res.checked_rows == 12  # 3 variants x 4 questions

        # 4. Rescore & verify with sample=3 (V14)
        rescore_res = EvaluationService.rescore_and_verify(run_l1_dir, sample=3, seed=42)
        assert rescore_res.sha256_verified is True
        assert rescore_res.summary_matches is True, f"Rescore mismatches: {rescore_res.mismatches}"
        assert len(rescore_res.samples) == 3

        # 5. Layer 2 fixed_rag run -> answers.jsonl persisted & rescored cleanly
        run_all_dir = asyncio.run(
            env.container.evaluation.run_evaluation(
                run_cfg, layer="all", base_dir=tmp_path, run_id="v14-all"
            )
        )
        assert (run_all_dir / "answers.jsonl").is_file()
        assert len(fake_gw.chat_calls) > chat_calls_before
        rescore_all = EvaluationService.rescore_and_verify(run_all_dir, sample=3, seed=42)
        assert rescore_all.sha256_verified is True
        assert rescore_all.summary_matches is True
    finally:
        gen.close()
