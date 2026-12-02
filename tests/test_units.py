import socket

import pytest

from extractor import netguard
from extractor.dates import parse_dates_in_line, pick_release_date
from extractor.extract import EngineReading, reconcile_words
from extractor.layout import BodyWord, body_words, find_body_start
from extractor.models import Line, Word, split_dashes
from extractor.words import clean_word, detect_language, strip_leading_articles


def mkline(text: str, y: int = 0, conf: float = 99.0) -> Line:
    words, x = [], 0
    for tok in text.split():
        words.append(Word(tok, conf, (x, y, x + 10 * len(tok), y + 30)))
        x += 10 * len(tok) + 10
    return Line(split_dashes(words))


def mkpage(*texts: str) -> list[Line]:
    return [mkline(t, i * 50) for i, t in enumerate(texts)]


def mkline_at(text: str, x: int, y: int) -> Line:
    """A typed line at a given position (12px per character, 30px tall)."""
    words, cx = [], x
    for tok in text.split():
        words.append(Word(tok, 95.0, (cx, y, cx + 12 * len(tok), y + 30)))
        cx += 12 * (len(tok) + 1)
    return Line(split_dashes(words))


def layout_page(rows: list[tuple[int, int, str]]) -> list[Line]:
    from extractor.models import merge_rows

    return merge_rows([mkline_at(t, x, y) for x, y, t in rows])


# --- dates -----------------------------------------------------------------

@pytest.mark.parametrize("text,iso", [
    ("May 3, 1987", "1987-05-03"),
    ("May 3 , 1987", "1987-05-03"),
    ("Sept. 30, 1975", "1975-09-30"),
    ("For release: Oct. 12, 1979", "1979-10-12"),
    ("3 May 1987", "1987-05-03"),
    ("le 14 mars 1992", "1992-03-14"),
    ("14 de marzo de 1992", "1992-03-14"),
    ("3. Mai 1987", "1987-05-03"),
    ("December 1st, 1969", "1969-12-01"),
    ("1987-05-03", "1987-05-03"),
])
def test_parse_dates(text, iso):
    found = parse_dates_in_line(mkline(text), 0)
    assert [d.iso for d in found] == [iso]
    assert found[0].flags == []


@pytest.mark.parametrize("text,iso,flag", [
    ("5/3/87", "1987-05-03", "US month/day"),
    ("25/3/1987", "1987-03-25", "day/month"),
    ("May 3, '87", "1987-05-03", "two-digit year"),
    ("May 1987", "1987-05", "no day"),
])
def test_ambiguous_dates_are_flagged(text, iso, flag):
    (d,) = parse_dates_in_line(mkline(text), 0)
    assert d.iso == iso and any(flag in f for f in d.flags)


def test_invalid_calendar_date_ignored():
    assert parse_dates_in_line(mkline("February 30, 1987"), 0) == []


def test_release_cue_wins_over_other_header_dates():
    lines = mkpage("Revised June 1, 1988", "FOR RELEASE", "May 3, 1987", "ROCHESTER, N.Y. -- The body")
    d, flags = pick_release_date(lines, 3, lines[3])
    assert d.iso == "1987-05-03"
    assert any("other dates" in f for f in flags)


def test_body_dates_are_ignored():
    lines = mkpage("May 3, 1987", "ROCHESTER -- It began on June 1, 1984 at the old campus downtown.")
    d, flags = pick_release_date(lines, 1, Line(lines[1].words[:2]))
    assert d.iso == "1987-05-03"


# --- words -----------------------------------------------------------------

@pytest.mark.parametrize("words,lang,expected", [
    (["The", "college", "announced"], "en", ["college", "announced"]),
    (["A", "team", "of"], "en", ["team", "of"]),
    (["L'université", "a", "annoncé"], "fr", ["université", "a", "annoncé"]),
    (["Los", "estudiantes"], "es", ["estudiantes"]),
    (["Die", "Hochschule"], "de", ["Hochschule"]),
    (["'t", "Huis"], "nl", ["Huis"]),
    (["Rochester", "Institute"], "en", ["Rochester", "Institute"]),
    (["I", "am", "pleased"], "en", ["I", "am", "pleased"]),  # English "I" is not an article
])
def test_strip_leading_articles(words, lang, expected):
    assert strip_leading_articles(words, lang)[0] == expected


