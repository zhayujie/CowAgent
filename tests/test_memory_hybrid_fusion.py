from agent.memory.manager import MemoryManager
from agent.memory.storage import SearchResult


def _result(label, score):
    """Build a SearchResult keyed by a distinct path so each is a unique chunk."""
    return SearchResult(
        path=f"memory/shared/{label}.md",
        start_line=1,
        end_line=1,
        score=score,
        snippet=f"snippet {label}",
        source="memory",
        user_id=None,
    )


def _merge(vector_results, keyword_results, vector_weight=0.7, keyword_weight=0.3):
    # _merge_results only touches static methods, so a bare instance is enough
    # and avoids opening a real MemoryStorage/embedding provider.
    manager = MemoryManager.__new__(MemoryManager)
    return manager._merge_results(vector_results, keyword_results, vector_weight, keyword_weight)


def test_top_of_both_channels_scores_one():
    merged = _merge([_result("a", 0.9)], [_result("a", 2.0)])
    assert len(merged) == 1
    assert abs(merged[0].score - 1.0) < 1e-9


def test_equal_fusion_scores_keep_first_seen_order():
    first = [_result(f"first-{rank}", 1.0 / rank) for rank in range(1, 5)]
    second = [_result(f"second-{rank}", 1.0 / rank) for rank in range(1, 5)]
    for vectors, keywords in [(first, second), (second, first)]:
        merged = _merge(vectors, keywords, vector_weight=0.5, keyword_weight=0.5)
        expected = [hit.path for pair in zip(vectors, keywords) for hit in pair]
        assert [result.path for result in merged] == expected


def test_agreement_outranks_single_channel_top():
    # "b" is second for vectors but also the keyword hit; it must beat "a",
    # which only the vector channel returned, even at rank one.
    merged = _merge([_result("a", 0.9), _result("b", 0.8)], [_result("b", 3.0)])
    assert [r.path for r in merged] == ["memory/shared/b.md", "memory/shared/a.md"]


def test_keyword_only_mode_still_tops_out_at_one():
    # Without an embedding provider the keyword channel is all there is; its
    # top hit must not be capped at keyword_weight, or a configured min_score
    # above 0.3 would silently empty every search.
    merged = _merge([], [_result("k", 1.0)])
    assert abs(merged[0].score - 1.0) < 1e-9


def test_single_channel_hits_clear_default_min_score():
    # A deep single-channel hit still clears the default 0.1 cutoff; only
    # the final top-k decides what is returned.
    keyword = [_result(f"k{i}", 1.0 / (i + 1)) for i in range(20)]
    merged = _merge([], keyword)
    assert min(r.score for r in merged) > 0.1


def test_fusion_is_invariant_to_score_scale():
    # Rank normalization depends on order, not magnitude: scaling keyword
    # scores by 10x must not change the merged ranking or scores.
    vector = [_result("v1", 0.9), _result("v2", 0.5)]
    keyword_low = [_result("k1", 0.4)]
    keyword_high = [_result("k1", 4.0)]

    low = _merge(vector, keyword_low)
    high = _merge(vector, keyword_high)

    assert [r.path for r in low] == [r.path for r in high]
    assert [r.score for r in low] == [r.score for r in high]


def test_weight_validation_and_degradation():
    # Negative weights are clamped to 0; an all-zero (or non-numeric) pair
    # falls back to equal weighting instead of yielding a meaningless score.
    assert MemoryManager._normalize_weights(-0.5, 0.3) == (0.0, 0.3)
    assert MemoryManager._normalize_weights(0.7, 0.0) == (0.7, 0.0)
    assert MemoryManager._normalize_weights(0.0, 0.0) == (0.5, 0.5)
    assert MemoryManager._normalize_weights(-1.0, -2.0) == (0.5, 0.5)
    assert MemoryManager._normalize_weights("x", "y") == (0.5, 0.5)
    # Non-finite weights (inf/nan) must be clamped too: inf passes `> 0` and
    # would otherwise propagate into the fused score.
    assert MemoryManager._normalize_weights(float("inf"), 0.3) == (0.0, 0.3)
    assert MemoryManager._normalize_weights(0.7, float("nan")) == (0.7, 0.0)
    assert MemoryManager._normalize_weights(float("inf"), float("nan")) == (0.5, 0.5)

    # A bad weight config must not produce negative scores or crash.
    merged = _merge([_result("a", 0.9)], [], vector_weight=-1.0, keyword_weight=-1.0)
    assert all(r.score >= 0.0 for r in merged)
