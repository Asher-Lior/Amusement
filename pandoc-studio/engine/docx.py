"""DOCX 输出：基于 pandoc 默认 reference.docx 重写样式表。

思路：pandoc 生成的 docx 中所有段落都挂在命名样式上（Normal / BodyText /
Heading1-6 / Title ...），因此只要替换 reference.docx 里这些样式的定义，
就能精确控制字号、字体、颜色、对齐、段距、行距与缩进。
"""
from __future__ import annotations

import os
import re
import shutil
import zipfile

from . import paths, tools
from .opts import COLUMN_GAP_MM, column_width_mm, effective_columns, normalize

TEMPLATE_DIR = paths.user_dir("templates")

NS_R = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'

TWIP_PER_PT = 20
TWIP_PER_MM = 56.692913
EMU_PER_MM = 36000

# Pandoc 为标题、作者、摘要生成的样式名。正文从这些段落之后开始分栏。
FRONT_STYLES = {"Title", "Subtitle", "Author", "Date", "AbstractTitle", "Abstract"}


def _tw(pt_val: float) -> int:
    return int(round(float(pt_val) * TWIP_PER_PT))


def ensure_reference_docx() -> str:
    """从 pandoc 导出默认 reference.docx 并缓存到 templates/。"""
    os.makedirs(TEMPLATE_DIR, exist_ok=True)
    path = os.path.join(TEMPLATE_DIR, "reference.docx")
    if os.path.exists(path) and os.path.getsize(path) > 1000:
        return path
    exe = tools.which_pandoc() or "pandoc"
    rc, out, err = tools.run_capture(
        [exe, "--print-default-data-file", "reference.docx"],
        timeout=60, env=tools.subprocess_env())
    if rc != 0 or len(out) < 1000:
        raise RuntimeError("无法导出 pandoc 默认 reference.docx："
                           + err.decode("utf-8", "replace"))
    with open(path, "wb") as f:
        f.write(out)
    return path


def _rpr(o: dict, size_pt: float, bold: bool, italic: bool, color: str,
         font_cjk: str = "", font_latin: str = "") -> str:
    """组装 <w:rPr>，子元素顺序需符合 OOXML schema。
    font_* 为空时沿用正文字体。"""
    latin = font_latin or o["body"]["font_latin"]
    cjk = font_cjk or o["body"]["font_cjk"]
    parts = [
        '<w:rFonts w:ascii="%s" w:hAnsi="%s" w:eastAsia="%s" w:cs="%s"/>'
        % (_esc(latin), _esc(latin), _esc(cjk), _esc(latin))
    ]
    if bold:
        parts.append("<w:b/><w:bCs/>")
    if italic:
        parts.append("<w:i/><w:iCs/>")
    if color:
        parts.append('<w:color w:val="%s"/>' % color)
    sz = max(2, int(round(size_pt * 2)))
    parts.append('<w:sz w:val="%d"/><w:szCs w:val="%d"/>' % (sz, sz))
    return "<w:rPr>%s</w:rPr>" % "".join(parts)


def _align(o: dict | None, default: str = "both") -> str:
    a = (o or {}).get("align", default)
    return {"justify": "both", "both": "both", "left": "left",
            "center": "center", "right": "right"}.get(a, default)


def _esc(s: str) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _heading_style(level: int, h: dict, o: dict) -> str:
    sid = "Heading%d" % level
    ppr = ['<w:keepNext/><w:keepLines/>']
    ppr.append('<w:spacing w:before="%d" w:after="%d" w:line="276" w:lineRule="auto"/>'
               % (_tw(h["before"]), _tw(h["after"])))
    ppr.append('<w:jc w:val="%s"/>' % _align(h, "left"))
    ppr.append('<w:outlineLvl w:val="%d"/>' % (level - 1))
    return (
        '<w:style w:type="paragraph" w:styleId="%s">'
        '<w:name w:val="heading %d"/><w:basedOn w:val="Normal"/>'
        '<w:next w:val="BodyText"/><w:link w:val="%sChar"/>'
        '<w:uiPriority w:val="9"/><w:qFormat/>'
        '<w:pPr>%s</w:pPr>%s</w:style>'
        % (sid, level, sid, "".join(ppr),
           _rpr(o, h["size"], h["bold"], h["italic"], h["color"],
                h.get("font_cjk", ""), h.get("font_latin", "")))
    )


