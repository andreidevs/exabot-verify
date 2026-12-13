"""真实可解码的 Code 39 条码渲染（PIL）。

为什么不用随机黑白竖条：学生证上的条码印的是学号，扫码枪一扫就该读出来。
随机竖条看上去像条码，但扫不出东西——这是最容易被一眼看穿的破绽之一。

Code 39 的字符表是 9 元素（5 空 4 条），每字符固定 3 个宽元素，
实现短、容错高，学生证/员工证上是常见码制。
"""
from __future__ import annotations

from PIL import Image, ImageDraw

# 9 元素 '1'=宽 '0'=窄，顺序为 条-空-条-空-条-空-条-空-条
_CODE39 = {
    "0": "000110100", "1": "100100001", "2": "001100001", "3": "101100000",
    "4": "000110001", "5": "100110000", "6": "001110000", "7": "000100101",
    "8": "100100100", "9": "001100100", "A": "100001001", "B": "001001001",
    "C": "101001000", "D": "000011001", "E": "100011000", "F": "001011000",
    "G": "000001101", "H": "100001100", "I": "001001100", "J": "000011100",
    "K": "100000011", "L": "001000011", "M": "101000010", "N": "000010011",
    "O": "100010010", "P": "001010010", "Q": "000000111", "R": "100000110",
    "S": "001000110", "T": "000010110", "U": "110000001", "V": "011000001",
    "W": "111000000", "X": "010010001", "Y": "110010000", "Z": "011010000",
    "-": "010000101", ".": "110000100", " ": "011000100", "$": "010101000",
    "/": "010100010", "+": "010001010", "%": "000101010", "*": "010010100",
}

START_STOP = "*"


def encode_code39(data: str) -> str:
    """把明文转成 '1010110...' 位串（1=黑）。非法字符直接抛错，不静默替换。"""
    text = (START_STOP + data.upper() + START_STOP)
    out = []
    for ch in text:
        pat = _CODE39.get(ch)
        if pat is None:
            raise ValueError(f"Code39 无法编码字符: {ch!r}")
        for i, w in enumerate(pat):
            width = 3 if w == "1" else 1
            # 偶数下标是条(黑)，奇数下标是空(白)
            out.append(("1" if i % 2 == 0 else "0") * width)
        out.append("0")  # 字符间 1 模块窄空
    return "".join(out)


def code39_image(data: str, *, module: int = 2, height: int = 46,
                 quiet: int = 10, bar=(17, 17, 17), bg=(255, 255, 255)) -> Image.Image:
    """渲染成 PIL 图（RGB）。module=单个窄元素宽度(px)，quiet=左右静区(模块数)。"""
    bits = encode_code39(data)
    width = (quiet * 2 + len(bits)) * module
    img = Image.new("RGB", (width, height), bg)
    d = ImageDraw.Draw(img)
    x = quiet * module
    run_char = bits[0]
    run = 0
    for bit in bits:
        if bit == run_char:
            run += 1
            continue
        if run_char == "1":
            d.rectangle([x, 0, x + run * module - 1, height - 1], fill=bar)
        x += run * module
        run_char, run = bit, 1
    if run_char == "1":
        d.rectangle([x, 0, x + run * module - 1, height - 1], fill=bar)
    return img


def decode_code39(img: Image.Image) -> str:
    """把渲染结果反解回明文——用于自检，证明条码真的能扫。"""
    import numpy as np

    a = np.asarray(img.convert("L"))
    col = (a < 128).mean(axis=0) > 0.5          # 每一列是不是黑
    # 去掉左右静区
    idx = np.flatnonzero(col)
    if idx.size == 0:
        return ""
    col = col[idx[0]: idx[-1] + 1]
    runs, cur, n = [], col[0], 0
    for v in col:
        if v == cur:
            n += 1
        else:
            runs.append((bool(cur), n))
            cur, n = v, 1
    runs.append((bool(cur), n))
    # 每个字符 = 9 元素 + 1 元素间隔
    unit = min(r for _, r in runs if r > 0)
    widths = [(1 if r < unit * 2 else 3) for _, r in runs]
    chars, buf = [], widths
    i = 0
    while i + 9 <= len(buf):
        pat = "".join("1" if w == 3 else "0" for w in buf[i:i + 9])
        ch = next((k for k, v in _CODE39.items() if v == pat), None)
        if ch is None:
            break
        chars.append(ch)
        i += 10  # 9 元素 + 1 间隔
    text = "".join(chars)
    if text.startswith(START_STOP) and text.endswith(START_STOP):
        text = text[1:-1]
    return text


if __name__ == "__main__":
    for sample in ("A12345678", "A20000010"):
        im = code39_image(sample)
        got = decode_code39(im)
        print(f"{sample} -> render {im.size} -> decode {got!r}  {'OK' if got == sample else 'FAIL'}")
