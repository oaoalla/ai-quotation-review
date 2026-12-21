from decimal import Decimal

from fastapi.testclient import TestClient

import json
import sqlite3

import httpx

from app.extractor import ExtractionError, MiniMaxExtractor, MockExtractor
from app.main import create_app
from app.review import review
from app.schemas import QuoteData, QuoteItem


SAMPLE = """客户：示例客户甲
产品：展示架
规格：900mm × 600mm
材质：铝合金
数量：20套
单价：380元/套
客户填写总金额：7600元
交货要求：两周内交付
备注：黑色喷涂"""


def client(tmp_path, extractor=None):
    app = create_app(database_url=f"sqlite:///{(tmp_path / 'test.db').as_posix()}", extractor=extractor or MockExtractor())
    return TestClient(app)


def create_and_extract(api, text=SAMPLE):
    quote = api.post("/api/quotes", json={"raw_text": text}).json()
    return api.post(f"/api/quotes/{quote['id']}/extract").json()


def test_full_review_and_persistence(tmp_path):
    api = client(tmp_path)
    quote = create_and_extract(api)
    result = quote["review_result"]
    assert result["calculated_total"] == "7600.00"
    assert result["difference"] == "0.00"
    assert result["anomalies"] == []
    assert quote["ai_result"]["items"][0]["quantity"] == "20"
    assert quote["ai_result"]["items"][0]["evidence"]["quantity"] == "数量：20套"
    assert quote["raw_text"] == SAMPLE
    assert quote["extraction_history"][0]["result"] == quote["ai_result"]
    assert quote["review_result"]["warnings"] == []
    response = api.post(f"/api/quotes/{quote['id']}/confirm", json={"acknowledge_warnings": True})
    assert response.status_code == 200
    assert response.json()["status"] == "已确认"
    assert api.put(f"/api/quotes/{quote['id']}/draft", json=quote["draft_result"]).status_code == 409

    reopened = client(tmp_path)
    stored = reopened.get(f"/api/quotes/{quote['id']}").json()
    assert stored["final_result"] == quote["draft_result"]
    assert stored["ai_result"] == quote["ai_result"]
    assert stored["review_result"]["calculated_total"] == "7600.00"
    clone = reopened.post(f"/api/quotes/{quote['id']}/clone").json()
    assert clone["source_quote_id"] == quote["id"]
    assert clone["status"] == "待复核"


def test_amount_mismatch_and_recalculation(tmp_path):
    api = client(tmp_path)
    quote = create_and_extract(api, SAMPLE.replace("7600元", "6800元"))
    quote_id = quote["id"]
    assert quote["review_result"]["difference"] == "-800.00"
    assert quote["review_result"]["anomalies"]
    assert quote["review_result"]["anomalies"][0].startswith("整单金额不一致：客户填写¥6800.00，程序计算¥7600.00，差额-¥800.00")
    assert quote["review_result"]["anomalies"][0].endswith("。金额校验异常。")
    assert api.post(f"/api/quotes/{quote_id}/confirm", json={"acknowledge_warnings": True}).status_code == 409
    draft = quote["draft_result"]
    draft["customer_total_price"] = "7600"
    draft["items"][0]["quantity"] = "10"
    updated = api.put(f"/api/quotes/{quote_id}/draft", json=draft).json()
    assert updated["review_result"]["calculated_total"] == "3800.00"
    assert updated["review_result"]["difference"] == "3800.00"
    draft["items"][0]["quantity"] = "20"
    updated = api.put(f"/api/quotes/{quote_id}/draft", json=draft).json()
    assert updated["review_result"]["difference"] == "0.00"
    assert updated["ai_result"]["customer_total_price"] == "6800"


def test_missing_values_and_no_dimension_guess(tmp_path):
    text = """客户：示例客户乙
产品：陈列架
规格：1500mm
材质：铝合金
数量：30套
交货要求：尽快交货"""
    api = client(tmp_path)
    quote = create_and_extract(api, text)
    item = quote["ai_result"]["items"][0]
    assert item["specification"] == "1500mm"
    assert item["unit_price"] is None
    assert quote["review_result"]["calculated_total"] is None
    assert "第1项单价" in quote["review_result"]["missing_fields"]
    assert "第1项单价缺失，需要人工确认" in quote["review_result"]["blockers"]
    assert api.post(f"/api/quotes/{quote['id']}/confirm", json={"acknowledge_warnings": True}).status_code == 409
    stale_review = quote["review_result"]
    stale_review["blockers"] = [x.replace("，需要人工确认", "") for x in stale_review["blockers"]]
    with sqlite3.connect(tmp_path / "test.db") as db:
        db.execute("UPDATE quotes SET review_result = ? WHERE id = ?", (json.dumps(stale_review), quote["id"]))
    assert "第1项单价缺失，需要人工确认" in api.get(f"/api/quotes/{quote['id']}").json()["review_result"]["blockers"]
    draft = quote["draft_result"]
    draft["items"][0]["unit_price"] = "380"
    updated = api.put(f"/api/quotes/{quote['id']}/draft", json=draft).json()
    assert "第1项单价缺失，需要人工确认" not in updated["review_result"]["blockers"]
    assert updated["review_result"]["calculated_total"] == "11400.00"


