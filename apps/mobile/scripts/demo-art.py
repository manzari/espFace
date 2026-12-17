# Draws the pictures of the demo greenhouse (lib/features/demo): assets/demo/plan.png and the camera frames
# cam_<pan><tilt>_<phase>.jpg. Our own artwork, drawn from shapes; run it through scripts/demo-art.sh.
import math
import sys

from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = sys.argv[1]
S = 3  # supersampling
W, H = 640, 400
VP = (320, 180)


def px(v):
    return tuple(int(round(c * S)) for c in v)


def poly(d, pts, fill, outline=None, width=1):
    d.polygon([px(p) for p in pts], fill=fill)
    if outline:
        d.line([px(p) for p in pts + [pts[0]]], fill=outline, width=width * S, joint="curve")


def line(d, a, b, fill, width=1.0):
    d.line([px(a), px(b)], fill=fill, width=max(1, int(round(width * S))))


def ellipse(d, c, rx, ry, fill, outline=None):
    d.ellipse([px((c[0] - rx, c[1] - ry)), px((c[0] + rx, c[1] + ry))], fill=fill, outline=outline, width=S)


def lerp(a, b, t):
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def depth(t):
    # Perspective spacing: equal steps on the ground get closer together towards the back.
    return 1 - 1 / (1 + 2.2 * t) * (1 - t) - t * 0


