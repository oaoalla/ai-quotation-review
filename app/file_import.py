from __future__ import annotations

from io import BytesIO
from pathlib import PurePosixPath
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from pypdf import PdfReader
from pypdf.errors import PdfReadError


MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_TEXT_CHARS = 30_000
MAX_PDF_PAGES = 30
MAX_XLSX_UNCOMPRESSED_BYTES = 30 * 1024 * 1024
MAX_XLSX_SHEETS = 20
MAX_XLSX_ROWS = 1_000
MAX_XLSX_COLUMNS = 100
MAX_XLSX_CELLS = 20_000
SUPPORTED_EXTENSIONS = {".txt", ".md", ".pdf", ".xlsx"}


class FileImportError(Exception):
    def __init__(self, message: str, status_code: int = 422):
        super().__init__(message)
        self.status_code = status_code


def extract_file(filename: str | None, content: bytes) -> dict:
    name = PurePosixPath((filename or "").replace("\\", "/")).name
    if not name or len(name) > 255:
        raise FileImportError("文件名无效")
    extension = PurePosixPath(name).suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise FileImportError("只支持 .txt、.md、.pdf 和 .xlsx 文件", 415)
    if len(content) > MAX_FILE_BYTES:
        raise FileImportError("文件不能超过 5 MB", 413)
    if not content:
        raise FileImportError("文件为空，请选择包含报价内容的文件")

    warnings: list[str] = []
    if extension in {".txt", ".md"}:
        text = _extract_plain_text(content)
    elif extension == ".pdf":
        text = _extract_pdf(content, warnings)
    else:
        text = _extract_xlsx(content, warnings)

    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise FileImportError("文件中没有可提取的文字，请粘贴客户需求后重试")
    if len(text) > MAX_TEXT_CHARS:
        raise FileImportError("提取内容超过 30000 字，请缩短文件内容后重试", 413)
    return {"filename": name, "text": text, "warnings": warnings}


def _extract_plain_text(content: bytes) -> str:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = content.decode("gb18030")
        except UnicodeDecodeError as exc:
            raise FileImportError("文本编码无法识别，请使用 UTF-8 或 GB18030") from exc
    if any(ord(char) < 32 and char not in "\t\r\n" for char in text):
        raise FileImportError("文本包含二进制内容，无法作为客户需求读取")
    return text


def _extract_pdf(content: bytes, warnings: list[str]) -> str:
    try:
        reader = PdfReader(BytesIO(content), strict=False)
        if reader.is_encrypted:
            raise FileImportError("加密 PDF 暂不支持，请先解除密码保护")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise FileImportError(f"PDF 不能超过 {MAX_PDF_PAGES} 页", 413)
        sections = []
        for index, page in enumerate(reader.pages, start=1):
            page_text = (page.extract_text() or "").strip()
            if page_text:
                sections.append(page_text)
            else:
                warnings.append(f"第{index}页没有可提取文字，请检查是否为扫描页")
        if not sections:
            raise FileImportError("此 PDF 没有可提取文字；扫描版 PDF 暂不支持，请粘贴文字或上传可复制文字的 PDF")
        return "\n\n".join(sections)
    except FileImportError:
        raise
    except (PdfReadError, OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        raise FileImportError("PDF 无法解析，请确认文件未损坏") from exc


def _extract_xlsx(content: bytes, warnings: list[str]) -> str:
    try:
        with ZipFile(BytesIO(content)) as archive:
            if sum(info.file_size for info in archive.infolist()) > MAX_XLSX_UNCOMPRESSED_BYTES:
                raise FileImportError("Excel 解压后的内容过大，请缩小文件后重试", 413)
        values_book = load_workbook(BytesIO(content), read_only=True, data_only=True, keep_links=False)
        formulas_book = load_workbook(BytesIO(content), read_only=True, data_only=False, keep_links=False)
        try:
            if len(values_book.worksheets) > MAX_XLSX_SHEETS:
                raise FileImportError(f"Excel 不能超过 {MAX_XLSX_SHEETS} 个工作表", 413)
            sections = []
            inspected_cells = 0
            for sheet in values_book.worksheets:
                if sheet.sheet_state != "visible":
                    warnings.append(f"隐藏工作表“{sheet.title}”未导入")
                    continue
                if (sheet.max_row or 0) > MAX_XLSX_ROWS or (sheet.max_column or 0) > MAX_XLSX_COLUMNS:
                    raise FileImportError("Excel 行数或列数过多，请缩小文件后重试", 413)
                formula_sheet = formulas_book[sheet.title]
                lines = []
                missing_formula_value = False
                for value_row, formula_row in zip(sheet.iter_rows(values_only=True), formula_sheet.iter_rows(values_only=True)):
                    inspected_cells += len(value_row)
                    if inspected_cells > MAX_XLSX_CELLS:
                        raise FileImportError("Excel 单元格过多，请缩小文件后重试", 413)
                    cells = []
                    for value, formula in zip(value_row, formula_row):
                        if value is None and isinstance(formula, str) and formula.startswith("="):
                            missing_formula_value = True
                        cells.append("" if value is None else str(value).replace("\t", " ").replace("\r", " ").replace("\n", " "))
                    if any(cells):
                        lines.append("\t".join(cells).rstrip("\t"))
                if lines:
                    sections.append("\n".join(lines))
                if missing_formula_value:
                    warnings.append(f"工作表“{sheet.title}”有公式未保存计算结果，相关单元格已留空，请人工核对")
            return "\n\n".join(sections)
        finally:
            values_book.close()
            formulas_book.close()
    except FileImportError:
        raise
    except (BadZipFile, InvalidFileException, OSError, ValueError, TypeError, KeyError) as exc:
        raise FileImportError("Excel 无法解析，请确认文件为未损坏的 .xlsx") from exc