def _para_style(style_id: str, name: str, o: dict, first_line_pt: float,
                keep_next: bool = False, after_pt: float | None = None,
                before_pt: float | None = None, color: str = "",
                size_pt: float | None = None, bold: bool = False,
                italic: bool = False, align: str | None = None,
                extra_pPr: str = "", outline: int | None = None,
                font_cjk: str = "", font_latin: str = "",
                based_on: str | None = "Normal") -> str:
    b = o["body"]
    ppr = []
    if keep_next:
        ppr.append("<w:keepNext/>")
    ppr.append('<w:spacing w:before="%d" w:after="%d" w:line="%d" w:lineRule="auto"/>'
               % (_tw(b["before"] if before_pt is None else before_pt),
                  _tw(b["after"] if after_pt is None else after_pt),
                  int(round(240 * float(b["line"])))))
    if first_line_pt > 0:
        ppr.append('<w:ind w:firstLine="%d"/>' % _tw(first_line_pt))
    ppr.append('<w:jc w:val="%s"/>' % _align({"align": align or b["align"]}))
    if outline is not None:
        ppr.append('<w:outlineLvl w:val="%d"/>' % outline)
    ppr.append(extra_pPr)
    based = '<w:basedOn w:val="%s"/>' % based_on if based_on else ""
    return (
        '<w:style w:type="paragraph" w:styleId="%s">'
        '<w:name w:val="%s"/>%s'
        '<w:qFormat/><w:pPr>%s</w:pPr>%s</w:style>'
        % (style_id, name, based, "".join(ppr),
           _rpr(o, size_pt if size_pt is not None else b["size"], bold, italic, color,
                font_cjk, font_latin))
    )


def _doc_defaults(o: dict) -> str:
    b = o["body"]
    sz = max(2, int(round(float(b["size"]) * 2)))
    return (
        '<w:docDefaults><w:rPrDefault><w:rPr>'
        '<w:rFonts w:ascii="%s" w:hAnsi="%s" w:eastAsia="%s" w:cs="%s"/>'
        '<w:sz w:val="%d"/><w:szCs w:val="%d"/>'
        '<w:lang w:val="en-US" w:eastAsia="zh-CN" w:bidi="ar-SA"/>'
        '</w:rPr></w:rPrDefault>'
        '<w:pPrDefault><w:pPr><w:spacing w:line="%d" w:lineRule="auto"/></w:pPr>'
        '</w:pPrDefault></w:docDefaults>'
        % (_esc(b["font_latin"]), _esc(b["font_latin"]), _esc(b["font_cjk"]),
           _esc(b["font_latin"]), sz, sz, int(round(240 * float(b["line"]))))
    )