@pytest.mark.parametrize("raw,clean", [
    ('"The', "The"), ("Friday,", "Friday"), ("today.", "today"), ("Dr.", "Dr."),
    ("U.S.", "U.S."), ("(RIT)", "RIT"), ("aujourd'hui", "aujourd'hui"), ("“Hello”", "Hello"),
])
def test_clean_word(raw, clean):
    assert clean_word(raw) == clean


def test_detect_language():
    en = "The college will open the new building for students and faculty on Friday, and the public is invited to the event that was planned by the staff."
    fr = "La délégation de professeurs se rendra à Montréal pour une conférence sur la technologie et les arts dans le cadre du programme qui est pour les étudiants avec des collègues."
    assert detect_language(en)[0] == "en"
    assert detect_language(fr)[0] == "fr"


# --- layout ----------------------------------------------------------------

def test_dateline_with_glued_dash():
    lines = mkpage("FOR IMMEDIATE RELEASE", "RIT OPENS NEW LAB",
                   "ROCHESTER, N.Y.—The college opened a new lab on the", "east side of campus today.")
    start = find_body_start(lines)
    assert (start.line, lines[start.line].words[start.word].text) == (2, "The")
    assert start.flags == []


def test_caps_headline_with_dash_is_not_a_dateline():
    lines = mkpage("RIT WINS GRANT -- FUNDS NEW CENTER", "ROCHESTER, N.Y. -- The college won a large grant from the state.")
    start = find_body_start(lines)
    assert start.line == 1


def test_missing_dash_is_flagged():
    lines = mkpage("ROCHESTER, N.Y. The college opened a new lab on the east side.")
    start = find_body_start(lines)
    assert lines[0].words[start.word].text == "The" and start.flags


def test_no_dateline_inferred_and_flagged():
    lines = mkpage("NEWS RELEASE", "The college opened a new lab on the east side of campus today.")
    start = find_body_start(lines)
    assert start.line == 1 and start.flags


def test_hyphenated_word_joined_and_noted():
    lines = mkpage("ROCHESTER, N.Y. -- The new uni-", "versity building opened.")
    words = body_words(lines, find_body_start(lines))
    assert [w.text for w in words][:3] == ["The", "new", "university"]
    assert words[2].note


# Layouts copied from real 1969 releases (geometry only; the words are invented).
BODY = [
    (100, 700, "the old house on the hill was sold at auction last week for a modest"),
    (100, 750, "sum, and the new owners say they plan to restore it within the next"),
    (100, 800, "two years with help from local craftsmen and volunteers."),
]


def test_indented_first_line_split_into_two_pieces():
    # 0006: Tesseract split the indented first line into two blocks on the same row.
    lines = layout_page([
        (100, 80, "XYZ COMMUNICATIONS SERVICE Contact: Jane Doe"),
        (90, 120, "January 9, 1969 555-1234"),
        (170, 650, "The annual winter"),
        (490, 650, "carnival will move to the suburbs, the new"),
        *BODY,
    ])
    start = find_body_start(lines)
    assert lines[start.line].words[start.word].text == "The" and start.flags == []


def test_indented_first_line_full_of_names():
    # 0009/0010: indented first line is all capitalised names and addresses.
    lines = layout_page([
        (300, 80, "A NEWS RELEASE FROM ACME INSTITUTE OF TECHNOLOGY"),
        (500, 140, "One Main Street, Anytown, New York 12345 (555) 555-1234"),
        (100, 270, "January 14, 1969"),
        (160, 650, "John Q. Public, 1234 Main St., Springfield, Ohio, and his wife,"),
        *BODY,
    ])
    start = find_body_start(lines)
    assert lines[start.line].words[start.word].text == "John" and start.flags == []
    words = body_words(lines, start)
    assert [w.text for w in words][:3] == ["John", "Q.", "Public,"]  # punctuation kept as printed


