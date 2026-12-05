"""Turn ABCC-black2.png into a 'branded into the panel' logo.

Every source tone is remapped to a shade close to the panel color, then stored
as a black (darker) or white (lighter) overlay with alpha — so pixels that map
to the panel's own shade are fully transparent and no background box exists.
"""
import sys
import numpy as np
from PySide6.QtGui import QImage

src, dst = sys.argv[1], sys.argv[2]
PANEL = np.array([38, 44, 45], np.float32)      # tab panel color (#262c2d)
LP = PANEL.mean()

img = QImage(src).convertToFormat(QImage.Format.Format_RGBA8888)
w, h = img.width(), img.height()
a = np.frombuffer(img.constBits(), np.uint8).reshape(h, img.bytesPerLine())[:, : w * 4].reshape(h, w, 4)
lum = a[..., :3].astype(np.float32).mean(axis=2)

# source luminance  →  output luminance
#   outlines (0)      → noticeably darker than the panel (the "burn")
#   bg / fills (36-50)→ exactly the panel   (transparent)
#   gray accents (120)→ slightly lighter
#   light bands (185) → a bit lighter
#   white text (250)  → lightest, still muted
src_pts = [0,   12,  36,  50,  120,  185,  255]
out_pts = [20,  24,  LP,  LP,  54,   61,   70]
out = np.interp(lum, src_pts, out_pts).astype(np.float32)

rgba = np.zeros((h, w, 4), np.float32)
darker = out < LP
lighter = ~darker
# black overlay:  panel*(1-α) = out*(panel/LP)  →  α = 1 - out/LP
rgba[darker, 3] = 1 - out[darker] / LP
# white overlay:  panel + α(255-panel) = out   →  α = (out-LP)/(255-LP)
rgba[lighter, :3] = 255
rgba[lighter, 3] = (out[lighter] - LP) / (255 - LP)
rgba[..., 3] = np.where(rgba[..., 3] < 0.012, 0, rgba[..., 3])   # kill bg noise

res = (rgba * [1, 1, 1, 255]).clip(0, 255).astype(np.uint8)
q = QImage(res.data, w, h, w * 4, QImage.Format.Format_RGBA8888)
assert q.save(dst)
print(f"transparent: {(res[...,3]==0).mean():.1%}")
