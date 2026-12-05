"""Remove the leftover speech-bubble tail from the 'no' ring (lower-left)."""
import sys, math
import numpy as np
from PySide6.QtGui import QImage

src, dst = sys.argv[1], sys.argv[2]
img = QImage(src).convertToFormat(QImage.Format.Format_RGBA8888)
w, h = img.width(), img.height()
a = np.frombuffer(img.constBits(), np.uint8).reshape(h, img.bytesPerLine())[:, : w * 4].reshape(h, w, 4).copy()
lum = a[..., :3].astype(np.float32).mean(axis=2)

CX, CY = 632.5, 426.0          # ring center (robust fit)

def ray_edges(ang):
    """Radii along one ray: ring inner edge, ring outer edge, outline outer edge."""
    c, s = math.cos(math.radians(ang)), -math.sin(math.radians(ang))
    st, out = 0, {}
    for r in np.arange(160, 300, 0.25):
        v = lum[int(round(CY + r*s)), int(round(CX + r*c))]
        if st == 0 and v < 25: st = 1                                   # inner outline
        elif st == 1 and 95 < v < 145: st, out['gi'] = 2, r             # gray ring starts
        elif st == 2 and v < 25: st, out['go'] = 3, r                   # outer outline starts
        elif st == 3 and v > 28: out['oo'] = r; return out              # background
    return None

# Sample clean arcs on both sides of the tail and interpolate radii across it.
side_a = [(ang, ray_edges(ang)) for ang in np.arange(185, 203, 1.0)]
side_b = [(ang, ray_edges(ang)) for ang in np.arange(252, 270, 1.0)]
pts = [(ang, e) for ang, e in side_a + side_b if e]
angs = np.array([p[0] for p in pts])
radii = {k: np.array([p[1][k] for p in pts]) for k in ('gi', 'go', 'oo')}
# Smooth fit of each radius as a quadratic in angle (follows the local curvature).
coef = {k: np.polyfit(angs, v, 2) for k, v in radii.items()}
for k, v in radii.items():
    print(k, 'range', v.min().round(1), v.max().round(1), 'fit resid sd', (v - np.polyval(coef[k], angs)).std().round(2))

ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
dx, dy = xs - CX, ys - CY
r = np.hypot(dx, dy)
ang = (np.degrees(np.arctan2(-dy, dx)) + 360) % 360
LO, HI = 200.0, 255.0                       # tail sector
sector = (ang >= LO) & (ang <= HI) & (r < 320)

gi = np.polyval(coef['gi'], ang); go = np.polyval(coef['go'], ang); oo = np.polyval(coef['oo'], ang)

def sample(mask):
    return a[mask][:, :3].astype(np.float32).mean(axis=0)
BG    = sample((r > 300) & (r < 320) & (ang > 160) & (ang < 180) & (lum > 30) & (lum < 50))
GRAY  = sample((ang > 185) & (ang < 200) & (r > 205) & (r < 225) & (lum > 95) & (lum < 145))
BLACK = sample((ang > 185) & (ang < 200) & (r > 160) & (r < 300) & (lum < 15))
print('colors bg', BG.round(), 'gray', GRAY.round(), 'black', BLACK.round())

def cov(edge):              # coverage of "r < edge", anti-aliased over 1px
    return np.clip(edge - r + 0.5, 0, 1)

# Compose from outside in: bg, then outline (r<oo), then gray (r<go).
col = np.empty((h, w, 3), np.float32); col[:] = BG
c_o = cov(oo)[..., None]; col = col*(1-c_o) + BLACK*c_o
c_g = cov(go)[..., None]; col = col*(1-c_g) + GRAY*c_g
# Only repaint from just inside the ring's inner edge outward; blend into the
# original over the first 2px so the inner side keeps the original pixels.
w_in = np.clip((r - (gi + 2)) / 2, 0, 1)[..., None]
m = sector[..., None]
orig = a[..., :3].astype(np.float32)
# Feather the sector's angular edges (1.5°) into the original art.
feather = np.clip(np.minimum(ang - LO, HI - ang) / 1.5, 0, 1)[..., None]
blend = w_in * feather
newc = orig*(1-blend) + col*blend
a[..., :3] = np.where(m, newc, orig).clip(0, 255).astype(np.uint8)

out = QImage(a.data, w, h, w*4, QImage.Format.Format_RGBA8888)
assert out.save(dst)