def test_multi_item_decimal_and_partial_total():
    data = QuoteData(
        customer_name="A公司", customer_total_price=Decimal("5.01"),
        items=[
            QuoteItem(product_name="甲", quantity=Decimal("2.005"), unit="套", unit_price=Decimal("1.00")),
            QuoteItem(product_name="乙", quantity=Decimal("3"), unit="套", unit_price=Decimal("1.00")),
        ],
    )
    checked = review(data)
    assert checked["item_amounts"] == ["2.01", "3.00"]
    assert checked["calculated_total"] == "5.01"
    data.items[1].unit_price = None
    checked = review(data)
    assert checked["item_amounts"] == ["2.01", None]
    assert checked["calculated_total"] is None
    assert "第2项单价缺失，需要人工确认" in checked["blockers"]


def test_evidence_discard_and_model_error_keeps_raw(tmp_path):
    class Unsupported:
        def extract(self, raw_text):
            return QuoteData(customer_name="虚构客户", evidence={"customer_name":"虚构客户"}, items=[QuoteItem(product_name="虚构产品", evidence={"product_name":"虚构产品"})])

    api = client(tmp_path, Unsupported())
    created = api.post("/api/quotes", json={"raw_text":"客户：真实公司\n产品：真实产品"}).json()
    assert api.post(f"/api/quotes/{created['id']}/extract").status_code == 502
    quote = api.get(f"/api/quotes/{created['id']}").json()
    assert quote["ai_result"] is None
    assert quote["extraction_status"] == "failed"
    assert quote["extraction_history"][0]["code"] == "no_supported_fields"

    class Broken:
        def extract(self, raw_text):
            raise ExtractionError("测试模型超时")

    api = client(tmp_path, Broken())
    created = api.post("/api/quotes", json={"raw_text":"原始内容"}).json()
    response = api.post(f"/api/quotes/{created['id']}/extract")
    assert response.status_code == 502
    stored = api.get(f"/api/quotes/{created['id']}").json()
    assert stored["raw_text"] == "原始内容"
    assert stored["extraction_error"] == "测试模型超时"
    assert stored["status"] == "待复核"


def test_warning_needs_acknowledgment(tmp_path):
    api = client(tmp_path)
    created = api.post("/api/quotes", json={"raw_text":"人工录入"}).json()
    draft = created["draft_result"]
    draft["customer_name"] = "甲公司"
    draft["items"] = [{"product_name":"展示架", "quantity":"2", "unit":"套", "unit_price":"10"}]
    quote = api.put(f"/api/quotes/{created['id']}/draft", json=draft).json()
    assert quote["review_result"]["blockers"] == []
    assert quote["review_result"]["warnings"]
    assert api.post(f"/api/quotes/{created['id']}/confirm", json={}).status_code == 409
    assert api.post(f"/api/quotes/{created['id']}/confirm", json={"acknowledge_warnings": True}).status_code == 200


def test_minimax_tool_response_and_auth_error(monkeypatch):
    original_client = httpx.Client
    seen = []

    def responder(request):
        seen.append(request)
        payload = json.loads(request.content)
        assert payload["model"] == "MiniMax-M3.1-Flash"
        assert payload["tool_choice"]["function"]["name"] == "extract_quote"
        assert request.headers["Authorization"] == "Bearer test-key"
        return httpx.Response(200, json={"choices":[{"finish_reason":"tool_calls", "message":{"tool_calls":[{"function":{"name":"extract_quote", "arguments":json.dumps({"customer_name":"甲公司", "items":[]}, ensure_ascii=False)}}]}}]})

    monkeypatch.setattr(httpx, "Client", lambda **kwargs: original_client(transport=httpx.MockTransport(responder), **kwargs))
    extractor = MiniMaxExtractor(key="test-key", model="MiniMax-M3.1-Flash")
    assert extractor.extract("客户：甲公司").customer_name == "甲公司"
    assert len(seen) == 1

    monkeypatch.setattr(httpx, "Client", lambda **kwargs: original_client(transport=httpx.MockTransport(lambda request: httpx.Response(401)), **kwargs))
    try:
        extractor.extract("客户：甲公司")
    except ExtractionError as error:
        assert "鉴权失败" in str(error)
    else:
        raise AssertionError("401 must fail clearly")


