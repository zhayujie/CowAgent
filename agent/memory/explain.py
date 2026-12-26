"""
Read-only explanation of a memory search

``MemoryManager`` keeps the result list of every ranking stage; this module
compares those lists to say how each candidate got its place. It never scores
anything itself, so an explanation cannot disagree with the search it explains.
"""

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

from agent.memory.storage import SearchResult

# Candidates listed in one explanation. Returned results are always listed.
MAX_EXPLAINED_CANDIDATES = 20

# Why a candidate was or was not returned.
RETURNED = "returned"
BELOW_MIN_SCORE = "below_min_score"
BEYOND_TOP_K = "beyond_top_k"

# State of an optional stage. A failed stage is skipped by the search.
STAGE_OFF = "off"
STAGE_OK = "ok"
STAGE_FAILED = "failed"


@dataclass
class SearchStages:
    """Result lists of one search, in pipeline order."""
    max_results: int
    min_score: float
    vector_state: str = STAGE_OFF
    vector: List[SearchResult] = field(default_factory=list)
    keyword: List[SearchResult] = field(default_factory=list)
    merged: List[SearchResult] = field(default_factory=list)  # fused and decayed
    passed: List[SearchResult] = field(default_factory=list)  # reached min_score
    reranked: List[SearchResult] = field(default_factory=list)
    boosted: List[SearchResult] = field(default_factory=list)

    @property
    def top(self) -> List[SearchResult]:
        return self.boosted[:self.max_results]


@dataclass
class CandidateExplanation:
    """How one candidate moved through the ranking. Ranks start at 1.

    Holds the file position only: no snippet, chunk id or user id.
    """
    path: str
    start_line: int
    end_line: int
    outcome: str
    vector_rank: Optional[int]
    keyword_rank: Optional[int]
    fused_score: float  # before decay
    decay: float
    merged_score: float  # after decay, compared with min_score
    merged_rank: int
    # None from here on for a candidate below min_score
    rerank_score: Optional[float] = None  # None too when no rerank was applied
    reranked_rank: Optional[int] = None
    boost: Optional[float] = None  # None too when no boost was applied
    final_score: Optional[float] = None
    final_rank: Optional[int] = None


@dataclass
class SearchExplanation:
    max_results: int
    min_score: float
    vector_state: str
    rerank_state: str
    boost_state: str
    vector_count: int
    keyword_count: int
    returned: int
    total: int  # candidates before the listing was bounded
    index_dirty: bool  # a real search would sync first
    candidates: List[CandidateExplanation]


def _ranks(results: List[SearchResult], key: Callable) -> Dict[tuple, int]:
    """Best 1-based rank per chunk."""
    ranks: Dict[tuple, int] = {}
    for rank, result in enumerate(results, 1):
        ranks.setdefault(key(result), rank)
    return ranks


def _stage_state(enabled: bool, before: list, after: list) -> str:
    """A ranking stage hands back its input list itself when it fails."""
    if not enabled:
        return STAGE_OFF
    return STAGE_FAILED if before and after is before else STAGE_OK


def build_explanation(
    stages: SearchStages,
    *,
    key: Callable[[SearchResult], tuple],
    decay: Callable[[str], float],
    rerank_enabled: bool,
    boost_enabled: bool,
    index_dirty: bool,
    max_candidates: int = MAX_EXPLAINED_CANDIDATES,
) -> SearchExplanation:
    """Compare the stage lists: returned results first, then the ones cut."""
    vector_ranks = _ranks(stages.vector, key)
    keyword_ranks = _ranks(stages.keyword, key)
    merged_ranks = _ranks(stages.merged, key)
    reranked_ranks = _ranks(stages.reranked, key)
    final_ranks = _ranks(stages.boosted, key)
    merged = {key(r): r for r in stages.merged}
    reranked = {key(r): r for r in stages.reranked}

    rerank_state = _stage_state(rerank_enabled, stages.passed, stages.reranked)
    boost_state = _stage_state(boost_enabled, stages.reranked, stages.boosted)

    ordered = stages.boosted + [r for r in stages.merged if key(r) not in final_ranks]
    listed = ordered[:max(max_candidates, len(stages.top))]

    candidates = []
    for result in listed:
        k = key(result)
        multiplier = decay(result.path)
        merged_score = merged[k].score
        candidate = CandidateExplanation(
            path=result.path,
            start_line=result.start_line,
            end_line=result.end_line,
            outcome=BELOW_MIN_SCORE,
            vector_rank=vector_ranks.get(k),
            keyword_rank=keyword_ranks.get(k),
            fused_score=merged_score / multiplier,
            decay=multiplier,
            merged_score=merged_score,
            merged_rank=merged_ranks[k],
        )
        if k in final_ranks:
            candidate.final_rank = final_ranks[k]
            candidate.final_score = result.score
            candidate.reranked_rank = reranked_ranks[k]
            candidate.outcome = (
                RETURNED if candidate.final_rank <= stages.max_results else BEYOND_TOP_K
            )
            before_boost = reranked[k].score
            if rerank_state == STAGE_OK:
                candidate.rerank_score = before_boost
            if boost_state == STAGE_OK and before_boost:
                candidate.boost = result.score / before_boost
        candidates.append(candidate)

    return SearchExplanation(
        max_results=stages.max_results,
        min_score=stages.min_score,
        vector_state=stages.vector_state,
        rerank_state=rerank_state,
        boost_state=boost_state,
        vector_count=len(stages.vector),
        keyword_count=len(stages.keyword),
        returned=len(stages.top),
        total=len(ordered),
        index_dirty=index_dirty,
        candidates=candidates,
    )
