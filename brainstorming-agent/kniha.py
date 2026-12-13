"""Společná vektorová sazba 16 : 9 pro přehrávač i vícestránkové PDF."""
from functools import lru_cache
from io import BytesIO
from math import cos, pi, sin
from pathlib import Path
import os
import re
from threading import RLock

from reportlab.graphics import renderPDF, renderSVG
from reportlab.graphics.shapes import Circle, Drawing, Line, Path as Curve, Rect, String
from reportlab.lib.colors import HexColor
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas


W, H = 1280, 720
BG, INK, SOFT, LINE = "#0b1b2c", "#f0f7ff", "#adc7d9", "#294459"
MINT, VIOLET, GOLD = "#68e7bc", "#b9adff", "#ffcb81"
PALETTE = {"start": MINT, "ask": GOLD, "change": VIOLET, "paths": VIOLET, "finish": MINT, "next": GOLD}
REGULAR, BOLD = "StoryText", "StoryBold"
_LOCK = RLock()


@lru_cache(maxsize=1)
def fonts():
    candidates = [
        (Path(os.getenv("WINDIR", "C:/Windows")) / "Fonts", "segoeui.ttf", "segoeuib.ttf"),
        (Path("/usr/share/fonts/truetype/dejavu"), "DejaVuSans.ttf", "DejaVuSans-Bold.ttf"),
        (Path("/usr/share/fonts/truetype/liberation2"), "LiberationSans-Regular.ttf", "LiberationSans-Bold.ttf"),
        (Path("/usr/share/fonts/liberation-sans-fonts"), "LiberationSans-Regular.ttf", "LiberationSans-Bold.ttf"),
        (Path("/System/Library/Fonts/Supplemental"), "Arial.ttf", "Arial Bold.ttf"),
    ]
    for folder, regular, bold in candidates:
        if all((folder / f).is_file() for f in (regular, bold)):
            pdfmetrics.registerFont(TTFont(REGULAR, str(folder / regular)))
            pdfmetrics.registerFont(TTFont(BOLD, str(folder / bold)))
            return
    raise ValueError("Pro sazbu PDF nainstaluj písmo DejaVu Sans včetně tučné varianty.")


def wrap(value, size, width=770):
    # Řetězce bez mezer (např. URL) také musí zůstat uvnitř snímku.
    line, used = "", 0
    for word in str(value).split():
        for char in (" " if line else "") + word:
            n = pdfmetrics.stringWidth(char, REGULAR, size)
            if used + n > width:
                pos = line.rfind(" ") if char != " " else -1
                if pos > 0:
                    yield line[:pos]
                    line = line[pos+1:]
                else:
                    yield line
                    line = ""
                used = pdfmetrics.stringWidth(line, REGULAR, size)
            if line or char != " ":
                used += n
                line += char
    if line:
        yield line


