import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.extractor import ExtractionError, OpenAICompatibleExtractor, MiniMaxExtractor
from app.main import create_app


@pytest.fixture(autouse=True)
def clean_model_env(monkeypatch):
    for name in ("AI_PROVIDER", "OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_MODEL",
                 "MINIMAX_API_KEY", "MINIMAX_BASE_URL", "MINIMAX_MODEL"):
        monkeypatch.delenv(name, raising=False)


def test_generic_config_and_actual_request(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fake-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://custom.example/v2/")
    monkeypatch.setenv("OPENAI_MODEL", "custom-model")
    original = httpx.Client
    def respond(request):
        assert str(request.url) == "https://custom.example/v2/chat/completions"
        assert request.headers["Authorization"] == "Bearer fake-key"
        body = json.loads(request.content)
        assert body["model"] == "custom-model"
        assert "reasoning_effort" not in body
        assert body["tool_choice"]["function"]["name"] == "extract_quote"
        return httpx.Response(200, json={"choices": [{"message": {"tool_calls": [
            {"function": {"name": "extract_quote", "arguments": '{"customer_name":"测试客户"}'}}
        ]}}]})
    monkeypatch.setattr(httpx, "Client", lambda **kw: original(transport=httpx.MockTransport(respond), **kw))
    assert OpenAICompatibleExtractor().extract("客户：测试客户").customer_name == "测试客户"


def test_legacy_config_and_new_values_take_precedence(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "minimax")
    monkeypatch.setenv("MINIMAX_API_KEY", "old-key")
    monkeypatch.setenv("MINIMAX_BASE_URL", "https://legacy.example/v1")
    monkeypatch.setenv("MINIMAX_MODEL", "old-model")
    model = OpenAICompatibleExtractor()
    assert (model.key, model.base_url, model.model) == ("old-key", "https://legacy.example/v1", "old-model")
    monkeypatch.setenv("OPENAI_API_KEY", "new-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://new.example/v1/")
    monkeypatch.setenv("OPENAI_MODEL", "new-model")
    model = OpenAICompatibleExtractor()
    assert (model.key, model.base_url, model.model) == ("new-key", "https://new.example/v1", "new-model")


def test_legacy_defaults_and_import(monkeypatch):
    monkeypatch.setenv("MINIMAX_API_KEY", "fake-legacy-key")
    a = OpenAICompatibleExtractor()
    b = MiniMaxExtractor()
    assert a.base_url == b.base_url == "https://api.minimax.cn/v1"
    assert a.model == b.model == "MiniMax-M3.1-Flash"


@pytest.mark.parametrize("key,base,model,code", [
    ("", "https://example.com/v1", "demo", "missing_key"),
    ("fake", "https://example.com/v1", "", "missing_model"),
    ("fake", "", "demo", "invalid_config"),
    ("fake", "not-a-url", "demo", "invalid_config"),
    ("fake", "https://example.com:invalid/v1", "demo", "invalid_config"),
])
def test_bad_config_never_sends_request(monkeypatch, key, base, model, code):
    def forbidden(*args, **kwargs):
        raise AssertionError("bad configuration must not reach network")
    monkeypatch.setattr(httpx, "Client", forbidden)
    with pytest.raises(ExtractionError) as error:
        OpenAICompatibleExtractor(key=key, base_url=base, model=model).extract("原文")
    assert error.value.code == code


@pytest.mark.parametrize("kind,code", [("timeout", "timeout"), ("auth", "auth"), ("bad_json", "invalid_json")])
def test_generic_failures(monkeypatch, kind, code):
    original = httpx.Client
    calls = []
    def respond(request):
        calls.append(request)
        if kind == "timeout":
            raise httpx.ReadTimeout("test timeout", request=request)
        if kind == "auth":
            return httpx.Response(401)
        return httpx.Response(200, json={"choices": [{"message": {"content": "broken json"}}]})
    monkeypatch.setattr(httpx, "Client", lambda **kw: original(transport=httpx.MockTransport(respond), **kw))
    with pytest.raises(ExtractionError) as error:
        OpenAICompatibleExtractor(key="fake", base_url="https://example.com/v1", model="custom").extract("原文")
    assert error.value.code == code
    assert "MiniMax" not in str(error.value)
    assert len(calls) == (2 if kind == "bad_json" else 1)


def test_unconfigured_mock_app_and_invalid_provider(tmp_path, monkeypatch):
    with TestClient(create_app(database_url=f"sqlite:///{tmp_path / 'mock.db'}")) as api:
        assert api.get("/api/health").json()["ai_provider"] == "mock"
        assert api.get("/").status_code == 200
        assert api.get("/static/app.js").status_code == 200
    monkeypatch.setenv("AI_PROVIDER", "typo")
    with pytest.raises(ValueError, match="AI_PROVIDER"):
        create_app(database_url=f"sqlite:///{tmp_path / 'invalid.db'}")


def test_missing_real_config_preserves_record(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "openai")
    with TestClient(create_app(database_url=f"sqlite:///{tmp_path / 'real.db'}")) as api:
        quote = api.post("/api/quotes", json={"raw_text": "客户原文"}).json()
        response = api.post(f"/api/quotes/{quote['id']}/extract")
        assert response.status_code == 502
        stored = api.get(f"/api/quotes/{quote['id']}").json()
        assert stored["raw_text"] == "客户原文"
        assert stored["extraction_history"][0]["code"] == "missing_key"


@pytest.mark.parametrize("provider", ["openai", "minimax"])
def test_app_selects_real_adapter(tmp_path, monkeypatch, provider):
    monkeypatch.setenv("AI_PROVIDER", provider)
    prefix = "OPENAI" if provider == "openai" else "MINIMAX"
    monkeypatch.setenv(f"{prefix}_API_KEY", "fake-key")
    monkeypatch.setenv(f"{prefix}_BASE_URL", "https://custom.example/v1")
    monkeypatch.setenv(f"{prefix}_MODEL", "custom-model")
    app = create_app(database_url=f"sqlite:///{tmp_path / 'config.db'}")
    assert isinstance(app.state.extractor, OpenAICompatibleExtractor)
    assert app.state.extractor.model == "custom-model"
    assert app.state.extractor.base_url == "https://custom.example/v1"
