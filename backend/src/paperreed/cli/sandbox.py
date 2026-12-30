"""Ephemeral sandbox seeding for zero-side-effect manual testing and rapid iteration."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

import pymupdf  # type: ignore[import-untyped]

from paperreed.api.container import ServiceContainer
from paperreed.core.db import Actor
from paperreed.modules.anchoring.schemas import AnchorCreateRequest, AnnotationCreateRequest
from paperreed.modules.library.schemas import (
    DocumentLinkDTO,
    FolderCreateRequest,
    MetadataPatchRequest,
    TagCreateRequest,
)
from paperreed.modules.library.service import UploadSource
from paperreed.modules.notes.schemas import NoteCreateRequest, SummaryUpdateRequest
from paperreed.modules.projects.schemas import ProjectCreateRequest
from paperreed.worker.main import WorkerRunner

SandboxScenario = Literal["demo", "empty"]


@dataclass(frozen=True, slots=True)
class SandboxSeedResult:
    scenario: SandboxScenario
    username: str
    user_id: UUID
    paper_count: int
    folder_count: int
    tag_count: int
    annotation_count: int
    note_count: int
    project_count: int


def _make_synthetic_pdf(title: str, pages: list[str]) -> bytes:
    doc: Any = pymupdf.open()
    for idx, body in enumerate(pages):
        page: Any = doc.new_page(width=612, height=792)
        if idx == 0:
            page.insert_text((64, 72), title, fontsize=16)
            page.insert_textbox(pymupdf.Rect(64, 118, 548, 720), body, fontsize=11)
        else:
            page.insert_textbox(pymupdf.Rect(64, 72, 548, 720), body, fontsize=11)
    raw = bytes(doc.tobytes())
    doc.close()
    return raw


def _load_or_synthesize_pdf(
    papers_dir: Path | None,
    filename: str,
    title: str,
    fallback_pages: list[str],
) -> bytes:
    if papers_dir is not None:
        candidate = papers_dir / filename
        if candidate.is_file():
            return candidate.read_bytes()
    return _make_synthetic_pdf(title, fallback_pages)


def _demo_paper_specs(
    f_root_id: UUID,
    f_freq_id: UUID,
    f_retinex_id: UUID,
    tags: dict[str, UUID],
) -> list[dict[str, Any]]:
    return [
        {
            "filename": "Retinexformer.pdf",
            "title": (
                "Retinexformer: One-stage Retinex-based Transformer for Low-light Image Enhancement"
            ),
            "title_zh": "Retinexformer：基于单阶段 Retinex 的低光图像增强 Transformer",
            "authors": [
                "Yuanhao Cai",
                "Hao Bian",
                "Jing Lin",
                "Haoqian Wang",
                "Radu Timofte",
                "Yulun Zhang",
            ],
            "year": 2023,
            "venue": "ICCV 2023",
            "arxiv_id": "2303.06705",
            "read_status": "reading",
            "is_starred": True,
            "quick_note": "经典强基线：把光照估计特征注入 IG-MSA 注意力做单阶段恢复。",
            "brief_zh": (
                "提出单阶段 Retinex 扰动建模框架与 Illumination-Guided Transformer（IGT），"
                "在 LOL 系列基准上兼顾高 PSNR 与低计算开销。"
            ),
            "links": [
                DocumentLinkDTO(
                    label="Official Code",
                    url="https://github.com/caiyuanhao1998/Retinexformer",
                    kind="official_code",
                )
            ],
            "folders": [f_root_id, f_retinex_id],
            "tags": [tags["Retinex"], tags["Code Available"], tags["Baseline"]],
            "fallback_pages": [
                (
                    "1. Introduction\n"
                    "Low-light image enhancement (LLIE) aims to improve visibility while "
                    "suppressing noise and color distortion. Retinexformer introduces a "
                    "one-stage Retinex-based framework called ORF that models corruptions "
                    "directly in the reflectance and illumination domain.\n\n"
                    "2. Illumination-Guided Transformer\n"
                    "The Illumination-Guided Multi-head Self-Attention (IG-MSA) leverages "
                    "illumination representations to direct non-local interactions across "
                    "regions with different lighting conditions. On LOL-v1, Retinexformer "
                    "achieves 25.16 dB PSNR with 1.61M parameters."
                ),
                (
                    "3. Experiments and Ablation Study\n"
                    "Removing the illumination guidance from IG-MSA drops PSNR by 0.83 dB on "
                    "LOL-v1. Compared with two-stage Retinex pipelines, single-stage end-to-end "
                    "training avoids error accumulation between decomposition and restoration."
                ),
            ],
        },
        {
            "filename": "DMFourLLIE.pdf",
            "title": (
                "DMFourLLIE: Dual-Stage and Multi-Branch Fourier Network "
                "for Low-Light Image Enhancement"
            ),
            "title_zh": "DMFourLLIE：面向低光图像增强的双阶段多分支傅里叶网络",
            "authors": ["Tao Zhang", "Pingping Liu", "Ming Zhao", "Haotian Lv"],
            "year": 2024,
            "venue": "ACM MM 2024",
            "read_status": "to_read",
            "is_starred": True,
            "quick_note": "关注频域幅度谱/相位谱解耦，亮度主要落在幅度、结构落在相位。",
            "brief_zh": (
                "利用 2D-DFT 将低光退化拆解到幅度谱与相位谱，结合多分支空间-频域交互与"
                "红外/纹理引导实现双阶段亮度恢复与细节重建。"
            ),
            "links": [
                DocumentLinkDTO(
                    label="Official Code",
                    url="https://github.com/bywlzts/DMFourLLIE",
                    kind="official_code",
                )
            ],
            "folders": [f_root_id, f_freq_id],
            "tags": [tags["Fourier"], tags["Code Available"]],
            "fallback_pages": [
                (
                    "1. Frequency Motivation\n"
                    "In 2D Discrete Fourier Transform (2D-DFT), illumination degradation "
                    "primarily affects the amplitude component, whereas structural details "
                    "reside in the phase spectrum.\n\n"
                    "2. Dual-Stage Multi-Branch Architecture\n"
                    "DMFourLLIE separates brightness restoration in Fourier amplitude space "
                    "from spatial detail refinement, reducing halo artifacts under extreme "
                    "darkness."
                ),
            ],
        },
        {
            "filename": "CWNet.pdf",
            "title": "CWNet: Causal Wavelet Network for Low-Light Image Enhancement",
            "title_zh": "CWNet：用于低光图像增强的因果小波网络",
            "authors": [
                "Tongshun Zhang",
                "Pingping Liu",
                "Yubing Lu",
                "Mengen Cai",
                "Zijian Zhang",
                "Zhe Zhang",
                "Qiuzhan Zhou",
            ],
            "year": 2025,
            "venue": "arXiv",
            "arxiv_id": "2507.10689",
            "read_status": "unread",
            "is_starred": False,
            "quick_note": "待精读：对比 DWT 低频/高频子带与 Fourier 方案的消融差异。",
            "brief_zh": (
                "通过因果小波分解（DWT）将低频光照与高频噪声/边缘解耦建模，"
                "降低跨子带伪影并提升暗部纹理保真度。"
            ),
            "links": [],
            "folders": [f_root_id, f_freq_id],
            "tags": [tags["Wavelet"]],
            "fallback_pages": [
                (
                    "1. Causal Wavelet Decomposition\n"
                    "Discrete Wavelet Transform (DWT) splits features into low-frequency "
                    "illumination (LL) and directional high-frequency subbands (LH, HL, HH). "
                    "CWNet applies causal intervention to disentangle genuine edge structures "
                    "from low-light sensor noise."
                ),
            ],
        },
    ]


def seed_sandbox(
    container: ServiceContainer,
    *,
    username: str = "demo",
    password: str = "demo123456",
    scenario: SandboxScenario = "demo",
    papers_dir: Path | None = None,
) -> SandboxSeedResult:
    """Populate an empty PaperReed instance with maintainable UAT sandbox fixtures."""
    user = container.identity.init_admin(username=username, password=password)
    actor = Actor(user_id=user.id, role=user.role, session_epoch=0)

    if scenario == "empty":
        return SandboxSeedResult(
            scenario=scenario,
            username=user.username,
            user_id=user.id,
            paper_count=0,
            folder_count=0,
            tag_count=0,
            annotation_count=0,
            note_count=0,
            project_count=0,
        )

    # 1. Folders (nested) & Tags
    f_root = container.library.create_folder(
        actor, FolderCreateRequest(name="低光增强 (LLIE)", sort_order=1)
    )
    f_freq = container.library.create_folder(
        actor, FolderCreateRequest(name="频域与小波", parent_id=f_root.id, sort_order=1)
    )
    f_retinex = container.library.create_folder(
        actor,
        FolderCreateRequest(name="Retinex 与 Transformer", parent_id=f_root.id, sort_order=2),
    )

    tag_specs = [
        ("Retinex", "#b45309"),
        ("Fourier", "#1d4ed8"),
        ("Wavelet", "#0f766e"),
        ("Code Available", "#15803d"),
        ("Baseline", "#6d28d9"),
    ]
    tags = {
        name: container.library.create_tag(actor, TagCreateRequest(name=name, color=color)).id
        for name, color in tag_specs
    }

    # 2. Seed realistic papers (real PDFs from datasets/papers/ when available, else synthetic)
    paper_specs = _demo_paper_specs(f_root.id, f_freq.id, f_retinex.id, tags)
    doc_ids: list[UUID] = []
    for spec in paper_specs:
        raw_pdf = _load_or_synthesize_pdf(
            papers_dir,
            spec["filename"],
            spec["title"],
            spec["fallback_pages"],
        )
        batch = container.ingestion.upload(
            actor,
            [UploadSource(filename=spec["filename"], chunks=[raw_pdf])],
        )
        doc_id = batch.items[0].doc_id
        assert doc_id is not None
        doc_ids.append(doc_id)

        container.library.update_metadata(
            actor,
            doc_id,
            MetadataPatchRequest(
                title=spec["title"],
                title_zh=spec["title_zh"],
                authors=spec["authors"],
                year=spec["year"],
                venue=spec["venue"],
                arxiv_id=spec.get("arxiv_id"),
                read_status=spec["read_status"],
                is_starred=spec["is_starred"],
                quick_note=spec["quick_note"],
                links=spec["links"],
            ),
        )
        container.library.set_ai_brief_zh(actor, doc_id, spec["brief_zh"])
        container.library.set_document_folders(actor, doc_id, spec["folders"])
        container.library.set_document_tags(actor, doc_id, spec["tags"])

    # 3. Synchronously drain L0 parse -> chunking -> publish so Reader & BM25 are immediately ready
    worker = WorkerRunner(container, worker_id="sandbox-seeder")

    async def _drain_local_jobs() -> None:
        for _ in range(30):
            processed = await worker.run_once(
                kinds=["parse_l0", "build_chunks", "publish_revision"],
                limit=16,
            )
            if processed == 0:
                break

    asyncio.run(_drain_local_jobs())

    # 4. Seed AI Summary, Annotation, and Paper Note on the first paper (Retinexformer)
    first_doc = doc_ids[0]
    container.summary.update_summary(
        actor,
        first_doc,
        SummaryUpdateRequest(
            abstract_md=(
                "针对传统两阶段 Retinex 忽略暗部噪声与退化耦合的问题，"
                "提出单阶段扰动建模框架 ORF 与光照引导 Transformer（IGT）。"
            ),
            keywords=["Low-Light Image Enhancement", "Retinex", "Transformer", "IG-MSA"],
            contributions_md=(
                "- 将低光退化显式建模为光照与反射分量的加性扰动，避免两阶段误差累积。\n"
                "- 设计 Illumination-Guided Multi-head Self-Attention（IG-MSA），"
                "用光照特征引导长程非局部交互。"
            ),
            method_md=(
                "先由光照估计器预测亮起图与光照特征 $F_{lu}$，再在 U-Net 风格的 IGT 骨干中用 "
                "$F_{lu}$ 调制注意力权重完成去噪与色偏修正。"
            ),
            experiments_md=(
                "在 LOL-v1 / LOL-v2-real / LOL-v2-syn 等基准上达到 SOTA 级别 PSNR/SSIM，"
                "参数量约 1.61M。"
            ),
            takeaways_md=(
                "适合作为后续频域/小波改进方案的统一对比基线；"
                "可重点检查 IG-MSA 的特征融合是逐元素乘还是拼接。"
            ),
        ),
    )

    annotation_count = 0
    blocks_resp = container.parsing.get_blocks(actor, first_doc)
    first_text_block = next(
        (b for b in blocks_resp.items if b.text_en and len(b.text_en.strip()) > 30),
        blocks_resp.items[0] if blocks_resp.items else None,
    )
    if first_text_block is not None:
        quote = (first_text_block.text_en or "")[:96].strip()
        container.anchoring.create_annotation(
            actor,
            first_doc,
            AnnotationCreateRequest(
                anchor=AnchorCreateRequest(
                    doc_id=first_doc,
                    carrier="structured_en",
                    origin_revision_id=blocks_resp.revision_id,
                    origin_block_id=first_text_block.id,
                    page_no=first_text_block.page_no,
                    bbox_list=[first_text_block.bbox] if first_text_block.bbox else [],
                    start_offset=0,
                    end_offset=len(quote),
                    text_quote=quote,
                ),
                color="amber",
                comment_md="核心动机段落：对比后续频域方法（DMFourLLIE / CWNet）时重点回看这里。",
            ),
        )
        annotation_count = 1

    container.notes.create_note(
        actor,
        NoteCreateRequest(
            scope_type="document",
            doc_id=first_doc,
            title="精读笔记 - IG-MSA 推导",
            body_md=(
                "# Retinexformer 精读笔记\n\n"
                "## 核心公式\n"
                "$$I_{lit} = I \\odot \\bar{L}, \\quad "
                "\\hat{I} = I_{lit} + \\mathcal{R}(I_{lit}, F_{lu})$$\n\n"
                "## 待核对问题\n"
                "- [ ] 核对源码中 `IG_MSA` 对光照特征 $F_{lu}$ 的维度变换。\n"
                "- [ ] 与 `DMFourLLIE` 的 2D-DFT 幅度分支对比高频噪声抑制效果。\n"
            ),
        ),
    )

    # 5. Seed a Research Project linking all 3 papers + a project note
    project = container.projects.create_project(
        actor,
        ProjectCreateRequest(
            name="LLIE 频域与 Retinex 横向调研",
            instructions_md=(
                "围绕低光图像增强（LLIE）对比空间域 Retinex（Retinexformer）与"
                "频域/小波方法（DMFourLLIE、CWNet）。\n"
                "回答时优先引用原文实验指标与消融数据，明确区分作者声称与实验支撑。"
            ),
            doc_ids=doc_ids,
        ),
    )
    container.notes.create_note(
        actor,
        NoteCreateRequest(
            scope_type="project",
            project_id=project.project.id,
            title="组会对比大纲",
            body_md=(
                "# LLIE 方法横向对比（沙盒示例）\n\n"
                "| 方法 | 年份 | 核心范式 | 关注点 |\n"
                "| --- | --- | --- | --- |\n"
                "| Retinexformer | 2023 | 单阶段 Retinex + Transformer | IG-MSA 光照引导 |\n"
                "| DMFourLLIE | 2024 | 双阶段 2D-DFT 幅度/相位解耦 | 亮度与结构分离 |\n"
                "| CWNet | 2025 | 因果小波分解 (DWT) | 高低频子带去耦 |\n"
            ),
        ),
    )

    return SandboxSeedResult(
        scenario=scenario,
        username=user.username,
        user_id=user.id,
        paper_count=len(doc_ids),
        folder_count=3,
        tag_count=len(tags),
        annotation_count=annotation_count,
        note_count=2,
        project_count=1,
    )