def scene(phase):
    img = Image.new("RGB", (W * S, H * S), "#bfe0f2")
    d = ImageDraw.Draw(img)
    for y in range(H * S):
        t = y / (H * S)
        d.line([(0, y), (W * S, y)], fill=(int(150 + 80 * t), int(200 + 40 * t), int(238 + 10 * t)))
    # Hills and trees seen through the glass.
    poly(d, [(0, 250), (80, 215), (180, 232), (300, 205), (430, 228), (540, 210), (640, 240), (640, 400), (0, 400)], "#9cc79a")
    for x, r in ((40, 30), (120, 22), (520, 26), (600, 34), (470, 18)):
        ellipse(d, (x, 222), r, r * 1.2, "#7fb27c")

    back = [(220, 110), (420, 110), (420, 250), (220, 250)]
    frame, bar = "#f3f5f4", "#dfe5e3"
    # Roof: ridge towards the viewer, rafters from both eaves.
    ridge_b, ridge_f = (320, 62), (320, -260)
    eave_l = ((220, 110), (-120, -60))
    eave_r = ((420, 110), (760, -60))
    for i in range(1, 9):
        t = depth(i / 9)
        r = lerp(ridge_b, ridge_f, t)
        line(d, lerp(*eave_l, t), r, bar, 1 + 2.5 * t)
        line(d, lerp(*eave_r, t), r, bar, 1 + 2.5 * t)
    line(d, ridge_b, ridge_f, frame, 4)
    line(d, *eave_l, frame, 4)
    line(d, *eave_r, frame, 4)
    # Side walls.
    for side in (-1, 1):
        bx = 220 if side < 0 else 420
        fx = -120 if side < 0 else 760
        top, bot = ((bx, 110), (fx, -60)), ((bx, 250), (fx, 485))
        for i in range(0, 9):
            t = depth(i / 9)
            line(d, lerp(*top, t), lerp(*bot, t), bar, 1.2 + 3 * t)
        line(d, lerp(top[0], bot[0], 0.55), lerp(top[1], bot[1], 0.55), bar, 2)
    # Back wall with gable, door and a fan.
    poly(d, [(220, 110), (320, 62), (420, 110)], None, frame, 3)
    poly(d, back, None, frame, 3)
    for x in (253, 287, 353, 387):
        line(d, (x, 110), (x, 250), bar, 1.5)
    line(d, (220, 180), (290, 180), bar, 1.5)
    line(d, (350, 180), (420, 180), bar, 1.5)
    poly(d, [(290, 150), (350, 150), (350, 250), (290, 250)], "#dbe9e4", "#8a9a96", 2)
    line(d, (320, 150), (320, 250), "#8a9a96", 1.5)
    ellipse(d, (343, 204), 2, 2, "#5c6b68")
    ellipse(d, (320, 92), 15, 15, "#eef1f0", "#8a9a96")
    for k in range(3):
        a = math.radians(k * 120 + (40 if phase else 0))
        poly(d, [(320, 92), (320 + 13 * math.cos(a - 0.35), 92 + 13 * math.sin(a - 0.35)), (320 + 13 * math.cos(a + 0.35), 92 + 13 * math.sin(a + 0.35))], "#7c8a87")
    ellipse(d, (320, 92), 3, 3, "#4d5a57")
    # Control box with a status light.
    poly(d, [(366, 196), (384, 196), (384, 222), (366, 222)], "#f7f7f5", "#8a9a96", 1)
    ellipse(d, (375, 204), 2.5, 2.5, "#3ad15c" if phase else "#1f7a35")
    line(d, (370, 214), (380, 214), "#8a9a96", 1)

    # Floor: gravel, a paved path and two raised beds.
    poly(d, [(-120, 485), (220, 250), (420, 250), (760, 485)], "#b9b2a4")
    poly(d, [(236, 400), (404, 400), (338, 250), (302, 250)], "#d4d0c8")
    for i in range(1, 10):
        t = depth(i / 10)
        line(d, lerp((302, 250), (236, 400), 1 - t), lerp((338, 250), (404, 400), 1 - t), "#bdb8ae", 1)
    beds = {
        -1: [(-60, 430), (214, 430), (296, 252), (226, 252)],
        1: [(700, 430), (426, 430), (344, 252), (414, 252)],
    }
    for side, b in beds.items():
        poly(d, b, "#6b4a33", "#8b6a45", 3)
        inner = [lerp(b[0], b[3], 0.02), lerp(b[1], b[2], 0.02), lerp(b[1], b[2], 0.985), lerp(b[0], b[3], 0.985)]
        poly(d, inner, "#5a3d2a")

    def tomato(c, s):
        x, y = c
        line(d, (x, y), (x, y - 150 * s), "#b99b6b", 2 * s + 0.6)
        for j in range(6):
            yy = y - (18 + 22 * j) * s
            w = (30 - 3 * j) * s
            ellipse(d, (x - 9 * s * (1 if j % 2 else -1), yy), w, 13 * s, "#3f8f3f" if j % 2 else "#4da24a")
        for j, (ox, oy) in enumerate(((-12, 40), (10, 62), (-6, 88), (14, 30), (4, 110))):
            ellipse(d, (x + ox * s, y - oy * s), 6.5 * s, 6.5 * s, "#d8402f" if j % 3 else "#e8862f")

    def lettuce(c, s):
        x, y = c
        ellipse(d, (x, y - 6 * s), 26 * s, 11 * s, "#7cc46a")
        ellipse(d, (x, y - 9 * s), 18 * s, 8 * s, "#9ad983")
        ellipse(d, (x, y - 11 * s), 9 * s, 4.5 * s, "#c2ecb0")

    def basil(c, s):
        x, y = c
        for ox, oy, r in ((-10, 14, 12), (9, 16, 13), (0, 28, 13), (-8, 38, 9), (8, 40, 9)):
            ellipse(d, (x + ox * s, y - oy * s), r * s, r * 0.8 * s, "#2f7d4a")
        ellipse(d, (x, y - 30 * s), 6 * s, 5 * s, "#46a063")

    n = 9
    for i in range(n):
        t = (i / (n - 1)) ** 1.5
        s = 0.3 + 0.9 * t
        tomato(lerp((261, 256), (60, 425), t), s)
        right_a = lerp((372, 256), (505, 425), t)
        right_b = lerp((394, 256), (620, 425), t)
        (basil if i % 2 else lettuce)(right_b, s)
        (lettuce if i % 2 else basil)(right_a, s)

    # Grow lamps on a rail under the ridge.
    for i in (2, 5):
        t = depth(i / 9)
        c = lerp((320, 80), (320, -120), t)
        w = 22 + 60 * t
        poly(d, [(c[0] - w, c[1] + 16), (c[0] + w, c[1] + 16), (c[0] + w * 0.9, c[1] + 22 + 6 * t), (c[0] - w * 0.9, c[1] + 22 + 6 * t)], "#3b3f45")
        line(d, (c[0] - w * 0.85, c[1] + 24 + 6 * t), (c[0] + w * 0.85, c[1] + 24 + 6 * t), "#e58cf0", 2 + 2 * t)
    return img.resize((W, H), Image.LANCZOS)


