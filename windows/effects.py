"""Turns a phone frame into what people in the meeting see."""
import os

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

WIDTH, HEIGHT = 1280, 720
FONTS = os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Fonts")


def font(text, size, bold=False):
    if any("\u0900" <= c <= "\u097f" for c in text):
        names = ["Nirmala.ttc", "Nirmala.ttf"]
    else:
        names = ["segoeuib.ttf" if bold else "segoeui.ttf"]
    for name in names:
        try:
            return ImageFont.truetype(os.path.join(FONTS, name), size)
        except OSError:
            pass
    return ImageFont.load_default(size)


class Studio:
    def __init__(self):
        self.faces = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        self.box = np.array([0.0, 0.0, WIDTH, HEIGHT])  # current auto-framing crop
        self.target = self.box.copy()
        self.count = 0
        self._cards = {}

    def process(self, frame, settings):
        """frame: RGB PIL image from the phone. Returns a 720x1280x3 RGB array."""
        if settings["brb"]:
            return self.be_right_back(settings)
        image = self.fit(np.asarray(frame))
        if settings["framing"]:
            image = self.auto_frame(image)
        if settings["touch"]:
            smooth = cv2.bilateralFilter(cv2.resize(image, (640, 360)), 7, 35, 7)
            image = cv2.addWeighted(cv2.resize(smooth, (WIDTH, HEIGHT)), 0.7, image, 0.3, 0)
        if settings["light"] != 50:
            gamma = 2 ** ((50 - settings["light"]) / 50)  # above 50 brightens
            table = (np.linspace(0, 1, 256) ** gamma * 255).astype(np.uint8)
            image = cv2.LUT(image, table)
        if settings["mirror"]:
            image = cv2.flip(image, 1)
        if settings["overlay"] and (settings["name"] or settings["role"] or settings["extra"]):
            image = self.add_overlay(image, settings)
        return np.ascontiguousarray(image)

    def fit(self, array):
        height, width = array.shape[:2]
        scale = min(WIDTH / width, HEIGHT / height)
        size = (max(1, round(width * scale)), max(1, round(height * scale)))
        canvas = np.zeros((HEIGHT, WIDTH, 3), np.uint8)
        x, y = (WIDTH - size[0]) // 2, (HEIGHT - size[1]) // 2
        canvas[y:y + size[1], x:x + size[0]] = cv2.resize(array, size)
        return canvas

    def auto_frame(self, image):
        self.count += 1
        if self.count % 6 == 1:
            small = cv2.cvtColor(cv2.resize(image, (320, 180)), cv2.COLOR_RGB2GRAY)
            found = self.faces.detectMultiScale(small, 1.15, 5, minSize=(24, 24))
            self.target = np.array([0.0, 0.0, WIDTH, HEIGHT])
            if len(found):
                x, y, w, h = max(found, key=lambda f: f[2] * f[3]) * 4
                height = float(np.clip(h * 3.0, HEIGHT / 1.8, HEIGHT))
                width = height * WIDTH / HEIGHT
                left = float(np.clip(x + w / 2 - width / 2, 0, WIDTH - width))
                top = float(np.clip(y + h / 2 - height * 0.42, 0, HEIGHT - height))
                self.target = np.array([left, top, width, height])
        self.box += (self.target - self.box) * 0.08  # glide, do not jump
        x, y, w, h = self.box.round().astype(int)
        return cv2.resize(image[y:y + h, x:x + w], (WIDTH, HEIGHT))

    def add_overlay(self, image, settings):
        key = ("overlay", settings["name"], settings["role"], settings["extra"])
        if key not in self._cards:
            rows = [(settings["name"], 36, True), (settings["role"], 24, False), (settings["extra"], 24, True)]
            rows = [(t, s, font(t, s, b)) for t, s, b in rows if t]
            width = int(max(f.getlength(t) for t, _, f in rows)) + 48
            height = sum(s + 10 for _, s, _ in rows) + 28
            card = Image.new("RGBA", (min(width, WIDTH - 64), height), (0, 0, 0, 0))
            draw = ImageDraw.Draw(card)
            draw.rounded_rectangle([0, 0, card.width - 1, height - 1], 20, fill="#FF9933")
            top = 12
            for text, size, face in rows:
                draw.text((24, top), text, font=face, fill="#14112A")
                top += size + 10
            self._cards = {key: np.asarray(card)}
        card = self._cards[key]
        height, width = card.shape[:2]
        image = image.copy()
        area = image[HEIGHT - height - 32:HEIGHT - 32, 32:32 + width]
        alpha = card[:, :, 3:] / 255.0
        area[:] = (card[:, :, :3] * alpha + area * (1 - alpha)).astype(np.uint8)
        return image

    def be_right_back(self, settings):
        card = Image.new("RGB", (WIDTH, HEIGHT), "#14112A")
        draw = ImageDraw.Draw(card)
        rows = [("Be right back", 88, True, "#FFB454", 300), (settings["name"], 40, False, "#F2F5F8", 410),
                (settings["extra"], 30, False, "#A6B1BD", 470)]
        for text, size, bold, color, y in rows:
            if text:
                draw.text((WIDTH // 2, y), text, font=font(text, size, bold), fill=color, anchor="mm")
        return np.asarray(card)

    def message(self, text):
        card = Image.new("RGB", (WIDTH, HEIGHT), "#14112A")
        ImageDraw.Draw(card).text((WIDTH // 2, HEIGHT // 2), text, font=font(text, 56, True), fill="#FFB454", anchor="mm")
        return np.asarray(card)
