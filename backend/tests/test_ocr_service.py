import sys
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import fitz
import pytest
from PIL import Image

from app.services.ocr_service import TesseractOCREngine, ocr_engine
from app.services.pdf_processor import _safe_ocr_dpi, pdf_processor


def test_process_pixmap_uses_pil_image_module(monkeypatch):
    image = object()
    image_module = SimpleNamespace(open=Mock(return_value=image))
    monkeypatch.setitem(sys.modules, "PIL.Image", image_module)
    engine = TesseractOCREngine()
    process_image = Mock(
        return_value={"text": "recognized text", "confidence": 91.0, "word_count": 2, "error": None}
    )
    monkeypatch.setattr(engine, "process_image", process_image)
    pixmap = SimpleNamespace(width=10, height=20, tobytes=Mock(return_value=b"png-bytes"))

    result = engine.process_pixmap(pixmap)

    image_module.open.assert_called_once()
    process_image.assert_called_once_with(image, lang=None)
    assert result["text"] == "recognized text"


def test_process_pixmap_rejects_oversized_raster_before_serialization():
    pixmap = SimpleNamespace(width=4_001, height=4_001, tobytes=Mock())

    result = TesseractOCREngine().process_pixmap(pixmap)

    assert result["text"] == ""
    assert "pixel safety limit" in result["error"]
    pixmap.tobytes.assert_not_called()


def test_pdf_ocr_dpi_is_bounded_for_large_page_dimensions():
    assert _safe_ocr_dpi(fitz.Rect(0, 0, 612, 792)) == 200

    dpi = _safe_ocr_dpi(SimpleNamespace(width=2_000, height=2_000))
    assert dpi is not None and 72 <= dpi < 200
    estimated_pixels = 2_000 * 2_000 * (dpi / 72) ** 2
    assert estimated_pixels <= 16_000_000

    assert _safe_ocr_dpi(SimpleNamespace(width=6_000, height=6_000)) is None


def test_unavailable_ocr_returns_no_extracted_text(monkeypatch):
    engine = TesseractOCREngine()
    monkeypatch.setattr(engine, "_tesseract_available", False)

    result = engine.process_image(object())

    assert result["text"] == ""
    assert result["word_count"] == 0
    assert result["error"] == "Tesseract OCR executable not found on host system."


def test_tesseract_calls_are_bounded_by_timeout(monkeypatch):
    import app.services.ocr_service as ocr_module

    image_to_string = Mock(return_value="recognized text")
    image_to_data = Mock(return_value={"conf": [90]})
    pytesseract = SimpleNamespace(
        image_to_string=image_to_string,
        image_to_data=image_to_data,
        Output=SimpleNamespace(DICT="dict"),
    )
    monkeypatch.setitem(sys.modules, "pytesseract", pytesseract)
    engine = TesseractOCREngine()
    monkeypatch.setattr(engine, "_tesseract_available", True)

    result = engine.process_image(object())

    assert result["error"] is None
    assert image_to_string.call_args.kwargs["timeout"] == ocr_module.OCR_CALL_TIMEOUT_SECONDS
    assert image_to_data.call_args.kwargs["timeout"] == ocr_module.OCR_CALL_TIMEOUT_SECONDS


def test_tesseract_can_use_explicit_local_executable(monkeypatch, tmp_path):
    executable = tmp_path / "tesseract.exe"
    executable.write_bytes(b"test-only executable placeholder")
    module = SimpleNamespace(pytesseract=SimpleNamespace(tesseract_cmd=""))
    monkeypatch.setitem(sys.modules, "pytesseract", module)
    monkeypatch.setattr("app.services.ocr_service.settings.TESSERACT_CMD", str(executable))

    engine = TesseractOCREngine()
    assert engine.is_available is True
    assert module.pytesseract.tesseract_cmd == str(executable)


def test_pdf_processor_does_not_accept_ocr_text_with_error(monkeypatch):
    document = fitz.open()
    document.new_page()
    pdf_bytes = document.tobytes()
    document.close()
    monkeypatch.setattr(
        ocr_engine,
        "process_pixmap",
        lambda pixmap: {
            "text": "placeholder text must not be indexed",
            "confidence": 0.0,
            "word_count": 0,
            "error": "Tesseract OCR executable not found on host system.",
        },
    )

    result = pdf_processor.process_pdf(pdf_bytes, "scanned.pdf")

    assert result["pages"][0].extracted_text == ""
    assert result["pages"][0].ocr_applied is False
    assert result["ocr_applied"] is False


def test_pdf_ocr_rasterizes_embedded_int32_tiff_before_pillow(monkeypatch):
    tiff_image = Image.new("I", (16, 16), -(2**31))
    tiff_stream = BytesIO()
    tiff_image.save(tiff_stream, format="TIFF")
    tiff_image.close()

    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_image(page.rect, stream=tiff_stream.getvalue())
    pdf_bytes = pdf.tobytes()
    pdf.close()

    observed_modes = []
    engine = TesseractOCREngine()

    def inspect_raster(pil_image, lang=None):
        observed_modes.append(pil_image.mode)
        return {"text": "OCR processed the rasterized PDF page.", "confidence": 90.0, "word_count": 6, "error": None}

    monkeypatch.setattr(engine, "process_image", inspect_raster)
    result = engine.process_pixmap(fitz.open(stream=pdf_bytes, filetype="pdf")[0].get_pixmap())

    assert result["error"] is None
    assert observed_modes and all(mode != "I" for mode in observed_modes)
