from io import BytesIO

from fastapi.testclient import TestClient
from openpyxl import Workbook
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.extractor import MockExtractor
from app.main import create_app


SAMPLE = """客户：示例客户甲
产品：展示架
规格：900mm × 600mm
材质：铝合金
数量：20套
单价：380元/套
客户填写总金额：7600元"""


def client(tmp_path):
    app = create_app(database_url=f"sqlite:///{(tmp_path / 'uploads.db').as_posix()}", extractor=MockExtractor())
    return TestClient(app)


def upload(api, name: str, content: bytes):
    return api.post("/api/files/extract", files={"file": (name, content)})


def make_pdf(text: str | None = None, blank_second_page: bool = False) -> bytes:
    writer = PdfWriter()
    page = writer.add_blank_page(width=300, height=300)
    if text:
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        font_ref = writer._add_object(font)
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref}),
        })
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 20 250 Td ({text}) Tj ET".encode("ascii"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    if blank_second_page:
        writer.add_blank_page(width=300, height=300)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def make_xlsx() -> bytes:
    book = Workbook()
    first = book.active
    first.title = "展示架清单"
    first.append(["客户", "测试公司"])
    second = book.create_sheet("明细")
    second.append(["产品", "数量", "单价", "金额"])
    second.append(["展示架", 20, 380, "=B2*C2"])
    output = BytesIO()
    book.save(output)
    return output.getvalue()


def test_text_upload_preview_then_create_and_extract(tmp_path):
    api = client(tmp_path)
    response = upload(api, "quote.txt", SAMPLE.encode("utf-8"))
    assert response.status_code == 200
    assert response.json() == {"filename": "quote.txt", "text": SAMPLE, "warnings": []}
    assert api.get("/api/quotes").json() == []

    created = api.post("/api/quotes", json={"raw_text": response.json()["text"]}).json()
    quote = api.post(f"/api/quotes/{created['id']}/extract").json()
    assert quote["raw_text"] == SAMPLE
    assert quote["draft_result"]["customer_name"] == "示例客户甲"
    assert quote["ai_result"] == quote["draft_result"]


def test_markdown_bom_and_gb18030_text(tmp_path):
    api = client(tmp_path)
    assert upload(api, "需求.md", "# 报价\n客户：甲公司".encode("utf-8-sig")).json()["text"] == "# 报价\n客户：甲公司"
    assert upload(api, "需求.txt", "客户：乙公司".encode("gb18030")).json()["text"] == "客户：乙公司"


def test_pdf_text_blank_page_and_scanned_pdf(tmp_path):
    api = client(tmp_path)
    result = upload(api, "quote.pdf", make_pdf("Customer: ABC", blank_second_page=True))
    assert result.status_code == 200
    assert result.json()["text"] == "Customer: ABC"
    assert "第2页没有可提取文字" in result.json()["warnings"][0]

    scanned = upload(api, "scan.pdf", make_pdf())
    assert scanned.status_code == 422
    assert "扫描版 PDF 暂不支持" in scanned.json()["detail"]
    assert api.get("/api/quotes").json() == []


def test_xlsx_multiple_sheets_and_missing_formula_cache(tmp_path):
    api = client(tmp_path)
    result = upload(api, "quote.xlsx", make_xlsx())
    assert result.status_code == 200
    text = result.json()["text"]
    assert text == "客户\t测试公司\n\n产品\t数量\t单价\t金额\n展示架\t20\t380"
    assert "展示架清单" not in text
    assert "明细" not in text
    assert "=B2*C2" not in text
    assert any("公式未保存计算结果" in warning for warning in result.json()["warnings"])


def test_generated_previews_have_no_import_markers(tmp_path):
    api = client(tmp_path)
    book = Workbook()
    book.active.append(["产品", "数量", "单价"])
    book.active.append(["样品展台", 4, 120])
    buffer = BytesIO()
    book.save(buffer)
    xlsx = upload(api, "demo.xlsx", buffer.getvalue())
    assert xlsx.status_code == 200
    assert "样品展台" in xlsx.json()["text"]
    assert "【工作表：" not in xlsx.json()["text"]
    assert "Sheet" not in xlsx.json()["text"]

    pdf = upload(api, "demo.pdf", make_pdf("Sample display stand"))
    assert pdf.status_code == 200
    assert "Sample display stand" in pdf.json()["text"]
    assert "【第1页】" not in pdf.json()["text"]
    assert api.get("/api/quotes").json() == []


def test_bad_file_limits_and_no_quote_created(tmp_path):
    api = client(tmp_path)
    assert upload(api, "quote.xls", b"old excel").status_code == 415
    assert upload(api, "quote.txt", b" ").status_code == 422
    assert upload(api, "quote.txt", b"a" * 30_001).status_code == 413
    assert upload(api, "quote.txt", b"a" * (5 * 1024 * 1024 + 1)).status_code == 413
    assert upload(api, "quote.pdf", b"%PDF-1.4\ninvalid").status_code == 422
    assert upload(api, "quote.xlsx", b"not an xlsx").status_code == 422
    assert api.get("/api/quotes").json() == []


def test_home_has_file_upload_controls(tmp_path):
    html = client(tmp_path).get("/").text
    assert 'id="uploadFile"' in html
    assert 'id="uploadBtn"' in html
    assert 'accept=".txt,.md,.pdf,.xlsx"' in html
