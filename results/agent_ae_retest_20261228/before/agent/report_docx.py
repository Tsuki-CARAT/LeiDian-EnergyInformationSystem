"""Native editable Word document. No desktop Office or package install at runtime."""

import io
import re
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NAVY, TEAL, INK, MUTED = "183B57", "006C70", "1B3144", "435D72"


def run(text, size=24, color=INK, bold=False):
    clean = escape(re.sub(r"[\x00-\x08\x0b-\x0c\x0e-\x1f]", "", str(text)))
    return (
        '<w:r><w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:eastAsia="微软雅黑"/>'
        + ("<w:b/>" if bold else "")
        + f'<w:color w:val="{color}"/><w:sz w:val="{size}"/></w:rPr>'
        + f'<w:t xml:space="preserve">{clean}</w:t></w:r>'
    )


def paragraph(content, *, before=0, after=100, line=340, align="left", style="Normal", page=False):
    keep = "<w:keepNext/>" if style != "Normal" else ""
    br = "<w:pageBreakBefore/>" if page else ""
    return (
        f'<w:p><w:pPr><w:pStyle w:val="{style}"/>{keep}{br}<w:widowControl/>'
        f'<w:spacing w:before="{before}" w:after="{after}" w:line="{line}" w:lineRule="exact"/>'
        f'<w:jc w:val="{align}"/></w:pPr>{content}</w:p>'
    )


def heading(text, page=False):
    return paragraph(
        run(text, 30, "000000", True),
        before=0 if page else 170,
        after=90,
        line=430,
        style="Heading1",
        page=page,
    )


def table(rows, widths, *, sources=False):
    edges = "".join(
        f'<w:{e} w:val="single" w:sz="4" w:color="D9D9D9"/>'
        for e in ("top", "left", "bottom", "right", "insideH", "insideV")
    )
    pads = "".join(
        f'<w:{e} w:w="{v}" w:type="dxa"/>'
        for e, v in (("top", 88), ("left", 105), ("bottom", 88), ("right", 105))
    )
    cols = "".join(f'<w:gridCol w:w="{width}"/>' for width in widths)
    parts = [
        f'<w:tbl><w:tblPr><w:tblW w:w="{sum(widths)}" w:type="dxa"/><w:tblBorders>{edges}</w:tblBorders><w:tblLayout w:type="fixed"/><w:tblCellMar>{pads}</w:tblCellMar></w:tblPr><w:tblGrid>{cols}</w:tblGrid>'
    ]
    for i, row in enumerate(rows):
        parts.append(
            "<w:tr><w:trPr><w:cantSplit/>" + ("<w:tblHeader/>" if not i else "") + "</w:trPr>"
        )
        for j, (text, width) in enumerate(zip(row, widths, strict=True)):
            bg = NAVY if not i else ("EDF6F7" if i % 2 else "FFFFFF")
            parts.append(
                f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/><w:shd w:fill="{bg}"/><w:vAlign w:val="center"/></w:tcPr>'
            )
            for k, s in enumerate(text.split("\n")):
                color = "FFFFFF" if not i else (TEAL if not j else (MUTED if k else INK))
                parts.append(
                    paragraph(
                        run(s, 20 if k else 21, color, not i or not j),
                        line=280 if k else 310,
                        after=0,
                        align="left" if sources or not j else "right",
                    )
                )
            parts.append("</w:tc>")
        parts.append("</w:tr>")
    return "".join(parts) + "</w:tbl>"


