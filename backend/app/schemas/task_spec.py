"""任务描述文件（TaskSpec）的数据模型与校验规则。

对应《规格书》第 1 章 Machine-Readable Spec 与 1.3 节校验规则。
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

DocType = Literal["pdf", "docx", "pptx", "md", "txt", "image"]
ChunkType = Literal["fixed", "recursive", "parent_child"]
Splitter = Literal["token", "char"]
MergePolicy = Literal["union", "priority"]
RetrieverMode = Literal["dense", "sparse", "hybrid"]
FusionMode = Literal["rrf", "weighted"]
Device = Literal["cuda:0", "cpu"]
Provider = Literal["dashscope", "openai_compat"]
CitationGranularity = Literal["none", "sentence", "paragraph"]
AccessModel = Literal["rbac", "rbac_abac"]
FilterInjection = Literal["pre_filter", "post_filter"]
LabelField = Literal["tenant_id", "dept", "level"]
EvalFramework = Literal["ragas", "custom"]
EvalMetric = Literal[
    "context_recall",
    "context_precision",
    "faithfulness",
    "answer_relevancy",
    "citation_accuracy",
    "refusal_rate",
    "p95_latency",
]

TASK_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]{3,63}$")
KB_ID_PATTERN = re.compile(r"^kb_[a-z0-9_]{2,32}$")


class SpecValidationError(ValueError):
    """任务描述文件校验失败。进程启动时捕获并退出码 2。"""


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CorpusScope(_StrictModel):
    kb_ids: list[str] = Field(min_length=1, max_length=8)
    merge_policy: MergePolicy = "union"

    @field_validator("kb_ids")
    @classmethod
    def _validate_kb_ids(cls, value: list[str]) -> list[str]:
        for kb_id in value:
            if not KB_ID_PATTERN.fullmatch(kb_id):
                raise ValueError(f"kb_id 非法：{kb_id}，必须匹配 ^kb_[a-z0-9_]{{2,32}}$")
        if len(set(value)) != len(value):
            raise ValueError("kb_ids 存在重复项")
        return value


class ChunkStrategy(_StrictModel):
    type: ChunkType
    splitter: Splitter = "token"
    child_size: int = Field(300, ge=64, le=1024)
    child_overlap: int = Field(60, ge=0, le=256)
    parent_size: int = Field(1200, ge=256, le=4096)
    min_chunk_chars: int = Field(80, ge=20)

    @model_validator(mode="after")
    def _check_consistency(self) -> ChunkStrategy:
        if self.child_overlap >= self.child_size:
            raise ValueError("child_overlap 必须小于 child_size")
        if self.type == "parent_child" and self.parent_size < self.child_size * 2:
            raise ValueError("parent_child 策略要求 parent_size >= child_size * 2")
        return self


class DenseEmbedding(_StrictModel):
    name: str = "BAAI/bge-m3"
    dim: int = 1024
    device: Device = "cuda:0"
    normalize: bool = True
    batch_size: int = Field(16, ge=1, le=128)

    @field_validator("dim")
    @classmethod
    def _validate_dim(cls, value: int) -> int:
        if value != 1024:
            raise ValueError("bge-m3 稠密向量维度固定为 1024")
        return value


class SparseEmbedding(_StrictModel):
    enabled: bool = True
    source: Literal["bge_m3_lexical"] = "bge_m3_lexical"


class EmbeddingModel(_StrictModel):
    dense: DenseEmbedding = Field(default_factory=DenseEmbedding)
    sparse: SparseEmbedding = Field(default_factory=SparseEmbedding)


class RetrieverWeights(_StrictModel):
    dense: float = Field(1.0, ge=0, le=2)
    sparse: float = Field(0.8, ge=0, le=2)
    bm25: float = Field(0.6, ge=0, le=2)


class TopK(_StrictModel):
    dense: int = Field(40, ge=1, le=200)
    sparse: int = Field(40, ge=1, le=200)
    bm25: int = Field(40, ge=1, le=200)
    fused: int = Field(20, ge=1, le=200)
    final: int = Field(8, ge=1, le=50)

    @model_validator(mode="after")
    def _check_order(self) -> TopK:
        if not (self.dense >= self.fused >= self.final):
            raise ValueError("top_k 必须满足 dense >= fused >= final")
        return self


class RetrievalFilters(_StrictModel):
    time_range: list[str] | None = Field(default=None, max_length=2)
    dept: list[str] | None = None
    doc_type: list[DocType] | None = None

    @field_validator("time_range")
    @classmethod
    def _validate_time_range(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        if len(value) != 2:
            raise ValueError("time_range 必须为 [开始日期, 结束日期]")
        for item in value:
            date.fromisoformat(item)
        if value[0] > value[1]:
            raise ValueError("time_range 起始日期不得晚于结束日期")
        return value


class Hop(_StrictModel):
    """多跳二次检索判定。

    判定本身是一次**非流式**大模型调用，实测 0.7–2.9s，且发生在首字之前，
    用户全程白屏。因此两道闸：先按规则挡掉明显的单意图短问题，
    剩下的再交给快模型判定（这件事不需要 qwen-max 的推理能力）。
    """

    enabled: bool = True
    # 判定用快模型。同一批问题实测 qwen-max 0.7–2.9s，qwen-turbo 稳定在 0.3s 上下，
    # 而判定结果（要不要二次检索、子查询是什么）质量差异不可见。
    model: str = "qwen-turbo"
    max_tokens: int = Field(96, ge=16, le=256)
    # 问题短于该字数、且不含并列/比较/递进词时，直接判定为单意图，跳过 LLM 判定。
    # 12 份语料实测：这类短问题的子查询几乎都是原问句的同义改写，
    # 二次检索召回的是近重复段落，进 prompt 后又被预算截断，纯亏延迟。
    # 取 10 是为了不误伤「第二供应商什么时候到位」这类 11 字的真实多跳问题。
    min_chars: int = Field(10, ge=0, le=100)


class Retriever(_StrictModel):
    mode: RetrieverMode
    fusion: FusionMode = "rrf"
    rrf_k: int = Field(60, ge=1, le=200)
    weights: RetrieverWeights = Field(default_factory=RetrieverWeights)
    top_k: TopK = Field(default_factory=TopK)
    filters: RetrievalFilters = Field(default_factory=RetrievalFilters)
    hop: Hop = Field(default_factory=Hop)


class Reranker(_StrictModel):
    model: str = "BAAI/bge-reranker-v2-m3"
    top_n: int = Field(8, ge=1, le=50)
    batch_size: int = Field(16, ge=1, le=64)
    # 空召回保护阈值，只拦截"几乎没召回到东西"的问题。
    # 12 份跨文体语料实测（scripts/calibrate_v3.py，70 条域内 + 26 条域外）：
    #   域内 top1 min=0.069 / 中位 0.747；域外易负例 min=0.001，
    #   但共享实体的难负例最高到 0.926（"2025年第四季度营收是多少"）。
    # 两者完全重叠，不存在能把可答与不可答分开的绝对阈值：
    # 阈值提到 0.30 时域内误拒 9/70，难负例仍有 4/20 放行。
    # 因此该值只用于拦截近乎零分的空召回，不承担"可答性判定"，
    # 可答性由生成层依据证据是否充分判定（见 prompt 第 4 条规则）。
    score_threshold: float = Field(0.02, ge=0, le=1)
    # 「未溯源」判定线：覆盖率低于该值时前端标注"未完全溯源"。
    # 覆盖率语义：引用标记覆盖其之前的内容，最后一个标记之前的全部算已溯源；
    # Markdown 标题块与以冒号结尾的引导句不计入分母。指标实际回答的是
    # "引用之后是否还有无据内容"，而不是"每句话是否都标了编号"——后者
    # qwen-max 做不到（提示词已明确要求逐条标注，实测仍会整篇只标一次）。
    # 12 份语料实测：域内 12 条回答覆盖率为 1.0；模型"先引用再自由发挥"时
    # 降到 0.5 及以下，取 0.5 正好把这类回答标出来。
    coverage_threshold: float = Field(0.5, ge=0, le=1)


class Generator(_StrictModel):
    provider: Provider = "dashscope"
    model: str = "qwen-max"
    temperature: float = Field(0.2, ge=0, le=2)
    top_p: float = Field(0.8, ge=0, le=1)
    max_tokens: int = Field(2048, ge=64, le=8192)
    history_turns: int = Field(5, ge=0, le=20)
    stream: bool = True
    context_token_budget: int = Field(6000, ge=1024, le=28000)
    timeout_s: int = Field(30, ge=5, le=120)


class AccessControl(_StrictModel):
    model: AccessModel = "rbac_abac"
    default_deny: bool = True
    filter_injection: FilterInjection = "pre_filter"
    label_fields: list[LabelField] = Field(default_factory=lambda: ["tenant_id", "dept", "level"])

    @field_validator("filter_injection")
    @classmethod
    def _forbid_post_filter(cls, value: FilterInjection) -> FilterInjection:
        if value == "post_filter":
            raise ValueError("filter_injection 仅允许 pre_filter，post_filter 只可用于降级审计")
        return value


class FaqConfig(_StrictModel):
    """标准问答对（FAQ）匹配配置。"""

    enabled: bool = True
    # query 与 FAQ 问题的语义相似度阈值（余弦，bge-m3 已归一化）
    similarity_threshold: float = Field(0.85, ge=0, le=1)
    # 单次匹配最多参与比较的 FAQ 条数（按 kb 加载后截断，保护极端情况）
    max_candidates: int = Field(500, ge=1, le=5000)
    # 语义缓存相似度阈值：query 与历史问题相似到该值以上直接复用答案
    cache_similarity_threshold: float = Field(0.92, ge=0, le=1)


class EvalMetrics(_StrictModel):
    enabled: bool = True
    framework: EvalFramework = "ragas"
    metrics: list[EvalMetric] = Field(
        default_factory=lambda: [
            "context_recall",
            "faithfulness",
            "citation_accuracy",
            "refusal_rate",
            "p95_latency",
        ],
        min_length=1,
    )
    dataset_path: str = "data/eval/golden_200.jsonl"
    sample_size: int = Field(200, ge=10)
    thresholds: dict[str, float] = Field(
        default_factory=lambda: {
            "context_recall": 0.85,
            "faithfulness": 0.85,
            "citation_accuracy": 0.90,
            # 域内误拒率（越低越好）：该答的必须答
            "refusal_rate": 0.15,
            # 负例正确拒答率（越高越好）：不该答的别硬答
            "negative_refusal_rate": 0.90,
            "p95_latency": 8.0,
        }
    )


class ParsingConfig(_StrictModel):
    """文档解析 v2 开关。默认全关，保证升级期间行为与旧版一致。"""

    engine: Literal["legacy", "layout"] = "legacy"
    image_root: str = "data/images"
    ir_root: str = "data/ir"
    vision_enabled: bool = False
    ocr_enabled: bool = False
    max_vision_calls: int = Field(default=20, ge=0, le=200)
    ir_max_bytes: int = Field(default=20 * 1024 * 1024, ge=1024)
    keep_old_versions: bool = True



class TaskSpec(_StrictModel):
    """一次问答任务的完整行为描述，由 YAML 文件加载。"""

    task_id: str
    corpus_scope: CorpusScope
    doc_types: list[DocType] = Field(min_length=1)
    chunk_strategy: ChunkStrategy
    embedding_model: EmbeddingModel = Field(default_factory=EmbeddingModel)
    retriever: Retriever
    reranker: Reranker = Field(default_factory=Reranker)
    generator: Generator = Field(default_factory=Generator)
    citation_required: CitationGranularity = "paragraph"
    access_control: AccessControl = Field(default_factory=AccessControl)
    faq: FaqConfig = Field(default_factory=FaqConfig)
    eval_metrics: EvalMetrics = Field(default_factory=EvalMetrics)
    parsing: ParsingConfig = Field(default_factory=ParsingConfig)

    @field_validator("task_id")
    @classmethod
    def _validate_task_id(cls, value: str) -> str:
        if not TASK_ID_PATTERN.fullmatch(value):
            raise ValueError(f"task_id 非法：{value}，必须匹配 ^[a-z][a-z0-9_]{{3,63}}$")
        return value

    @field_validator("doc_types")
    @classmethod
    def _validate_doc_types(cls, value: list[DocType]) -> list[DocType]:
        if len(set(value)) != len(value):
            raise ValueError("doc_types 存在重复项")
        return value

    @model_validator(mode="after")
    def _apply_cross_rules(self) -> TaskSpec:
        if self.retriever.mode == "hybrid":
            weights = self.retriever.weights
            if weights.dense + weights.sparse + weights.bm25 <= 0:
                raise ValueError("hybrid 模式下三路权重之和必须大于 0")
        if self.citation_required != "none" and not self.generator.stream:
            # 规则 4：要求引用时强制开启流式，保证 citation 帧可增量下发
            self.generator.stream = True
        return self

    @classmethod
    def load(cls, path: str | Path) -> TaskSpec:
        """从 YAML 文件加载并校验，失败抛 SpecValidationError。"""
        spec_path = Path(path)
        if not spec_path.is_file():
            raise SpecValidationError(f"任务描述文件不存在：{spec_path}")
        try:
            raw: Any = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            raise SpecValidationError(f"任务描述文件 YAML 解析失败：{exc}") from exc
        if not isinstance(raw, dict):
            raise SpecValidationError("任务描述文件顶层必须是映射结构")
        try:
            return cls.model_validate(raw)
        except ValidationError as exc:
            raise SpecValidationError(cls._format_errors(exc)) from exc

    @staticmethod
    def _format_errors(exc: ValidationError) -> str:
        lines = []
        for err in exc.errors():
            loc = ".".join(str(part) for part in err["loc"]) or "<root>"
            lines.append(f"  - {loc}: {err['msg']}")
        return "任务描述文件校验失败：\n" + "\n".join(lines)

    def dump(self) -> dict[str, Any]:
        return self.model_dump(mode="json")