def test_home_and_health(tmp_path):
    api = client(tmp_path)
    assert api.get("/").status_code == 200
    assert "报价审核台" in api.get("/").text
    assert api.get("/api/health").json()["status"] == "ok"
    assert 'id="extractionPanel"' in api.get("/").text
    assert 'id="reviewWorkspace" hidden' in api.get("/").text


def test_delete_pending_and_confirmed_quotes(tmp_path):
    api = client(tmp_path)
    pending = api.post("/api/quotes", json={"raw_text":"待复核的报价"}).json()
    confirmed = create_and_extract(api)
    confirmed_id = confirmed["id"]
    assert api.post(f"/api/quotes/{confirmed_id}/confirm", json={"acknowledge_warnings":True}).status_code == 200
    clone = api.post(f"/api/quotes/{confirmed_id}/clone").json()

    assert api.delete(f"/api/quotes/{pending['id']}").status_code == 204
    assert api.get(f"/api/quotes/{pending['id']}").status_code == 404
    assert api.delete(f"/api/quotes/{pending['id']}").status_code == 404
    assert api.delete(f"/api/quotes/{confirmed_id}").status_code == 204
    assert api.get(f"/api/quotes/{confirmed_id}").status_code == 404

    reopened = client(tmp_path)
    assert [quote["id"] for quote in reopened.get("/api/quotes").json()] == [clone["id"]]
    assert reopened.get(f"/api/quotes/{clone['id']}").json()["source_quote_id"] == confirmed_id


def test_minimax_content_fallback_and_repair(monkeypatch):
    original_client = httpx.Client
    seen = []

    def responder(request):
        body = json.loads(request.content)
        seen.append(body)
        if len(seen) == 1:
            return httpx.Response(200, json={"choices":[{"finish_reason":"stop", "message":{"content":"无法确定"}}]})
        assert "tools" not in body
        return httpx.Response(200, json={"choices":[{"finish_reason":"stop", "message":{
            "reasoning_content":"仅供模型内部使用", "content":"```json\n{\"customer_name\":\"甲公司\",\"items\":[]}\n```"
        }}]})

    monkeypatch.setattr(httpx, "Client", lambda **kwargs: original_client(transport=httpx.MockTransport(responder), **kwargs))
    data = MiniMaxExtractor(key="test-key", model="MiniMax-M3").extract("客户：甲公司")
    assert data.customer_name == "甲公司"
    assert len(seen) == 2


def test_minimax_provider_error_is_typed(monkeypatch):
    original_client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: original_client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"base_resp":{"status_code":1004}})), **kwargs))
    try:
        MiniMaxExtractor(key="test-key", model="MiniMax-M3").extract("客户：甲公司")
    except ExtractionError as error:
        assert error.code == "api_error"
        assert error.details["provider_code"] == "1004"
    else:
        raise AssertionError("provider error must fail")


def test_retry_preserves_manual_draft_until_explicit_overwrite(tmp_path):
    class Flaky:
        calls = 0

        def extract(self, raw_text):
            self.calls += 1
            if self.calls == 1:
                raise ExtractionError("测试识别失败", "invalid_json", {"finish_reason":"stop"})
            return MockExtractor().extract(raw_text)

    flaky = Flaky()
    api = client(tmp_path, flaky)
    created = api.post("/api/quotes", json={"raw_text":SAMPLE}).json()
    quote_id = created["id"]
    assert api.post(f"/api/quotes/{quote_id}/extract").status_code == 502
    failed = api.get(f"/api/quotes/{quote_id}").json()
    assert failed["extraction_status"] == "failed"
    assert failed["extraction_history"][0]["code"] == "invalid_json"

    draft = failed["draft_result"]
    draft["customer_name"] = "人工填写公司"
    api.put(f"/api/quotes/{quote_id}/draft", json=draft)
    assert api.post(f"/api/quotes/{quote_id}/extract").status_code == 409
    assert flaky.calls == 1
    assert api.get(f"/api/quotes/{quote_id}").json()["draft_result"]["customer_name"] == "人工填写公司"

    succeeded = api.post(f"/api/quotes/{quote_id}/extract", json={"replace_draft":True}).json()
    assert succeeded["extraction_status"] == "succeeded"
    assert succeeded["draft_result"]["customer_name"] == "示例客户甲"
    assert succeeded["extraction_error"] is None
    assert len(succeeded["extraction_history"]) == 2
