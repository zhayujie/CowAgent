"""AssetFeed embedding vendor and remote reranker."""
import os
import sys
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
from agent.memory.embedding.factory import create_default_embedding_provider  # noqa: E402
from agent.memory.reranker import AssetFeedReranker, clear_reranker_cache, create_reranker  # noqa: E402


def test_embedding_provider_uses_assetfeed_defaults():
    values = {"embedding_provider": "assetfeed", "assetfeed_api_key": "af-test"}
    with mock.patch.object(config, "conf", lambda: dict(values)):
        provider = create_default_embedding_provider()
    assert provider.model == "assetfeed/assetfeed-embed-v1"
    assert provider.api_base == "https://api.assetfeed.com/api/v1/models"
    assert provider.dimensions == 1024 and provider.max_batch_size == 64


def test_embedding_provider_without_key_is_disabled():
    with mock.patch.object(config, "conf", lambda: {"embedding_provider": "assetfeed"}):
        assert create_default_embedding_provider() is None


def _response(payload):
    resp = mock.Mock()
    resp.json.return_value = payload
    return resp


def test_reranker_is_registered_and_maps_scores_by_index():
    clear_reranker_cache()
    reranker = create_reranker("assetfeed")
    assert isinstance(reranker, AssetFeedReranker)
    payload = {"results": [{"index": 1, "relevance_score": 0.9}, {"index": 0, "relevance_score": 0.1}]}
    with mock.patch.object(config, "conf", lambda: {"assetfeed_api_key": "af-test"}), \
            mock.patch("requests.post", return_value=_response(payload)) as post:
        scores = reranker.rerank("q", ["a", "b"])
    assert scores == [0.1, 0.9]
    body = post.call_args.kwargs["json"]
    assert body["model"] == "assetfeed/assetfeed-rerank-v1" and body["documents"] == ["a", "b"]
    assert post.call_args.kwargs["headers"]["Authorization"] == "Bearer af-test"


def test_reranker_batches_over_100_documents():
    def fake_post(url, **kwargs):
        docs = kwargs["json"]["documents"]
        return _response({"results": [{"index": i, "relevance_score": 1.0} for i in range(len(docs))]})

    with mock.patch.object(config, "conf", lambda: {"assetfeed_api_key": "af-test"}), \
            mock.patch("requests.post", side_effect=fake_post) as post:
        scores = AssetFeedReranker().rerank("q", ["d"] * 150)
    assert len(scores) == 150 and post.call_count == 2


def test_reranker_without_key_raises():
    with mock.patch.object(config, "conf", lambda: {}):
        try:
            AssetFeedReranker().rerank("q", ["a"])
        except RuntimeError:
            return
    raise AssertionError("expected RuntimeError")


def test_embedding_request_sends_dimensions_and_input_type():
    values = {"embedding_provider": "assetfeed", "assetfeed_api_key": "af-test"}
    with mock.patch.object(config, "conf", lambda: dict(values)):
        provider = create_default_embedding_provider()
    reply = _response({"data": [{"index": 0, "embedding": [0.1]}]})
    with mock.patch("requests.post", return_value=reply) as post:
        provider.embed_query("q")
        provider.embed_batch(["d"])
    assert post.call_args_list[0].kwargs["json"]["input_type"] == "query"
    assert post.call_args_list[1].kwargs["json"]["input_type"] == "document"
    assert post.call_args_list[1].kwargs["json"]["dimensions"] == 1024
    assert post.call_args_list[1].args[0] == "https://api.assetfeed.com/api/v1/models/embeddings"