def test_caps_run_in_headline_is_part_of_the_text():
    # A run-in caps headline ("ACME GIVES COLLEGE GRANT---J. R. Smith, ...") counts as text.
    lines = layout_page([
        (100, 240, "THE NEWS SERVICE January 10, 1969 Contact: Jane Doe"),
        (100, 650, "ACME GIVES COLLEGE GRANT---J. R. Smith, (title), regional manager"),
        *BODY,
    ])
    start = find_body_start(lines)
    assert lines[start.line].words[start.word].text == "ACME"
    words = [w.text for w in body_words(lines, start)][:5]
    assert words == ["ACME", "GIVES", "COLLEGE", "GRANT---J.", "R."]  # glued dash stays glued


def test_rochester_dateline_still_skipped():
    lines = layout_page([(100, 650, "ROCHESTER, N.Y. -- The college won a large grant from the state today."), *BODY])
    start = find_body_start(lines)
    assert lines[start.line].words[start.word].text == "The"


def test_two_line_first_paragraph_with_short_last_line():
    # 0017: the first paragraph's second line is only three words long.
    lines = layout_page([
        (90, 150, "January 31, 1969"),
        (160, 320, "Acme Institute of Technology's annual Winter Weekend will be held this"),
        (100, 370, "coming week end."),
        (160, 420, "The four day event, planned by the student council, will include a"),
        (100, 470, "dance, a concert and a snow sculpture contest on the main quadrangle"),
        (100, 520, "with prizes for the best entries from each of the residence halls."),
    ])
    start = find_body_start(lines)
    assert start.line == 1 and start.flags == []


# 1970 letterhead releases: all capitals, double spaced, no dateline, no paragraph indent,
# with a short slug line (a subject tag) under the date.
CAPS_RELEASE = [
    (380, 60, "NEWS from ROCHESTER INSTITUTE OF TECHNOLOGY"),
    (720, 140, "One Lomb Memorial Drive Rochester, New York 14623"),
    (100, 300, "FOR IMMEDIATE RELEASE Contact: Pete Fellows"),
    (100, 340, "November 2, 1970 (716) 464-2330"),
    (100, 380, "TVR"),
    (100, 480, "A DAY-LONG PUBLIC SYMPOSIUM ON METROPOLITAN TRANSPORTATION IN THE ROCHESTER"),
    (100, 590, "AREA WILL BE HELD AT ROCHESTER INSTITUTE OF TECHNOLOGY'S METROPOLITAN CENTER,"),
    (100, 700, "50 MAIN ST. WEST, FROM 9-4:30 ON THURSDAY (NOVEMBER 5). EIGHT SPECIALISTS IN"),
    (100, 810, "TRANSPORTATION FROM GOVERNMENTAL AND INDEPENDENT AGENCIES WILL GIVE SHORT"),
    (100, 920, "PRESENTATIONS, WHICH WILL BE FOLLOWED BY OPEN DISCUSSION SESSIONS."),
]


def test_all_caps_double_spaced_body_is_found_and_flagged():
    lines = layout_page(CAPS_RELEASE)
    start = find_body_start(lines)
    assert lines[start.line].words[start.word].text == "A"
    assert start.line == 5 and start.flags  # a layout guess, so it is sent for review


def test_all_caps_header_block_is_not_taken_for_the_body():
    lines = layout_page(CAPS_RELEASE[:5])  # nothing but a header: no body to find
    assert find_body_start(lines) is None


def test_slug_is_the_short_tag_under_the_date():
    from extractor.layout import find_slug

    lines = layout_page(CAPS_RELEASE)
    assert find_slug(lines, find_body_start(lines)) == "TVR"


def test_slug_is_empty_when_header_ends_at_the_date_or_contact():
    from extractor.layout import find_slug

    lines = layout_page([CAPS_RELEASE[2], CAPS_RELEASE[3], *CAPS_RELEASE[5:]])
    assert find_slug(lines, find_body_start(lines)) == ""


