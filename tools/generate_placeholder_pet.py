"""生成七种几何占位动画，供临时开发或恢复占位素材使用。

只是开发占位：纯几何图形、每组 4 帧，不在这里投入美术成本。
正式素材接入后本脚本默认拒绝覆盖；只有明确传入 --force 才会重写。

运行：.venv/Scripts/python.exe tools/generate_placeholder_pet.py --force
"""

from __future__ import annotations

import json
import math
import shutil
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
ASSET_DIR = ROOT / "assets" / "pet" / "default"
SIZE = 160
OUTLINE = (52, 52, 68, 255)
EYE = (38, 38, 52, 255)
WHITE = (255, 255, 255, 255)

# 状态名: (中文名, 主色, 强调色, fps)
STATE_STYLE: dict[str, tuple[str, tuple[int, ...], tuple[int, ...], int]] = {
    "idle": ("待机", (103, 176, 230, 255), (65, 127, 190, 255), 5),
    "walk": ("走动", (116, 196, 135, 255), (64, 145, 98, 255), 8),
    "sleep": ("睡觉", (151, 137, 215, 255), (100, 86, 163, 255), 3),
    "think": ("思考", (86, 190, 190, 255), (40, 137, 137, 255), 4),
    "work": ("工作", (235, 168, 78, 255), (177, 111, 37, 255), 6),
    "happy": ("开心", (250, 203, 86, 255), (214, 142, 44, 255), 8),
    "confused": ("困惑", (240, 142, 149, 255), (187, 88, 103, 255), 5),
}


def _body(draw: ImageDraw.ImageDraw, color: tuple[int, ...], box: list[int], radius: int | None = None) -> None:
    expanded = [box[0] - 4, box[1] - 4, box[2] + 4, box[3] + 4]
    if radius is None:
        draw.ellipse(expanded, fill=OUTLINE)
        draw.ellipse(box, fill=color)
    else:
        draw.rounded_rectangle(expanded, radius=radius + 4, fill=OUTLINE)
        draw.rounded_rectangle(box, radius=radius, fill=color)