def body(v):
    cells = v["cells"]
    values = "　　".join(f"格点 {c['cell_id']}　{c['probability']:.2%}" for c in cells)
    sources = [["资料类别", "取数依据及项目内相对路径"]]
    sources.extend([title, "\n".join([note, *paths])] for title, note, paths in v["refs"])
    return "".join(
        [
            paragraph(run(v["title"], 38, "000000", True), line=540, after=110, style="Title"),
            paragraph(run(v["issued"], 23, NAVY, True), line=320, after=40),
            paragraph(run(v["window"], 23, MUTED), line=320, after=80),
            heading("线路风险研判"),
            paragraph(run(v["lead"], 25, NAVY, True), line=380),
            paragraph(run(v["distribution"])),
            heading("起报前实况与预测时段对照"),
            paragraph(run(v["observed"])),
            table(v["comparison"], [1940, 1980, 1920, 1800, 1720]),
            paragraph(run(v["forecast"]), before=150),
            paragraph(
                run(v["scope"] + "高值格点　", 21, TEAL, True) + run(values, 21, NAVY), line=310
            ),
            paragraph(
                run(
                    "观测和预测均不含结束时刻。走廊按杆塔所在格点去重，峰值并列时按格点编号排序。",
                    20,
                    MUTED,
                ),
                line=290,
            ),
            heading("下一次起报的复核重点"),
            paragraph(run(v["attention"])),
            paragraph(run(v["advice"])),
            heading("风险分的计算与分级", True),
            paragraph(run(v["method"])),
            paragraph(run(v["basis"])),
            paragraph(
                run(
                    "格点平均值对每个格点只计一次。多基杆塔落在同一格点时，杆塔平均值会与格点平均值不同。35% 用于计算暴露杆塔数量。",
                    22,
                    MUTED,
                ),
                line=320,
            ),
            heading("项目文件与核对方法"),
            paragraph(
                run(
                    "以下路径从项目根目录算起。复核时请使用同一条线路、起报时间和预测时段。",
                    22,
                    MUTED,
                ),
                line=310,
            ),
            table(sources, [1680, 7680], sources=True),
            heading("适用范围"),
            paragraph(
                run(v["note"] + " 措施库条目仅供预案讨论，实际作业须经专业人员复核。", 22, MUTED),
                line=320,
            ),
        ]
    )


def relationships(items):
    return (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + "".join(
            f'<Relationship Id="rId{i}" Type="{R}/{kind}" Target="{file}"/>'
            for i, (kind, file) in enumerate(items, 1)
        )
        + "</Relationships>"
    )


def render_docx(v):
    buf = io.BytesIO()
    with ZipFile(buf, "w", ZIP_DEFLATED) as z:

        def put(name, xml):
            z.writestr(name, '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' + xml)

        types = {
            "document": "document.main",
            "styles": "styles",
            "header1": "header",
            "footer1": "footer",
        }
        overrides = "".join(
            f'<Override PartName="/word/{name}.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.{kind}+xml"/>'
            for name, kind in types.items()
        )
        put(
            "[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
            + overrides
            + "</Types>",
        )
        put("_rels/.rels", relationships([("officeDocument", "word/document.xml")]))
        put(
            "word/_rels/document.xml.rels",
            relationships(
                [("styles", "styles.xml"), ("header", "header1.xml"), ("footer", "footer1.xml")]
            ),
        )
        put(
            "word/styles.xml",
            f'<w:styles xmlns:w="{W}"><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:eastAsia="微软雅黑"/><w:sz w:val="24"/></w:rPr></w:style><w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/></w:style><w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:pPr><w:outlineLvl w:val="0"/></w:pPr></w:style></w:styles>',
        )
        header = paragraph(
            run("雷迹　配电网雷电风险研判", 20, TEAL, True)
            + run("　　　" + v["label"] + "　教学专用", 19, MUTED),
            line=300,
        )
        put("word/header1.xml", f'<w:hdr xmlns:w="{W}">{header}</w:hdr>')
        page = '<w:fldSimple w:instr=" PAGE ">' + run("1", 20, TEAL) + "</w:fldSimple>"
        footer = paragraph(
            run(v["title"] + "　　　第 ", 19, MUTED) + page + run(" 页", 19, MUTED),
            align="right",
            line=300,
        )
        put("word/footer1.xml", f'<w:ftr xmlns:w="{W}">{footer}</w:ftr>')
        section = '<w:sectPr><w:headerReference w:type="default" r:id="rId2"/><w:footerReference w:type="default" r:id="rId3"/><w:pgSz w:w="12240" w:h="15840"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="680" w:footer="620" w:gutter="0"/></w:sectPr>'
        put(
            "word/document.xml",
            f'<w:document xmlns:w="{W}" xmlns:r="{R}"><w:body>{body(v)}{section}</w:body></w:document>',
        )
    return buf.getvalue()
