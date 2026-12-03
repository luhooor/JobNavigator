"""Contract tests for the Custom provider — any OpenAI-compatible endpoint at a configurable
address (a hosted router, a proxy, a self-hosted gateway), keyed per account like OpenAI."""
import pytest

from backend.analyzer import llm_client
from backend.analyzer.llm_client import NonRetryableLLMError


BASE = "https://api.example.com/v1"


def _fake_openai(captured):
    async def fake(prompt, system, model, api_key, max_tokens, base_url=None,
                   extra_body=None, effort=""):
        captured.update(prompt=prompt, model=model, api_key=api_key, base_url=base_url,
                        max_tokens=max_tokens, effort=effort, extra_body=extra_body)
        return {"text": "ok", "usage": {"input_tokens": 1, "output_tokens": 1,
                                        "cache_read_tokens": 0, "cache_write_tokens": 0}}
    return fake


@pytest.mark.asyncio
async def test_dispatch_sends_the_configured_address_and_key(monkeypatch):
    """The address comes from the setting/env, the key from the account's own slot."""
    captured = {}
    monkeypatch.setattr(llm_client, "_call_openai", _fake_openai(captured))
    monkeypatch.setattr(llm_client, "local_base_url", lambda provider, db=None: BASE)

    await llm_client._dispatch(provider="custom", model="deepseek-v4.1-flash", api_key="sk-orvix",
                               prompt="the question", system="s", max_tokens=10,
                               cached_prefix="the resume")

    assert captured["base_url"] == BASE
    assert captured["api_key"] == "sk-orvix"
    assert captured["model"] == "deepseek-v4.1-flash"
    # Non-Anthropic provider: the prefix is concatenated, never sent as a cache block.
    assert captured["prompt"] == "the resume\n\nthe question"
    # A foreign gateway must not be sent LM Studio's or OpenRouter's extra fields.
    assert captured["extra_body"] is None
    assert captured["effort"] == ""


@pytest.mark.asyncio
async def test_missing_address_is_named_and_not_retried(monkeypatch):
    """No address is a config error: a request to "" would fail as an opaque SDK error."""
    captured = {}
    monkeypatch.setattr(llm_client, "_call_openai", _fake_openai(captured))
    monkeypatch.setattr(llm_client, "local_base_url", lambda provider, db=None: "")

    with pytest.raises(NonRetryableLLMError, match="No address for the Custom endpoint"):
        await llm_client._dispatch("custom", "m", "sk", "p", "s", 10)
    assert captured == {}          # nothing was sent


@pytest.mark.asyncio
async def test_missing_key_is_named_and_not_retried(monkeypatch):
    captured = {}
    monkeypatch.setattr(llm_client, "_call_openai", _fake_openai(captured))
    monkeypatch.setattr(llm_client, "local_base_url", lambda provider, db=None: BASE)
    monkeypatch.delenv("CUSTOM_API_KEY", raising=False)

    with pytest.raises(NonRetryableLLMError, match="No API key for the Custom endpoint"):
        await llm_client._dispatch("custom", "m", "", "p", "s", 10)
    assert captured == {}


def test_env_key_is_used_when_the_slot_is_empty(monkeypatch):
    """`CUSTOM_API_KEY` in .env stands in for an empty per-provider key, as for the other
    keyed providers (owner and members on 'inherit')."""
    monkeypatch.setenv("CUSTOM_API_KEY", "sk-from-env")
    assert llm_client._custom_key("") == "sk-from-env"
    assert llm_client._custom_key("sk-own") == "sk-own"


def test_output_cap_always_gives_custom_headroom():
    """A gateway may serve a model that reasons by default, and Custom has no effort picker to
    lower it: without the room a scoring call (600 tokens) spends its whole cap on reasoning and
    returns no text (seen with orvix/deepseek-v4.1-flash)."""
    from backend.analyzer.llm_client import _output_cap, REASONING_HEADROOM
    assert _output_cap("custom", 600, "") == 600 + REASONING_HEADROOM
    assert _output_cap("custom", 600, "none") == 600


def test_model_is_required(monkeypatch):
    """A keyed API provider cannot fall back to the model's own default the way a CLI can."""
    with pytest.raises(NonRetryableLLMError, match="No model picked for the Custom endpoint"):
        llm_client._require_model("custom", "")


def test_provider_and_key_setting_are_registered():
    """Three tables must agree: the settings validator, the key map, and the dispatcher's."""
    from backend.seed import ENUM_SETTING_VALUES, DEFAULT_SETTINGS
    from backend.accounts.settings import PROVIDER_KEY_SETTINGS

    assert "custom" in ENUM_SETTING_VALUES["llm_provider"]
    assert "custom" in ENUM_SETTING_VALUES["scoring_llm_provider"]
    assert PROVIDER_KEY_SETTINGS["custom"] == "custom_api_key"
    assert "custom_api_key" in DEFAULT_SETTINGS
    assert "custom_base_url" in DEFAULT_SETTINGS
    assert llm_client._KEYED_PROVIDERS["custom"] == "the Custom endpoint"


def test_the_address_setting_and_env_var_are_the_same_pair():
    from backend.analyzer.llm_client import LOCAL_LLM_URLS
    assert LOCAL_LLM_URLS["custom"][:2] == ("custom_base_url", "CUSTOM_BASE_URL")


@pytest.mark.asyncio
async def test_autofill_streams_natively(monkeypatch):
    """Custom is OpenAI-compatible, so autofill animates token by token instead of a
    simulated chunking of one blocking answer."""
    captured = {}

    async def fake_stream(prompt, system, model, api_key, max_tokens, base_url=None,
                          effort="", feature=""):
        captured.update(base_url=base_url, model=model, feature=feature)
        yield "ok"

    monkeypatch.setattr(llm_client, "_stream_openai", fake_stream)
    monkeypatch.setattr(llm_client, "local_base_url", lambda provider, db=None: BASE)
    monkeypatch.setattr(llm_client, "resolve_llm_config", lambda feature="", db=None: {
        "provider": "custom", "model": "deepseek-v4.1-flash", "api_key": "sk", "effort": ""})

    chunks = [c async for c in llm_client.call_autofill_llm_stream("q", "s", 100)]
    assert chunks == ["ok"]
    assert captured["base_url"] == BASE
    assert captured["feature"] == "autofill"


@pytest.mark.asyncio
async def test_catalog_reads_models_from_the_custom_address(monkeypatch):
    import backend.api.routes_llm as rl
    seen = {}

    class _Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"data": [{"id": "deepseek-v4.1-flash", "name": "DeepSeek V4.1 Flash"},
                             {"id": "glm-5.3"}]}

    class _Client:
        def __init__(self, *_a, **_k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

        async def get(self, url, headers=None):
            seen["url"] = url
            seen["headers"] = headers
            return _Resp()

    monkeypatch.setattr(rl.httpx, "AsyncClient", _Client)
    models = await rl._fetch_custom("sk-orvix", BASE)

    assert seen["url"] == BASE + "/models"
    assert seen["headers"] == {"Authorization": "Bearer sk-orvix"}
    assert models == [{"id": "deepseek-v4.1-flash", "name": "DeepSeek V4.1 Flash"},
                      {"id": "glm-5.3", "name": "glm-5.3"}]