def _table_style(o: dict) -> str:
    """生成标准 table 类型样式。pandoc 的表格引用 w:tblStyle val="Table"，
    样式必须是 w:type="table" 才会被 Word 应用（这点极易踩坑）。"""
    t = o["table"]
    b = o["body"]
    style = t["style"]
    pad = _tw(t["cell_pad"])

    def bd(tag: str, sz: int, color: str = "auto", val: str = "single") -> str:
        return '<w:%s w:val="%s" w:sz="%d" w:space="0" w:color="%s"/>' % (tag, val, sz, color)

    def none(tag: str) -> str:
        return '<w:%s w:val="none" w:sz="0" w:space="0" w:color="auto"/>' % tag

    if style == "three_line":
        borders = (bd("top", 12) + none("left") + bd("bottom", 12) + none("right")
                   + none("insideH") + none("insideV"))
    elif style == "grid":
        borders = "".join(bd(k, 4, "A6A6A6") for k in
                          ("top", "left", "bottom", "right", "insideH", "insideV"))
    elif style == "rows":
        borders = (bd("top", 12) + none("left") + bd("bottom", 12) + none("right")
                   + bd("insideH", 4, "D9D9D9") + none("insideV"))
    else:  # none
        borders = "".join(none(k) for k in
                          ("top", "left", "bottom", "right", "insideH", "insideV"))

    align = {"left": "left", "center": "center", "right": "right"}.get(t["align"], "center")

    # 表头行：加粗、可带下边线（三线表的关键那条线）与底色
    head_tc = ""
    if style == "three_line":
        head_tc += '<w:tcBorders><w:bottom w:val="single" w:sz="6" w:space="0" w:color="auto"/></w:tcBorders>'
    if t["head_bg"]:
        head_tc += '<w:shd w:val="clear" w:color="auto" w:fill="%s"/>' % t["head_color"]
    head_rpr = "<w:b/><w:bCs/>" if t["head_bold"] else ""
    first_row = ""
    if head_tc or head_rpr:
        first_row = ('<w:tblStylePr w:type="firstRow">'
                     + ("<w:rPr>%s</w:rPr>" % head_rpr if head_rpr else "")
                     + ("<w:tcPr>%s</w:tcPr>" % head_tc if head_tc else "")
                     + "</w:tblStylePr>")

    band = ""
    if t["zebra"]:
        band = ('<w:tblStylePr w:type="band1Horz"><w:tcPr>'
                '<w:shd w:val="clear" w:color="auto" w:fill="F7F9FB"/>'
                '</w:tcPr></w:tblStylePr>')

    return (
        '<w:style w:type="table" w:default="1" w:styleId="Table">'
        '<w:name w:val="Table"/><w:basedOn w:val="TableNormal"/>'
        '<w:uiPriority w:val="59"/><w:qFormat/>'
        '<w:tblPr>'
        '<w:tblW w:type="auto" w:w="0"/>'
        '<w:jc w:val="%s"/>'
        '<w:tblBorders>%s</w:tblBorders>'
        '<w:tblCellMar>'
        '<w:top w:w="%d" w:type="dxa"/><w:left w:w="108" w:type="dxa"/>'
        '<w:bottom w:w="%d" w:type="dxa"/><w:right w:w="108" w:type="dxa"/>'
        '</w:tblCellMar>'
        '<w:tblLook w:val="04A0" w:firstRow="1" w:lastRow="0" w:firstColumn="0"'
        ' w:lastColumn="0" w:noHBand="0" w:noVBand="1"/>'
        '</w:tblPr>'
        '%s%s'
        '</w:style>'
        % (align, borders, pad, pad, first_row, band)
    )


def _fix_tables(doc_xml: str, o: dict) -> str:
    """表格宽度与整体对齐写在 tblPr 上，覆盖样式默认值。"""
    t = o["table"]
    pct = int(round(t["width"] * 50))
    align = {"left": "left", "center": "center", "right": "right"}.get(t["align"], "center")

    def fix(m: re.Match) -> str:
        inner = m.group(1)
        inner = re.sub(r'<w:tblW\b[^>]*/>', '<w:tblW w:type="pct" w:w="%d"/>' % pct, inner)
        if "<w:jc " in inner:
            inner = re.sub(r'<w:jc\b[^>]*/>', '<w:jc w:val="%s"/>' % align, inner)
        else:
            inner = re.sub(r'(<w:tblW\b[^>]*/>)', r'\1<w:jc w:val="%s"/>' % align, inner)
        return "<w:tblPr>" + inner + "</w:tblPr>"

    return re.sub(r"<w:tblPr>(.*?)</w:tblPr>", fix, doc_xml, flags=re.S)


def _retag_table_text(doc_xml: str) -> str:
    """表格单元格里的段落统一改用 TableText 样式。

    pandoc 给表格单元格和紧凑列表都用 Compact，两者字号必须分开：
    列表跟正文一致，表格按「字号比例」缩放。
    """
    def fix(m: re.Match) -> str:
        return re.sub(r'(<w:pStyle w:val=")Compact(")', r"\1TableText\2", m.group(0))

    return re.sub(r"<w:tbl\b[^>]*>.*?</w:tbl>", fix, doc_xml, flags=re.S)


