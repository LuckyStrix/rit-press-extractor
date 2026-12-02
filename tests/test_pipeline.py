"""The per-page flow when a second, optional read goes wrong."""
import pytest
from PIL import Image

from extractor import ocr, pipeline
from extractor.pages import PageSignals
from extractor.pipeline import Options, PageResult, analyze_page

from .test_units import layout_page


def test_a_list_page_is_kept_when_its_reading_as_a_release_fails(monkeypatch):
    """Box 3 folder 1 p2: the list was read, but the fallback reading crashed and lost the page."""
    def process(img, file, page, item, lang, opts, detect_list):
        if not detect_list:
            raise RuntimeError("tesseract failed: nld.traineddata")
        return PageResult(None, PageSignals(), list_lines=[])

    monkeypatch.setattr(pipeline, "_process_page", process)
    result = analyze_page(Image.new("RGB", (10, 10)), "scan.pdf", 2)
    assert result.list_lines == [] and result.as_release is None
    assert "nld.traineddata" in result.trace


@pytest.mark.parametrize("script, guess", [(None, "nl"), ("Greek", None)])
def test_a_language_tesseract_has_no_data_for_is_read_as_english_and_flagged(monkeypatch, script, guess):
    """A page of surnames looks Dutch; a default Tesseract install has only English."""
    asked = []

    def lines(img, lang, **kw):
        asked.append(lang)
        return layout_page([(100, 100, "November 2, 1970"), (100, 300, "Miss Susan Wolf of Rydal joined the staff")])

    monkeypatch.setattr(ocr, "installed_languages", lambda: frozenset({"eng", "osd"}))
    monkeypatch.setattr(ocr, "tesseract_osd", lambda img: (0, script))
    monkeypatch.setattr(ocr, "tesseract_lines", lines)
    monkeypatch.setattr(pipeline, "detect_language", lambda text: (guess, 3.0))
    result = pipeline._process_page(Image.new("RGB", (2550, 3300), "white"), "a.pdf", 1,
                                    opts=Options(engines=("tesseract",), layout="rules", reread="off"))
    assert set(asked) == {"eng"} and result.row.language == "en"
    assert "read as English" in result.row.review_reasons and result.row.needs_review == "YES"