def pages(chapters):
    fonts()
    for chapter in chapters:
        rows, room = [], 414
        size = 40 if len(chapter["rows"]) == 1 and len(chapter["rows"][0][1]) < 145 else 29
        step = size + 8
        for label, content in chapter["rows"]:
            lines = list(wrap(content, size)) or ["—"]
            offset = 0
            while offset < len(lines):
                if room < step+46:
                    yield {**chapter, "rows": rows, "size": size}
                    rows, room = [], 414
                count = min((room-46)//step, len(lines)-offset)
                rows.append((label if not offset else label+" · pokračování", lines[offset:offset+count]))
                room -= count*step+46
                offset += count
        if rows:
            yield {**chapter, "rows": rows, "size": size}


def artwork(d, icon, accent):
    # Jediná kresba pro kapitolu, sestavená z navazujících uzlů a drah.
    cx, cy = 1042, 354

    def dot(x, y, r, color=None, edge=None, weight=1):
        d.add(Circle(cx+x, cy+y, r, fillColor=HexColor(color) if color else None,
                     strokeColor=HexColor(edge) if edge else None, strokeWidth=weight))

    def link(x, y, u, v, color=accent, width=4):
        path = Curve(strokeColor=HexColor(color), fillColor=None, strokeWidth=width)
        path.moveTo(cx+x, cy+y)
        path.curveTo(cx+(x+u)/2, cy+y, cx+(x+u)/2, cy+v, cx+u, cy+v)
        d.add(path)

    dot(0, 0, 173, "#0e2438", LINE)
    dot(0, 0, 135, None, LINE)
    for i in range(48):
        angle = pi*i/24
        dot(154*cos(angle), 154*sin(angle), 2.8 if i % 4 == 0 else 1.25, "#48718a")
    dot(0, 0, 105, "#102e43")
    if icon == "paths":
        for y, col in [(82, GOLD), (0, VIOLET), (-82, MINT)]:
            link(-87, 0, 76, y, col)
            dot(76, y, 14, BG, col, 4)
        dot(-87, 0, 19, accent)
    elif icon == "change":
        for sign, col in [(1, MINT), (-1, VIOLET)]:
            link(-95, sign*61, 95, -sign*61, col)
            dot(-95, sign*61, 11, col)
            dot(95, -sign*61, 15, BG, col, 4)
        dot(0, 0, 20, BG, GOLD, 3)
    elif icon == "ask":
        dot(0, 0, 82, BG, accent, 3)
        d.add(String(cx, cy-42, "?", fontName=BOLD, fontSize=126, textAnchor="middle", fillColor=HexColor(accent)))
        dot(105, 78, 13, MINT)
        dot(-112, -77, 9, VIOLET)
    elif icon == "finish":
        dot(0, 0, 85, BG, accent, 3)
        for x,y,u,v in [(-50, 0, -13, -35), (-13, -35, 57, 39)]:
            d.add(Line(cx+x, cy+y, cx+u, cy+v, strokeWidth=10, strokeColor=HexColor(accent)))
        dot(-13, -35, 5, accent)
    elif icon == "next":
        for i, col in enumerate([VIOLET, MINT, GOLD]):
            x = -76+i*53
            for sign in (-1,1):
                d.add(Line(cx+x, cy+sign*50, cx+x+45, cy, strokeColor=HexColor(col), strokeWidth=9))
    else:
        for i in range(6):
            a = pi*(i+.5)/3
            x, y = 116*cos(a), 116*sin(a)
            col = (MINT,VIOLET,GOLD)[i%3]
            link(0,0,x,y,col,3)
            dot(x,y,11,BG,col,4)
        dot(0,0,44,BG,accent,3)
        dot(0,0,26,accent)


def drawing(page, number, total, source):
    d = Drawing(W, H)
    accent = PALETTE[page["icon"]]
    d.add(Rect(0,0,W,H,fillColor=HexColor(BG),strokeColor=None))

    def text(x, y, value, size, color, face=REGULAR, limit=780):
        value = re.sub(r"[\x00-\x1f]", " ", value)
        length = pdfmetrics.stringWidth(value, face, size)
        d.add(String(x,y,value,fontName=face,fontSize=size*min(1,limit/max(1,length)),fillColor=HexColor(color)))

    d.add(Circle(74,658,8,fillColor=HexColor(accent),strokeColor=None))
    text(96,650,"Příběh nápadu",22,accent,BOLD)
    text(850,650,source,20,SOFT,limit=350)
    text(66,550,page["title"],55,INK,BOLD)
    artwork(d, page["icon"], accent)
    y = 478
    for label, lines in page["rows"]:
        text(69,y,label,20,accent,BOLD)
        for line in lines:
            y -= page["size"] + 8
            text(68,y,line,page["size"],INK)
        y -= 46
    d.add(Line(68,69,1058,69,strokeWidth=3,strokeColor=HexColor(LINE)))
    d.add(Line(68,69,68+990*number/total,69,strokeWidth=3,strokeColor=HexColor(accent)))
    text(1095,61,f"{number:02} / {total:02}",23,SOFT,BOLD)
    return d


def publish(chapters, source):
    """ReportLab sdílí registr písem mezi vlákny. Pracujeme vždy jen s jedním dokumentem."""
    with _LOCK:
        sheets = list(pages(chapters))
        if not sheets:
            raise ValueError("Chybí obsah příběhu.")
        output = BytesIO()
        pdf = Canvas(output, pagesize=(W,H), pageCompression=1, invariant=True)
        pdf.setTitle("Příběh nápadu")
        pdf.setAuthor("Brainstorming agent")
        frames = []
        for n, page in enumerate(sheets, 1):
            d = drawing(page,n,len(sheets),source)
            pdf.bookmarkPage(str(n))
            pdf.addOutlineEntry(page["title"], str(n))
            renderPDF.draw(d,pdf,0,0)
            pdf.showPage()
            svg = renderSVG.drawToString(d)
            svg = svg[svg.index("<svg "):].replace("font-family: StoryBold;", "font-weight:bold;font-family:'Segoe UI',sans-serif;")
            svg = svg.replace("font-family: StoryText;", "font-family:'Segoe UI',sans-serif;")
            frames.append({"title":page["title"], "svg":svg,
                           "description":"\n\n".join(label+" · "+" ".join(lines) for label,lines in page["rows"])})
        pdf.save()
        return frames, output.getvalue()
