from types import SimpleNamespace

import pikepdf
import pytest

from xefm_pdftool import actions
from xefm_pdftool.logic import (
    apply_trimbox_pdf,
    extract_pdf,
    insert_pdf,
    merge_pdfs,
    parse_page_ranges,
    pdf_name,
    rotate_pdf,
    split_pages_pdf,
    split_pdf,
    spread_pages_pdf,
    swap_pdf,
    trim_margin_pdf,
    unzip_pdf,
)


class ChooseContext:
    def choose(self, title, items, *, on_result):
        self.title = title
        self.items = list(items)
        self.on_result = on_result


def exercise_action_choice(
    action, operation, target_name, tmp_path, monkeypatch, index
):
    entry = SimpleNamespace(path=tmp_path / "source.pdf")
    target = tmp_path / target_name
    monkeypatch.setattr(actions, "_single_source_target", lambda *args: (entry, target))
    captured = {}
    monkeypatch.setattr(
        actions, operation.__name__, lambda *args, **kwargs: captured.update(kwargs)
    )
    job = SimpleNamespace(
        checkpoint=lambda: None,
        progress=lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(actions, "_start", lambda ctx, title, targets, work: work(job))
    ctx = ChooseContext()

    action(ctx)
    ctx.on_result(index)
    return ctx, captured


def make_pdf(path, page_count):
    document = pikepdf.Pdf.new()
    for number in range(1, page_count + 1):
        page = document.add_blank_page(page_size=(612, 792))
        page.obj["/Resources"] = pikepdf.Dictionary(
            Font=pikepdf.Dictionary(
                F1=pikepdf.Dictionary(
                    Type=pikepdf.Name.Font,
                    Subtype=pikepdf.Name.Type1,
                    BaseFont=pikepdf.Name.Helvetica,
                )
            )
        )
        page.obj["/Contents"] = document.make_stream(
            f"BT /F1 12 Tf 72 720 Td (Page {number}) Tj ET".encode()
        )
    document.save(path)
    document.close()
    return path


def page_text(path):
    with pikepdf.Pdf.open(path) as document:
        return [
            page.obj["/Contents"]
            .read_bytes()
            .decode()
            .replace("BT /F1 12 Tf 72 720 Td (", "")
            .replace(") Tj ET", "")
            for page in document.pages
        ]


def test_pdf_name_adds_extension_and_rejects_paths():
    assert pdf_name(" merged ", "default.pdf") == "merged.pdf"
    assert pdf_name("", "default.pdf") == "default.pdf"
    assert pdf_name("../outside.pdf", "default.pdf") is None


def test_parse_page_ranges():
    assert parse_page_ranges("1-3, 5, 8-10", 10) == [
        (1, 3),
        (5, 5),
        (8, 10),
    ]
    assert parse_page_ranges("1-1000000000", 1_000_000_000) == [(1, 1_000_000_000)]
    for text in ("", "0", "3-1", "1-2,2-3", "one"):
        with pytest.raises(ValueError):
            parse_page_ranges(text, 10)


def test_parse_page_ranges_supports_pdfjig_syntax_with_page_count():
    assert parse_page_ranges("1-3,5,7-,-3--1", 10, allow_overlaps=True) == [
        (1, 3),
        (5, 5),
        (7, 10),
        (8, 10),
    ]
    assert parse_page_ranges("-1", 3) == [(3, 3)]
    assert parse_page_ranges("-3--1", 5) == [(3, 5)]
    assert parse_page_ranges("2-", 5) == [(2, 5)]
    for text in ("", "0", "1-0", "5-3", "1-4", "abc"):
        with pytest.raises(ValueError):
            parse_page_ranges(text, 3)

    with pytest.raises(ValueError, match="outside"):
        parse_page_ranges("-4", 3)


def test_merge_pdfs_preserves_source_order(tmp_path):
    first = make_pdf(tmp_path / "first.pdf", 2)
    second = make_pdf(tmp_path / "second.pdf", 1)
    target = tmp_path / "merged.pdf"

    merge_pdfs([first, second], target)

    assert page_text(target) == ["Page 1", "Page 2", "Page 1"]
    assert first.exists() and second.exists()


def test_merge_pdfs_refuses_to_overwrite_a_source(tmp_path):
    source = make_pdf(tmp_path / "source.pdf", 1)

    with pytest.raises(ValueError, match="overwrite an input"):
        merge_pdfs([source], source)

    assert page_text(source) == ["Page 1"]


def test_split_pdf_writes_requested_ranges(tmp_path):
    source = make_pdf(tmp_path / "source.pdf", 5)
    first = tmp_path / "pages-1-2.pdf"
    second = tmp_path / "pages-5.pdf"

    split_pdf(source, [(1, 2), (5, 5)], [first, second])

    assert page_text(first) == ["Page 1", "Page 2"]
    assert page_text(second) == ["Page 5"]
    assert source.exists()


def test_split_pdf_rejects_out_of_bounds_without_outputs(tmp_path):
    source = make_pdf(tmp_path / "source.pdf", 2)
    target = tmp_path / "pages.pdf"

    with pytest.raises(ValueError, match="exceeds"):
        split_pdf(source, [(1, 3)], [target])

    assert not target.exists()


def test_rotate_pdf_rotates_copy_and_preserves_source(tmp_path):
    source = make_pdf(tmp_path / "source.pdf", 1)
    target = tmp_path / "rotated.pdf"

    rotate_pdf(source, target)

    with pikepdf.Pdf.open(source) as original, pikepdf.Pdf.open(target) as rotated:
        assert original.pages[0].obj.get("/Rotate", 0) == 0
        assert rotated.pages[0].obj["/Rotate"] == 90


def test_rotate_pdf_rejects_unsupported_angle(tmp_path):
    source = make_pdf(tmp_path / "source.pdf", 1)

    with pytest.raises(ValueError, match="Rotation"):
        rotate_pdf(source, tmp_path / "rotated.pdf", 45)


def test_rotate_pdf_can_rotate_only_selected_pages(tmp_path):
    source = make_pdf(tmp_path / "source.pdf", 3)
    target = tmp_path / "rotated.pdf"

    rotate_pdf(source, target, -90, page_ranges="-1")

    with pikepdf.Pdf.open(source) as original, pikepdf.Pdf.open(target) as rotated:
        assert [page.obj.get("/Rotate", 0) for page in original.pages] == [0, 0, 0]
        assert [page.obj.get("/Rotate", 0) for page in rotated.pages] == [0, 0, 270]


def test_extract_pdf_writes_selected_pages_in_requested_order(tmp_path):
    source = make_pdf(tmp_path / "source.pdf", 5)
    target = tmp_path / "extracted.pdf"

    extract_pdf(source, target, "-1,1-2")

    assert page_text(target) == ["Page 5", "Page 1", "Page 2"]
    assert source.exists()


def test_insert_pdf_inserts_other_document_before_requested_page(tmp_path):
    base = make_pdf(tmp_path / "base.pdf", 3)
    inserted = make_pdf(tmp_path / "inserted.pdf", 2)
    target = tmp_path / "result.pdf"

    insert_pdf(base, inserted, target, start=2)

    assert page_text(target) == ["Page 1", "Page 1", "Page 2", "Page 2", "Page 3"]
    assert base.exists() and inserted.exists()


def test_swap_pdf_replaces_the_same_number_of_base_pages_as_inserted(tmp_path):
    base = make_pdf(tmp_path / "base.pdf", 4)
    replacement = make_pdf(tmp_path / "replacement.pdf", 2)
    target = tmp_path / "result.pdf"

    swap_pdf(base, replacement, target, start=2)

    assert page_text(target) == ["Page 1", "Page 1", "Page 2", "Page 4"]


def test_apply_trimbox_and_trim_margin_preserve_sources(tmp_path):
    source = tmp_path / "source.pdf"
    document = pikepdf.Pdf.new()
    page = document.add_blank_page(page_size=(200, 300))
    page.obj["/Resources"] = pikepdf.Dictionary(
        Font=pikepdf.Dictionary(
            F1=pikepdf.Dictionary(
                Type=pikepdf.Name.Font,
                Subtype=pikepdf.Name.Type1,
                BaseFont=pikepdf.Name.Helvetica,
            )
        )
    )
    page.obj["/Contents"] = document.make_stream(
        b"BT /F1 12 Tf 72 720 Td (Page 1) Tj ET"
    )
    page.trimbox = pikepdf.Array([10, 20, 190, 280])
    document.save(source)
    document.close()
    trimbox_target = tmp_path / "trimbox.pdf"
    margin_target = tmp_path / "margin.pdf"

    apply_trimbox_pdf(source, trimbox_target)
    trim_margin_pdf(source, margin_target, "10")

    with (
        pikepdf.Pdf.open(source) as original,
        pikepdf.Pdf.open(trimbox_target) as trimbox,
        pikepdf.Pdf.open(margin_target) as trimmed,
    ):
        expected_trimbox = original.pages[0].trimbox
        assert float(
            trimbox.pages[0].mediabox[2] - trimbox.pages[0].mediabox[0]
        ) == pytest.approx(float(expected_trimbox[2] - expected_trimbox[0]))
        assert float(
            trimbox.pages[0].mediabox[3] - trimbox.pages[0].mediabox[1]
        ) == pytest.approx(float(expected_trimbox[3] - expected_trimbox[1]))
        assert float(
            trimmed.pages[0].cropbox[2] - trimmed.pages[0].cropbox[0]
        ) == pytest.approx(
            float(original.pages[0].cropbox[2] - original.pages[0].cropbox[0]) * 0.8
        )
        assert float(
            trimmed.pages[0].cropbox[3] - trimmed.pages[0].cropbox[1]
        ) == pytest.approx(
            float(original.pages[0].cropbox[3] - original.pages[0].cropbox[1]) * 0.8
        )
    assert page_text(trimbox_target) == ["Page 1"]
    assert source.exists()


def test_trim_margin_rejects_margins_that_remove_the_page(tmp_path):
    source = make_pdf(tmp_path / "source.pdf", 1)

    with pytest.raises(ValueError, match="entire page"):
        trim_margin_pdf(source, tmp_path / "trimmed.pdf", "50")

    assert not (tmp_path / "trimmed.pdf").exists()


def test_trim_margin_applies_each_named_side_in_pdf_coordinates(tmp_path):
    source = make_pdf(tmp_path / "source.pdf", 1)
    target = tmp_path / "trimmed.pdf"

    trim_margin_pdf(source, target, "10,20,30,40")

    with pikepdf.Pdf.open(target) as trimmed:
        assert [float(value) for value in trimmed.pages[0].mediabox] == pytest.approx(
            [244.8, 237.6, 489.6, 712.8]
        )


def test_split_and_spread_pages(tmp_path):
    source = make_pdf(tmp_path / "source.pdf", 2)
    split_target = tmp_path / "split.pdf"
    spread_target = tmp_path / "spread.pdf"

    split_pages_pdf(source, split_target)
    spread_pages_pdf(source, spread_target)

    with (
        pikepdf.Pdf.open(split_target) as split,
        pikepdf.Pdf.open(spread_target) as spread,
        pikepdf.Pdf.open(source) as source_doc,
    ):
        assert len(split.pages) == 4
        assert float(split.pages[0].mediabox[2]) == pytest.approx(
            float(split.pages[1].mediabox[2])
        )
        assert float(split.pages[0].mediabox[2]) == pytest.approx(
            float(source_doc.pages[0].mediabox[2]) / 2
        )
        assert float(spread.pages[0].mediabox[2]) == pytest.approx(
            float(source_doc.pages[0].mediabox[2]) * 2
        )
        assert len(spread.pages) == 1


def test_spread_does_not_scale_pages_to_fill_different_height(tmp_path):
    source = tmp_path / "source.pdf"
    target = tmp_path / "spread.pdf"
    document = pikepdf.Pdf.new()
    document.add_blank_page(page_size=(612, 792))
    document.add_blank_page(page_size=(612, 396))
    document.save(source)
    document.close()

    spread_pages_pdf(source, target)

    with pikepdf.Pdf.open(target) as spread:
        contents = spread.pages[0].Contents.read_bytes()

    assert b"1 0 0 1 612 0 cm" in contents
    assert b"0.5 0 0 0.5" not in contents


def test_spread_swaps_dimensions_for_rotated_pages(tmp_path):
    source = tmp_path / "source.pdf"
    target = tmp_path / "spread.pdf"
    document = pikepdf.Pdf.new()
    for _ in range(2):
        page = document.add_blank_page(page_size=(612, 792))
        page.obj["/Rotate"] = 270
    document.save(source)
    document.close()

    spread_pages_pdf(source, target)

    with pikepdf.Pdf.open(target) as spread:
        assert float(spread.pages[0].mediabox[2]) == pytest.approx(1584)
        assert float(spread.pages[0].mediabox[3]) == pytest.approx(612)


@pytest.mark.parametrize(
    ("index", "vertical", "opposite"),
    [
        (0, False, False),
        (1, False, True),
        (2, True, False),
        (3, True, True),
    ],
)
def test_split_pages_offers_layout_choices(
    tmp_path, monkeypatch, index, vertical, opposite
):
    ctx, captured = exercise_action_choice(
        actions.split_pages,
        actions.split_pages_pdf,
        "split.pdf",
        tmp_path,
        monkeypatch,
        index,
    )

    assert ctx.items == [
        "Left then right (default)",
        "Right then left",
        "Top then bottom",
        "Bottom then top",
    ]
    ctx.on_result(index)
    assert captured["vertical"] is vertical
    assert captured["opposite"] is opposite


@pytest.mark.parametrize(
    ("index", "vertical", "opposite", "single_top"),
    [
        (0, False, False, False),
        (1, False, True, False),
        (2, True, False, False),
        (3, True, True, False),
        (4, False, False, True),
        (5, False, True, True),
        (6, True, False, True),
        (7, True, True, True),
    ],
)
def test_spread_offers_layout_choices(
    tmp_path, monkeypatch, index, vertical, opposite, single_top
):
    ctx, captured = exercise_action_choice(
        actions.spread,
        actions.spread_pages_pdf,
        "spread.pdf",
        tmp_path,
        monkeypatch,
        index,
    )

    assert ctx.items == [
        "Side by side, original order (default)",
        "Side by side, reverse page order",
        "Stacked top to bottom, original order",
        "Stacked bottom to top, reverse page order",
        "Leave page 1 alone; side by side, original order",
        "Leave page 1 alone; side by side, reverse page order",
        "Leave page 1 alone; stacked top to bottom",
        "Leave page 1 alone; stacked bottom to top",
    ]
    ctx.on_result(index)
    assert captured["vertical"] is vertical
    assert captured["opposite"] is opposite
    assert captured["single_top"] is single_top


def test_unzip_pdf_writes_odd_and_even_pages(tmp_path):
    source = make_pdf(tmp_path / "source.pdf", 5)
    odd = tmp_path / "odd.pdf"
    even = tmp_path / "even.pdf"

    unzip_pdf(source, odd, even)

    assert page_text(odd) == ["Page 1", "Page 3", "Page 5"]
    assert page_text(even) == ["Page 2", "Page 4"]