def build_reference_docx(o: dict, out_path: str) -> str:
    """生成定制样式的 reference.docx。"""
    src = ensure_reference_docx()
    b = o["body"]
    indent_pt = float(b["indent"]) * float(b["size"])
    tb = o["title_block"]

    styles = {
        "Normal": _para_style("Normal", "Normal", o, 0, after_pt=0, based_on=None)
        .replace('<w:style w:type="paragraph" w:styleId="Normal">',
                 '<w:style w:type="paragraph" w:default="1" w:styleId="Normal">'),
        "BodyText": _para_style("BodyText", "Body Text", o, indent_pt),
        "FirstParagraph": _para_style("FirstParagraph", "First Paragraph", o, indent_pt),
        # 列表项（pandoc 的紧凑列表用 Compact）。必须与正文同字号：
        # 表格字号比例另由 TableText 控制，不能拿 Compact 顶替，否则整篇列表都被缩小。
        "Compact": _para_style("Compact", "Compact", o, 0, before_pt=0, after_pt=0),
        # 表格单元格段落：字号 = 正文 × 表格字号比例
        "TableText": _para_style("TableText", "Table Text", o, 0, before_pt=0, after_pt=0,
                                 size_pt=float(b["size"]) * float(o["table"]["font_scale"])),
        # 标题页：字体必须用 title_block 的设置，否则「大标题字体」在 Word 里失效
        "Title": _para_style("Title", "Title", o, 0, keep_next=True,
                             before_pt=0, after_pt=6, color=tb["color"],
                             size_pt=tb["size"], bold=tb["bold"], italic=tb["italic"],
                             align=tb["align"],
                             font_cjk=tb.get("font_cjk", ""), font_latin=tb.get("font_latin", "")),
        "Subtitle": _para_style("Subtitle", "Subtitle", o, 0, keep_next=True,
                                before_pt=0, after_pt=18, color="595959",
                                size_pt=max(10, float(tb["size"]) * 0.6),
                                italic=True, align=tb["align"],
                                font_cjk=tb.get("font_cjk", ""),
                                font_latin=tb.get("font_latin", "")),
        "Author": _para_style("Author", "Author", o, 0, before_pt=0, after_pt=4,
                              size_pt=float(b["size"]), align=tb["align"]),
        "Date": _para_style("Date", "Date", o, 0, before_pt=0, after_pt=18,
                            size_pt=float(b["size"]), align=tb["align"]),
        "AbstractTitle": _para_style("AbstractTitle", "Abstract Title", o, 0,
                                     keep_next=True, before_pt=12, after_pt=6,
                                     size_pt=float(b["size"]), bold=True,
                                     align="center"),
        "Abstract": _para_style("Abstract", "Abstract", o, 0, before_pt=0,
                                after_pt=12, size_pt=max(8, float(b["size"]) - 1),
                                align="left"),
        "Caption": _para_style("Caption", "Caption", o, 0, before_pt=4, after_pt=10,
                               size_pt=max(8, float(b["size"]) - 2),
                               align="center", italic=True),
        "ImageCaption": _para_style("ImageCaption", "Image Caption", o, 0,
                                    before_pt=4, after_pt=12,
                                    size_pt=max(8, float(b["size"]) - 2),
                                    align="center", italic=True),
        "TableCaption": _para_style("TableCaption", "Table Caption", o, 0,
                                    before_pt=8, after_pt=4,
                                    size_pt=max(8, float(b["size"]) - 2),
                                    align="center", bold=True),
        "TOCHeading": _para_style("TOCHeading", "TOC Heading", o, 0, keep_next=True,
                                  before_pt=0, after_pt=12, size_pt=float(o["headings"]["h1"]["size"]),
                                  bold=True, color=o["headings"]["h1"]["color"],
                                  align=o["headings"]["h1"]["align"], outline=9),
        "Table": _table_style(o),
        "EquationImage": (
            '<w:style w:type="paragraph" w:styleId="EquationImage">'
            '<w:name w:val="Equation Image"/><w:basedOn w:val="Normal"/>'
            '<w:qFormat/><w:pPr><w:keepLines/>'
            '<w:spacing w:before="%d" w:after="%d" w:line="240" w:lineRule="auto"/>'
            '<w:ind w:firstLine="0"/><w:jc w:val="center"/></w:pPr>'
            '<w:rPr><w:sz w:val="%d"/><w:szCs w:val="%d"/></w:rPr></w:style>'
            % (_tw(8), _tw(8), int(round(float(b["size"]) * 2)),
               int(round(float(b["size"]) * 2)))
        ),
        "VerbatimChar": (
            '<w:style w:type="character" w:styleId="VerbatimChar">'
            '<w:name w:val="Verbatim Char"/><w:basedOn w:val="DefaultParagraphFont"/>'
            '<w:rPr><w:rFonts w:ascii="%s" w:hAnsi="%s" w:eastAsia="%s"/>'
            '<w:sz w:val="%d"/></w:rPr></w:style>'
            % (_esc(o["code"]["font"]), _esc(o["code"]["font"]), _esc(b["font_cjk"]),
               max(2, int(round(float(o["code"]["size"]) * 2))))
        ),
        # 代码块段落：模板里这个样式没有 rPr、底色写死 f8f8f8，
        # 导致「代码块」面板的字体/字号/背景开关在 Word 里都不生效。
        "SourceCode": (
            '<w:style w:type="paragraph" w:customStyle="1" w:styleId="SourceCode">'
            '<w:name w:val="Source Code"/><w:basedOn w:val="Normal"/>'
            '<w:link w:val="VerbatimChar"/>'
            '<w:pPr><w:wordWrap w:val="off"/>'
            '<w:spacing w:before="%d" w:after="%d" w:line="240" w:lineRule="auto"/>'
            '<w:ind w:firstLine="0"/><w:jc w:val="left"/>%s</w:pPr>'
            '<w:rPr><w:rFonts w:ascii="%s" w:hAnsi="%s" w:eastAsia="%s" w:cs="%s"/>'
            '<w:sz w:val="%d"/><w:szCs w:val="%d"/></w:rPr></w:style>'
            % (_tw(8), _tw(8),
               ('<w:shd w:val="clear" w:color="auto" w:fill="F6F8FA"/>'
                if o["code"]["bg"] else ""),
               _esc(o["code"]["font"]), _esc(o["code"]["font"]), _esc(b["font_cjk"]),
               _esc(o["code"]["font"]),
               max(2, int(round(float(o["code"]["size"]) * 2))),
               max(2, int(round(float(o["code"]["size"]) * 2))))
        ),
    }
    for i in range(1, 7):
        styles["Heading%d" % i] = _heading_style(i, o["headings"]["h%d" % i], o)

    with zipfile.ZipFile(src, "r") as zin:
        items = {n: zin.read(n) for n in zin.namelist()}

    xml = items["word/styles.xml"].decode("utf-8")
    xml = re.sub(r"<w:docDefaults>.*?</w:docDefaults>", _doc_defaults(o), xml, flags=re.S)
    for sid, block in styles.items():
        pat = re.compile(r'<w:style [^>]*w:styleId="%s"[^>]*>.*?</w:style>' % re.escape(sid), re.S)
        if pat.search(xml):
            xml = pat.sub(lambda m: block, xml, count=1)
        else:
            xml = xml.replace("</w:styles>", block + "</w:styles>")
    items["word/styles.xml"] = xml.encode("utf-8")

    # 页面尺寸 / 页边距 / 页码
    doc = items["word/document.xml"].decode("utf-8")
    pg = o["page"]
    cw, ch = pg["w_mm"], pg["h_mm"]
    sect = (
        '<w:sectPr>%s'
        '<w:pgSz w:w="%d" w:h="%d"%s/>'
        '<w:pgMar w:top="%d" w:right="%d" w:bottom="%d" w:left="%d" w:header="851" w:footer="992" w:gutter="0"/>'
        '<w:cols w:space="425"/><w:docGrid w:type="lines" w:linePitch="312"/>'
        '</w:sectPr>'
        % ("__FOOTER_REF__",
           int(cw * TWIP_PER_MM), int(ch * TWIP_PER_MM),
           ' w:orient="landscape"' if pg["orient"] == "landscape" else "",
           int(pg["m_top"] * TWIP_PER_MM), int(pg["m_right"] * TWIP_PER_MM),
           int(pg["m_bottom"] * TWIP_PER_MM), int(pg["m_left"] * TWIP_PER_MM))
    )
    if pg["page_numbers"]:
        doc = _add_footer(items, doc, sect)
    else:
        doc = re.sub(r"<w:sectPr>.*?</w:sectPr>", sect.replace("__FOOTER_REF__", ""), doc, flags=re.S) \
            if re.search(r"<w:sectPr>", doc) else doc.replace("</w:body>", sect.replace("__FOOTER_REF__", "") + "</w:body>")
    items["word/document.xml"] = doc.encode("utf-8")

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zout:
        for name, data in items.items():
            zout.writestr(name, data)
    return out_path