def test_slug_takes_a_headline_above_the_body_but_not_the_dateline():
    from extractor.layout import find_slug

    lines = layout_page([
        (100, 100, "FOR IMMEDIATE RELEASE"), (100, 140, "May 3, 1987"), (100, 180, "Contact: Jane Smith, 475-2400"),
        (100, 300, "RIT DEDICATES NEW IMAGING SCIENCE BUILDING"),
        (100, 400, "ROCHESTER, N.Y. -- The Rochester Institute of Technology dedicated its new"),
        (100, 450, "Center for Imaging Science on Friday, marking the completion of a project"),
        (100, 500, "that began in 1984. More than 300 guests attended the ceremony."),
    ])
    assert find_slug(lines, find_body_start(lines)) == "RIT DEDICATES NEW IMAGING SCIENCE BUILDING"


def test_keyword_checks_use_word_boundaries():
    lines = layout_page([
        (100, 100, "January 9, 1969"),
        (160, 650, "A female student from Halifax has won the regional science fair,"),
        *BODY,
    ])
    start = find_body_start(lines)
    assert start.line == 1 and start.flags == []


# --- consensus -------------------------------------------------------------

def test_article_removal_capitalizes_and_carries_quote():
    from extractor.extract import first_words

    words = [BodyWord(t, 95) for t in ['"A', "special", "showing", "of", '"Winter', "in"]]
    first, _ = first_words(words, "en")
    assert [w.text for w in first] == ['"Special', "showing", "of", '"Winter', "in"]


def test_no_capitalization_without_article():
    from extractor.extract import first_words

    first, _ = first_words([BodyWord(t, 95) for t in ["iPhone", "sales", "rose", "by", "ten"]], "en")
    assert first[0].text == "iPhone"


def test_punctuation_rules_between_engines():
    def agree(t, e):
        a = EngineReading("tesseract", None, [BodyWord(x, 95) for x in t.split()])
        b = EngineReading("easyocr", None, [BodyWord(x, 95) for x in e.split()])
        return reconcile_words([a, b]).reasons == []

    assert agree("John Smith, (R.I.T.) chairman", "John Smith (RIT) chairman")  # EasyOCR omitted marks
    assert not agree("John Smith, chairman", "John Smith; chairman")  # different mark
    assert not agree("John Smith chairman", "John Smith, chairman")  # EasyOCR added a mark
    assert not agree("Will", "will")  # case matters


def test_disagreement_zeroes_confidence():
    a = EngineReading("tesseract", None, [BodyWord("college", 95)])
    b = EngineReading("easyocr", None, [BodyWord("co1lege", 95)])
    r = reconcile_words([a, b])
    assert r.confidence == 0 and "disagree" in r.reasons[0]


def test_period_only_difference_is_agreement():  # still true under the punctuation rules
    a = EngineReading("tesseract", None, [BodyWord("J.", 95), BodyWord("Smith", 95)])
    b = EngineReading("easyocr", None, [BodyWord("J", 95), BodyWord("Smith", 95)])
    r = reconcile_words([a, b])
    assert r.value == "J. Smith" and r.reasons == []


def test_possessive_difference_is_flagged():
    a = EngineReading("tesseract", None, [BodyWord("Technology's", 95)])
    b = EngineReading("easyocr", None, [BodyWord("Technology", 95)])
    assert reconcile_words([a, b]).reasons


def test_agreement_with_low_tesseract_conf_is_flagged():
    a = EngineReading("tesseract", None, [BodyWord("college", 70)])
    b = EngineReading("easyocr", None, [BodyWord("college", 95)])
    assert reconcile_words([a, b]).reasons


# --- network guard ---------------------------------------------------------

def test_netguard_blocks_outbound():
    netguard.enable()
    with pytest.raises(netguard.NetworkBlocked):
        socket.create_connection(("example.com", 80))
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    with pytest.raises(netguard.NetworkBlocked):
        s.connect(("1.1.1.1", 80))
    s.close()


def test_check_start_flags_skipped_prose():
    from extractor.pipeline import _check_start

    lines = layout_page([
        (100, 100, "January 9, 1969"),
        (160, 300, "the first paragraph was skipped by mistake and it is long enough"),
        (100, 350, "to count as prose for this check, so it must be flagged now."),
        *BODY,
    ])
    from extractor.layout import BodyStart
    assert _check_start(lines, BodyStart(3, 0, None))  # chose the later paragraph
    assert _check_start(lines, BodyStart(1, 0, None)) is None  # chose the first