def draw_frame(state: str, frame: int) -> Image.Image:
    """一帧只用一个主体、眼睛和该状态的一两个几何提示。"""

    _, color, accent, _ = STATE_STYLE[state]
    phase = frame / 4.0 * math.tau
    image = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    bob = round(math.sin(phase) * 3)
    x0, y0, x1, y1 = 46, 48 + bob, 114, 116 + bob
    eyes_y = 78 + bob
    mouth_y = 94 + bob

    if state == "sleep":
        x0, y0, x1, y1 = 38, 86, 122, 122
        _body(draw, color, [x0, y0, x1, y1], radius=18)
        for ex in (65, 95):
            draw.arc([ex - 7, y0 + 13, ex + 7, y0 + 25], 200, 340, fill=EYE, width=4)
        for index in range(3):
            size = 12 - index * 2
            zx = 98 + index * 16 + frame * 2
            zy = 48 - ((frame + index) % 4) * 6
            draw.line([(zx, zy), (zx + size, zy), (zx, zy + size), (zx + size, zy + size)], fill=accent, width=3)
        return image

    if state == "walk":
        dx = round(math.sin(phase) * 9)
        x0, x1 = x0 + dx, x1 + dx
        foot = round(math.sin(phase) * 6)
        draw.ellipse([58 + dx - foot, 115, 77 + dx - foot, 130], fill=accent)
        draw.ellipse([85 + dx + foot, 115, 104 + dx + foot, 130], fill=accent)
        _body(draw, color, [46 + dx, y0, 114 + dx, y1])
        for ex in (72 + dx, 98 + dx):
            draw.ellipse([ex - 5, eyes_y - 7, ex + 5, eyes_y + 7], fill=EYE)
        draw.arc([70 + dx, mouth_y - 2, 90 + dx, mouth_y + 12], 15, 165, fill=EYE, width=3)
        return image

    if state == "work":
        squash = [0, -2, -4, -2][frame]
        _body(draw, color, [x0, y0 - squash, x1, y1 - squash], radius=20)
        for ex in (66, 94):
            draw.line([(ex - 5, eyes_y - 1), (ex + 5, eyes_y - 1)], fill=EYE, width=5)
        draw.line([(74, mouth_y), (86, mouth_y)], fill=EYE, width=3)
        widths = (22, 38, 54, 70)
        draw.rounded_rectangle([25, 136, 135, 146], radius=5, fill=(255, 246, 228, 255), outline=accent, width=2)
        draw.rounded_rectangle([28, 139, 28 + widths[frame], 143], radius=2, fill=accent)
        return image

    if state == "happy":
        bounce = [0, -6, -10, -5][frame]
        _body(draw, color, [x0, y0 + bounce, x1, y1 + bounce])
        for ex in (67, 93):
            draw.arc([ex - 7, eyes_y - 9 + bounce, ex + 7, eyes_y + 3 + bounce], 190, 350, fill=EYE, width=4)
        draw.arc([67, mouth_y - 6 + bounce, 93, mouth_y + 12 + bounce], 15, 165, fill=EYE, width=4)
        for ex in (54, 106):
            draw.ellipse([ex - 6, eyes_y + 11 + bounce, ex + 6, eyes_y + 19 + bounce], fill=(255, 137, 128, 190))
        return image

    if state == "confused":
        tilt = [0, -1, 0, 1][frame]
        _body(draw, color, [x0 + tilt, y0, x1 + tilt, y1])
        draw.ellipse([61 + tilt, eyes_y - 5, 71 + tilt, eyes_y + 5], fill=EYE)
        draw.ellipse([89 + tilt, eyes_y - 5, 99 + tilt, eyes_y + 5], fill=EYE)
        draw.line([(85 + tilt, eyes_y - 13), (100 + tilt, eyes_y - 17)], fill=EYE, width=3)
        draw.line([(73 + tilt, mouth_y + 3), (83 + tilt, mouth_y - 1), (93 + tilt, mouth_y + 3)], fill=EYE, width=3, joint="curve")
        # 右上角的几何问号：弧线 + 短竖线 + 圆点。
        draw.arc([111, 24, 140, 52], 180, 70, fill=accent, width=5)
        draw.line([(132, 44), (127, 55), (123, 60)], fill=accent, width=5, joint="curve")
        draw.ellipse([118, 65, 126, 73], fill=accent)
        return image

    if state == "think":
        _body(draw, color, [x0, y0, x1, y1])
        for ex in (66, 94):
            draw.ellipse([ex - 5, eyes_y - 8, ex + 5, eyes_y + 4], fill=WHITE)
            draw.ellipse([ex - 1, eyes_y - 8, ex + 4, eyes_y - 2], fill=EYE)
        draw.ellipse([75, mouth_y, 85, mouth_y + 6], fill=EYE)
        for index in range(3):
            radius = 3 + ((frame + index) % 3) * 2
            cx, cy = 118 + index * 11, 50 - index * 10
            draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=accent, outline=OUTLINE, width=2)
        return image

    # idle：轻轻上下呼吸，并在后半周期闭眼。
    _body(draw, color, [x0, y0, x1, y1])
    for ex in (66, 94):
        if frame >= 2:
            draw.arc([ex - 7, eyes_y - 6, ex + 7, eyes_y + 6], 15, 165, fill=EYE, width=4)
        else:
            draw.ellipse([ex - 5, eyes_y - 7, ex + 5, eyes_y + 7], fill=EYE)
    draw.arc([72, mouth_y - 2, 88, mouth_y + 10], 20, 160, fill=EYE, width=3)
    return image


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if (ASSET_DIR / "manifest.json").exists() and "--force" not in arguments:
        print("检测到已有动画素材，已拒绝覆盖。")
        print("如确实要换回几何占位图，请先备份正式素材，再运行：")
        print("  .venv/Scripts/python.exe tools/generate_placeholder_pet.py --force")
        return 1
    if arguments not in ([], ["--force"]):
        print("用法：tools/generate_placeholder_pet.py [--force]")
        return 2
    states: dict[str, dict[str, object]] = {}
    for state, (_, _, _, fps) in STATE_STYLE.items():
        directory = ASSET_DIR / state
        if directory.exists():
            shutil.rmtree(directory)
        directory.mkdir(parents=True)
        rel_paths: list[str] = []
        for index in range(4):
            relative = f"{state}/frame_{index:02d}.png"
            draw_frame(state, index).save(ASSET_DIR / relative, format="PNG", optimize=True)
            rel_paths.append(relative)
        states[state] = {"frames": rel_paths, "fps": fps, "loop": True}

    manifest = {
        "version": 1,
        "name": "default-placeholder",
        "display_name": "几何占位宠物（可替换）",
        "canvas": {"width": SIZE, "height": SIZE},
        "anchor": {"x": 80, "y": 152},
        "states": states,
    }
    (ASSET_DIR / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"已生成 {len(states)} 个状态、{len(states) * 4} 帧几何占位 PNG，并更新 manifest.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