FOOTER_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n'
    '<w:ftr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
    '<w:p><w:pPr><w:jc w:val="center"/><w:spacing w:before="0" w:after="0"/></w:pPr>'
    '<w:r><w:rPr><w:sz w:val="18"/></w:rPr><w:fldChar w:fldCharType="begin"/></w:r>'
    '<w:r><w:rPr><w:sz w:val="18"/></w:rPr><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
    '<w:r><w:rPr><w:sz w:val="18"/></w:rPr><w:fldChar w:fldCharType="separate"/></w:r>'
    '<w:r><w:rPr><w:sz w:val="18"/></w:rPr><w:t>1</w:t></w:r>'
    '<w:r><w:rPr><w:sz w:val="18"/></w:rPr><w:fldChar w:fldCharType="end"/></w:r>'
    '</w:p></w:ftr>'
)


def _add_footer(items: dict, doc: str, sect: str) -> str:
    """注入 footer1.xml 并在 sectPr 上引用，实现页脚页码。"""
    rid = "rIdPandocPage"
    items["word/footer1.xml"] = FOOTER_XML.encode("utf-8")

    rels = items["word/_rels/document.xml.rels"].decode("utf-8")
    if "footer1.xml" not in rels:
        rels = rels.replace(
            "</Relationships>",
            '<Relationship Id="%s" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/></Relationships>' % rid,
        )
    items["word/_rels/document.xml.rels"] = rels.encode("utf-8")

    ct = items["[Content_Types].xml"].decode("utf-8")
    if "footer1.xml" not in ct:
        ct = ct.replace(
            "</Types>",
            '<Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/></Types>',
        )
    items["[Content_Types].xml"] = ct.encode("utf-8")

    ref = '<w:footerReference w:type="default" r:id="%s"/>' % rid
    body = sect.replace("__FOOTER_REF__", ref)
    if re.search(r"<w:sectPr>", doc):
        return re.sub(r"<w:sectPr>.*?</w:sectPr>", body, doc, flags=re.S)
    return doc.replace("</w:body>", body + "</w:body>")