def _readings(*texts):
    names = ["tesseract", "easyocr", "doctr", "trocr"]
    return [EngineReading(names[i], None, [BodyWord(x, 95) for x in t.split()] if t else [])
            for i, t in enumerate(texts)]


def test_two_of_three_majority_verifies():
    r = reconcile_words(_readings("Institute of Technology's new", "Institute of Technology'9 new",
                                  "Institute of Technology's new"))
    assert r.reasons == [] and r.value == "Institute of Technology's new"


def test_tie_is_flagged():
    r = reconcile_words(_readings("one two", "one tw0", "one two", "0ne two"))
    assert r.reasons  # 2 for vs 2 against


def test_missing_reading_counts_against():
    assert reconcile_words(_readings("one two", "one tw0", "")).reasons


def test_majority_without_tesseract_is_not_verified():
    r = reconcile_words(_readings("one tw0", "one two", "one two"))
    assert r.reasons and r.value == "one tw0"  # Tesseract anchors the value; outvoted -> review


def test_edge_specks_do_not_hide_indent():
    # 0008 on Windows: specks at the photo's left edge were merged onto continuation lines.
    from extractor.models import merge_rows

    def speck(x, y):
        return Line([Word("xx", 5.0, (x, y, x + 20, y + 30))])

    lines = merge_rows([
        mkline_at("January 9, 1969", 100, 100),
        mkline_at("Ambassador (R.I.T.) Johnson of Rochester's Kiwanis Club will speak", 160, 650),
        speck(0, 700), mkline_at("at the luncheon and the members of the club are invited to it", 100, 700),
        mkline_at("with their families, and the public is welcome to attend as well.", 100, 750),
    ])
    start = find_body_start(lines)
    assert lines[start.line].words[start.word].text == "Ambassador" and start.flags == []


def test_real_low_confidence_word_next_to_text_is_kept():
    from extractor.models import trim_edge_noise

    words = [Word("Smudged", 20.0, (100, 0, 180, 30)), Word("word", 95.0, (192, 0, 240, 30))]
    assert len(trim_edge_noise(words)) == 2  # no wide gap: it's part of the line


def test_files_are_read_in_natural_order(tmp_path):
    from extractor.loader import find_inputs

    for name in ["release10.pdf", "release2.pdf", "release1.pdf", "Release3.pdf", "0100.jpg", "0020.jpg"]:
        (tmp_path / name).write_bytes(b"x")
    names = [p.name for p in find_inputs([tmp_path])]
    assert names == ["0020.jpg", "0100.jpg", "release1.pdf", "release2.pdf", "Release3.pdf", "release10.pdf"]


def test_second_engines_body_start_doubt_does_not_touch_the_date():
    """EasyOCR's lines often differ from Tesseract's in the first paragraph, so its body start is
    found by position. That says nothing about the header date, which the vote already checks."""
    from extractor.extract import read_fields

    rows = [(100, 100, "FOR IMMEDIATE RELEASE"), (100, 140, "November 2, 1970"),
            (160, 300, "Mr. John M. Ward, 240 Owego St., Candor, N.Y., has joined the staff"),
            (100, 350, "of the Union Central Life Insurance Company, Rochester, as a student."),
            (100, 400, "Ward, a third year Business Administration major, will serve as an agent."),
            (100, 450, "The program is part of the continuing effort to grow and remain consistent.")]
    garbled = [(100, 100, "FOR IMMEDIATE RELEASE"), (100, 140, "November 2, 1970"),
               (160, 300, "Mp Jchn Wrd 24O Owcgo Sl Cardor NY hos jaied tho stoff"),
               (100, 350, "of the Union Central Life Insurance Company, Rochester, as a student."),
               (100, 400, "Ward, a third year Business Administration major, will serve as an agent."),
               (100, 450, "The program is part of the continuing effort to grow and remain consistent.")]
    primary = read_fields("tesseract", layout_page(rows), "en")
    second = read_fields("easyocr", layout_page(garbled), "en", primary.anchor)
    assert any("by position only" in f for f in second.word_flags)  # still doubts where the words are
    assert second.date is not None and second.date_flags == []
    assert primary.date_flags == []