def frames():
    font = ImageFont.load_default(11)
    for phase, name in ((0, "a"), (1, "b")):
        full = scene(phase)
        for pan in range(3):
            for tilt in range(3):
                f = full.crop((pan * 160, tilt * 80, pan * 160 + 320, tilt * 80 + 240)).filter(ImageFilter.GaussianBlur(0.4))
                d = ImageDraw.Draw(f)
                for off, col in (((1, 1), "#00000099"), ((0, 0), "#ffffff")):
                    d.text((8 + off[0], 6 + off[1]), "CAM 1  DEMO", font=font, fill=col)
                if not phase:
                    d.ellipse([300, 8, 309, 17], fill="#e0342b")
                f.save(f"{OUT}/cam_{pan}{tilt}_{name}.jpg", quality=62, optimize=True, subsampling=2)


def plan():
    s = 2
    img = Image.new("RGB", (640 * s, 360 * s), "#f3f1ea")
    d = ImageDraw.Draw(img)
    big, small = ImageFont.load_default(15 * s), ImageFont.load_default(11 * s)

    def rect(box, fill, outline=None, width=2, radius=6):
        d.rounded_rectangle([c * s for c in box], radius=radius * s, fill=fill, outline=outline, width=width * s)

    def text(xy, t, font=small, fill="#3c4a44", anchor="mm"):
        d.text((xy[0] * s, xy[1] * s), t, font=font, fill=fill, anchor=anchor)

    rect((40, 40, 500, 320), "#e3efe8", "#7d9288", 3, 10)
    rect((240, 52, 300, 308), "#d6d2c8", None, 0, 2)
    text((270, 180), "path", fill="#6c6a63")
    beds = (("A", "Tomatoes", (58, 58, 226, 170), "#7bbf73"), ("B", "Cucumbers", (58, 190, 226, 302), "#8fcb7a"),
            ("C", "Basil", (314, 58, 482, 170), "#5fae7a"), ("D", "Lettuce", (314, 190, 482, 302), "#a6d98c"))
    for letter, crop, box, col in beds:
        rect(box, "#6b4a33", None, 0, 6)
        rect((box[0] + 6, box[1] + 6, box[2] - 6, box[3] - 6), col, None, 0, 4)
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        text((cx, cy - 10), letter, big, "#1f3a2a")
        text((cx, cy + 12), crop, small, "#1f3a2a")
    rect((246, 314, 294, 326), "#7d9288", None, 0, 2)
    text((270, 340), "door")
    d.ellipse([c * s for c in (540, 70, 610, 140)], fill="#9cc6ea", outline="#5a8fbf", width=3 * s)
    text((575, 105), "tank", fill="#274a6b")
    d.line([c * s for c in (540, 110, 500, 110)], fill="#5a8fbf", width=3 * s)
    d.polygon([c * s for c in (270, 300, 236, 244, 304, 244)], fill="#f2c94c")
    d.ellipse([c * s for c in (262, 292, 278, 308)], fill="#3b3f45")
    text((575, 250), "N", big)
    d.line([c * s for c in (575, 236, 575, 196)], fill="#3c4a44", width=3 * s)
    d.polygon([c * s for c in (575, 186, 567, 202, 583, 202)], fill="#3c4a44")
    img.resize((640, 360), Image.LANCZOS).save(f"{OUT}/plan.png", optimize=True)


frames()
plan()