def _style_image_paragraphs(xml: str) -> str:
    """只含一张图片的段落套用 EquationImage：居中、无缩进、上下留白。

    pandoc 会在图片后补一个只含空格的 <w:t>，不能因此把整段判成"有文字"，
    否则图片段落会沿用正文样式（两端对齐），宽图看起来就偏右。
    """
    def fix(m: re.Match) -> str:
        block = m.group(0)
        if "<w:drawing" not in block:
            return block
        # 去掉纯空白的文本 run 后再判断是否还有真实文字
        visible = re.sub(r"<w:t[^>]*>\s*</w:t>", "", block)
        if "<w:t" in visible:
            return block
        new_ppr = '<w:pPr><w:pStyle w:val="EquationImage"/></w:pPr>'
        if "<w:pPr>" in block:
            return re.sub(r"<w:pPr>.*?</w:pPr>", new_ppr, block, count=1, flags=re.S)
        return re.sub(r"(<w:p\b[^>]*>)", r"\1" + new_ppr, block, count=1)

    return re.sub(r"<w:p\b.*?</w:p>", fix, xml, flags=re.S)


def _front_matter_end(doc: str) -> int:
    """返回标题/作者/摘要/TOC 结束后，正文第一个顶层块的位置。

    只扫描顶层 <w:p>/<w:tbl>，避免把表格单元格里的段落当成正文起点。
    """
    body = doc.find("<w:body>")
    if body < 0:
        return 0
    pos = body + len("<w:body>")
    seen = False
    end = 0
    while True:
        m = re.search(r"<w:(p|tbl)\b", doc[pos:])
        if not m:
            return end if seen else 0
        start = pos + m.start()
        if m.group(1) == "tbl":
            return start if seen else 0
        close = doc.find("</w:p>", start)
        if close < 0:
            return end if seen else 0
        block = doc[start:close + 6]
        sm = re.search(r'<w:pStyle w:val="([^"]+)"', block)
        sid = sm.group(1) if sm else ""
        if sid in FRONT_STYLES or sid.startswith("TOC"):
            seen = True
            end = close + 6
            pos = end
            continue
        return start if seen else 0