POSITION_FLAG = "second engine's body start located by position only"


def test_alignment_doubt_is_dropped_when_the_second_engine_reads_the_same_words():
    r = _readings("Mr. Richard Hill, 58 Keats", "Mr. Richard Hill 58 Keats", "Mr. Richard Hill, 58 Keats")
    r[1].word_flags.append(POSITION_FLAG)  # EasyOCR dropped a comma, so only letters and digits are compared
    result = reconcile_words(r)
    assert result.reasons == [] and result.value == "Mr. Richard Hill, 58 Keats"


def test_alignment_doubt_stays_when_the_second_engine_reads_different_words():
    r = _readings("Mr. Richard Hill, 58 Keats", "Mr. Richard Hil1, 58 Keats", "Mr. Richard Hill, 58 Keats")
    r[1].word_flags.append(POSITION_FLAG)
    result = reconcile_words(r)  # docTR still gives a majority; the odd engine out is outvoted
    assert result.reasons == []
    two = reconcile_words(_readings("Mr. Richard Hill, 58 Keats", "Mr. Richard Hil1, 58 Keats"))
    assert two.reasons  # with two engines, any disagreement is flagged


def test_other_start_flags_are_not_dropped():
    r = _readings("Mr. Richard Hill, 58 Keats", "Mr. Richard Hill 58 Keats", "Mr. Richard Hill, 58 Keats")
    r[0].word_flags.append("no dateline or paragraph indent; body start inferred from spacing")
    assert reconcile_words(r).reasons  # Tesseract's own layout guess still needs a look


def test_tesseract_doubt_counts_for_less_when_all_three_engines_read_the_same():
    def reasons(conf, engines):
        words = lambda c: [BodyWord("Paul", 95), BodyWord("Kazmierski", c), BodyWord("former", 95)]
        return reconcile_words([EngineReading(e, None, words(conf if e == "tesseract" else 95)) for e in engines]).reasons

    assert reasons(85, ["tesseract", "easyocr", "doctr"]) == []
    assert reasons(85, ["tesseract", "easyocr"]) == ["tesseract confidence 85 < 90 on 'Kazmierski'"]
    assert reasons(75, ["tesseract", "easyocr", "doctr"]) == ["tesseract confidence 75 < 80 on 'Kazmierski'"]


def test_tesseract_doubt_counts_in_full_when_any_engine_reads_otherwise():
    """Three of four engines agreeing still verifies, but Tesseract's own doubt then stands."""
    def words(c, name="Kazmierski"):
        return [BodyWord("Paul", 95), BodyWord(name, c), BodyWord("former", 95)]

    readings = [EngineReading("tesseract", None, words(85)), EngineReading("easyocr", None, words(95)),
                EngineReading("doctr", None, words(95)), EngineReading("ppocr", None, words(95, "Kazmierskl"))]
    assert reconcile_words(readings).reasons == ["tesseract confidence 85 < 90 on 'Kazmierski'"]


def test_the_layout_model_disagreeing_on_the_article_start_doubts_the_words_not_the_date():
    from extractor.extract import read_fields
    from extractor.layout import DISAGREE_FLAG, BodyStart

    lines = layout_page([(100, 100, "FOR IMMEDIATE RELEASE"), (100, 140, "November 2, 1970"),
                         (160, 300, "Mr. John M. Ward, 240 Owego St., Candor, N.Y., has joined the staff"),
                         (100, 350, "of the Union Central Life Insurance Company, Rochester, as a student.")])
    reading = read_fields("tesseract", lines, "en", start=BodyStart(2, 0, None, [DISAGREE_FLAG]))
    assert reading.date.iso == "1970-11-02" and reading.date_flags == []
    assert DISAGREE_FLAG in reading.word_flags


def test_a_month_typed_with_letters_swapped_is_read_and_flagged():
    found, = parse_dates_in_line(mkline_at("Novmeber 9, 1970", 100, 100), 0)
    assert found.iso == "1970-11-09" and "taken as November" in found.flags[0]
    assert not parse_dates_in_line(mkline_at("Volume 9, 1970", 100, 100), 0)
