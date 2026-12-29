# -*- coding: utf-8 -*-
"""Code 128 barcodes drawn as lines, so that printing needs no picture library on the server."""
import base64

# Widths of bar, gap, bar, gap, bar, gap for each of the 107 signs of the standard.
SIGNS = (
    "212222 222122 222221 121223 121322 131222 122213 122312 132212 221213 221312 231212 112232 122132 122231 113222 123122 123221 "
    "223211 221132 221231 213212 223112 312131 311222 321122 321221 312212 322112 322211 212123 212321 232121 111323 131123 131321 "
    "112313 132113 132311 211313 231113 231311 112133 112331 132131 113123 113321 133121 313121 211331 231131 213113 213311 213131 "
    "311123 311321 331121 312113 312311 332111 314111 221411 431111 111224 111422 121124 121421 141122 141221 112214 112412 122114 "
    "122411 142112 142211 241211 221114 413111 241112 134111 111242 121142 121241 114212 124112 124211 411212 421112 421211 212141 "
    "214121 412121 111143 111341 131141 114113 114311 411113 411311 113141 114131 311141 411131 211412 211214 211232 2331112 "
).split()
START, STOP = 104, 106


def signs(text):
    """The numbers of the signs in set B: start, text, check digit, stop."""
    codes = [ord(char) - 32 for char in text]
    if not text or any(code < 0 or code > 94 for code in codes):
        raise ValueError("Only plain letters, digits and signs fit on a barcode.")
    check = (START + sum((i + 1) * code for i, code in enumerate(codes))) % 103
    return [START, *codes, check, STOP]


def picture(text):
    """Address of an image with the barcode, ready for ``src``. It can be stretched to any size.
    Empty when the number can't be a barcode: the paper is printed without it."""
    try:
        codes = signs(text)
    except ValueError:
        return ""
    x, bars = 10, []  # ten empty steps on both sides, as the standard asks
    for code in codes:
        for i, width in enumerate(map(int, SIGNS[code])):
            if i % 2 == 0:
                bars.append('<rect x="%d" y="0" width="%d" height="50"/>' % (x, width))
            x += width
    svg = '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="50" viewBox="0 0 %d 50" preserveAspectRatio="none" shape-rendering="crispEdges">%s</svg>' % (x + 10, x + 10, "".join(bars))
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()