def _columns_sect(sect: str, num: int, continuous: bool = False,
                  strip_notes: bool = False) -> str:
    """改写 sectPr 的栏数与分节类型。"""
    out = re.sub(r"<w:type\b[^>]*/>", "", sect)
    if continuous:
        out = re.sub(r"(<w:sectPr\b[^>]*>)",
                     r'\1<w:type w:val="continuous"/>', out, count=1)
    cols = '<w:cols w:num="%d" w:space="%d"%s/>' % (
        num, int(round(COLUMN_GAP_MM * TWIP_PER_MM)),
        ' w:equalWidth="1"' if num > 1 else "")
    if re.search(r"<w:cols\b[^>]*/>", out):
        out = re.sub(r"<w:cols\b[^>]*/>", cols, out, count=1)
    else:
        out = out.replace("</w:sectPr>", cols + "</w:sectPr>")
    # 前置部分不重复脚注编号设置，避免摘要区脚注重新从 1 开始。
    if strip_notes:
        out = re.sub(r"<w:footnotePr>.*?</w:footnotePr>", "", out, flags=re.S)
        out = re.sub(r"<w:endnotePr>.*?</w:endnotePr>", "", out, flags=re.S)
    return out


def _two_column_layout(doc: str, o: dict) -> str:
    """标题/作者/摘要保持单栏，正文切换为双栏。

    Word 没有“文字流中途分栏”的属性，必须用连续分节：
    在正文第一个段落前插入一个只含 sectPr 的空段落，作为单栏部分的结束；
    文档末尾的 sectPr 改为双栏且 continuous。
    """
    if effective_columns(o) != 2:
        return doc
    sects = list(re.finditer(r"<w:sectPr\b.*?</w:sectPr>", doc, re.S))
    if not sects:
        return doc
    final = sects[-1]
    end = _front_matter_end(doc[:final.start()])
    if end <= 0:
        # 没有标题/摘要等前置内容：整篇直接双栏即可。
        return doc[:final.start()] + _columns_sect(final.group(0), 2, False) + doc[final.end():]

    one = _columns_sect(final.group(0), 1, False, strip_notes=True)
    one_inner = re.sub(r"^<w:sectPr\b[^>]*>|</w:sectPr>$", "", one)
    brk = "<w:p><w:pPr><w:sectPr>%s</w:sectPr></w:pPr></w:p>" % one_inner

    # 先替换末尾 sectPr，再插入分节段落，避免偏移。
    new_doc = doc[:final.start()] + _columns_sect(final.group(0), 2, True) + doc[final.end():]
    return new_doc[:end] + brk + new_doc[end:]


def _fit_images_to_column(doc: str, o: dict) -> str:
    """Word 的 width=100% 是按整页文字宽度算的，双栏下会溢出栏宽。"""
    if effective_columns(o) != 2:
        return doc
    max_cx = int(column_width_mm(o) * EMU_PER_MM)

    def fix(tag: re.Match) -> str:
        s = tag.group(0)
        mcx = re.search(r'\bcx="(\d+)"', s)
        mcy = re.search(r'\bcy="(\d+)"', s)
        if not mcx or not mcy:
            return s
        cx, cy = int(mcx.group(1)), int(mcy.group(1))
        if cx <= max_cx or cx <= 0:
            return s
        ratio = max_cx / float(cx)
        s = re.sub(r'\bcx="\d+"', 'cx="%d"' % max_cx, s, count=1)
        s = re.sub(r'\bcy="\d+"', 'cy="%d"' % max(1, int(round(cy * ratio))), s, count=1)
        return s

    doc = re.sub(r"<wp:extent\b[^>]*/>", fix, doc)
    doc = re.sub(r"<a:ext\b[^>]*/>", fix, doc)
    return doc


def postprocess_docx(path: str, o: dict) -> str:
    """pandoc 会重建 document.xml，表格的 tblPr 只能在其输出之后改写。"""
    if o["target"] != "docx":
        return path
    try:
        with zipfile.ZipFile(path, "r") as zin:
            items = {n: zin.read(n) for n in zin.namelist()}
    except (OSError, zipfile.BadZipFile):
        return path

    name = "word/document.xml"
    if name not in items:
        return path
    doc = items[name].decode("utf-8")
    fixed = _fix_tables(doc, o)
    fixed = _retag_table_text(fixed)
    fixed = _style_image_paragraphs(fixed)
    fixed = _two_column_layout(fixed, o)
    fixed = _fit_images_to_column(fixed, o)
    if fixed == doc:
        return path

    items[name] = fixed.encode("utf-8")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zout:
        for n, data in items.items():
            zout.writestr(n, data)
    return path
