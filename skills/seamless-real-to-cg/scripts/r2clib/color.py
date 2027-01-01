"""Colour: footage <-> scene-linear light, and one shared "view" for footage and CG.

Everything is mixed and matched as linear light with BT.709 primaries. At the very end the same view turns both
the footage and the CG into screen values, so the two cannot drift apart.

* SDR footage: the view is the exact inverse of the decoding. Real frames keep their original pixels.
* HDR footage (HLG, PQ): the view keeps the contrast ratios and the saturation of the original and only bends the
  tones enough to fit an SDR screen. Do not "improve" it with an S-curve: that is what burns out white parts.
"""
import numpy as np

LUMA = np.array([0.2126, 0.7152, 0.0722], np.float32)
M2020 = np.array([[1.660491, -0.587641, -0.072850], [-0.124550, 1.132900, -0.008349],
                  [-0.018151, -0.100579, 1.118730]], np.float32)


def srgb_to_lin(v):
    v = np.asarray(v, np.float32)
    return np.where(v <= 0.04045, v / 12.92, ((np.maximum(v, 0) + 0.055) / 1.055) ** 2.4).astype(np.float32)


def lin_to_srgb(x):
    x = np.maximum(np.asarray(x, np.float32), 0)
    return np.where(x <= 0.0031308, 12.92 * x, 1.055 * np.maximum(x, 1e-9) ** (1 / 2.4) - 0.055).astype(np.float32)


def hex_lin(c):
    """'#rrggbb' or [r, g, b] (0-1, screen values) -> linear RGB."""
    if isinstance(c, str):
        s = c.lstrip("#")
        if len(s) == 3:
            s = "".join(x * 2 for x in s)
        if len(s) != 6:
            raise ValueError("colour must look like #rrggbb: %r" % c)
        c = [int(s[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return srgb_to_lin(np.asarray(c, np.float32))


def luma(x):
    return np.asarray(x) @ LUMA


def _table(fn, n=65536):
    return fn(np.arange(n, dtype=np.float32) / (n - 1)).astype(np.float32)


class Curve:
    """A function of one number >= 0 as a table over the leading bits of a float32: steps of 0.02 %, and no slow log, exp or power."""

    def __init__(self, fn, low=0.0, high=1e4):
        x = ((np.arange(1 << 19, dtype=np.uint32) << 12) + (1 << 11)).view(np.float32).copy()
        x[~np.isfinite(x)] = high
        zero = np.full(1 << 19, low, np.float32)                         # the upper half is for -0.0
        self.t = np.asarray(fn(np.concatenate([np.clip(x, low, high), zero]).astype(float)), np.float32)

    def __call__(self, x):
        return self.t[np.ascontiguousarray(x, np.float32).view(np.uint32) >> 12]


def by_rows(fn, a, rows=24):
    """fn(a) in strips of a few rows, which stay in the fast memory of the processor."""
    if a.ndim < 3 or len(a) <= rows:
        return fn(a)
    out = np.empty(a.shape, np.float32)
    for i in range(0, len(a), rows):
        out[i:i + rows] = fn(a[i:i + rows])
    return out


def _hlg_inv(v):
    a, b, c = 0.17883277, 0.28466892, 0.55991073
    return np.where(v <= 0.5, v * v / 3, (np.exp((v - c) / a) + b) / 12) / 0.2650        # HLG 75 % (white paper) = 1


def _pq_inv(v):
    m1, m2, c1, c2, c3 = 0.1593017578125, 78.84375, 0.8359375, 18.8515625, 18.6875
    p = np.maximum(v, 0) ** (1 / m2)
    return (np.maximum(p - c1, 0) / (c2 - c3 * p)) ** (1 / m1) * 10000 / 203            # 203 nits = 1


class Look:
    """Decode 16-bit RGB footage to linear light, and turn linear light into screen values (0-1)."""

    def __init__(self, kind="sdr", peak=1.0, wide=None, **tune):
        self.kind, self.peak = kind, float(peak)
        self.wide = (kind != "sdr") if wide is None else wide
        self.table = {"sdr": lambda: _table(srgb_to_lin), "hlg": lambda: _table(_hlg_inv), "pq": lambda: _table(_pq_inv)}[kind]()
        self.p = dict(top=0.80, slope=0.88, dark=1.07, knee=0.86, width=0.30, toe=0.022, toe_slope=0.30, sat=0.97, gamma=2.2)
        self.p.update(tune)
        self._fast = None

    def to_json(self):
        return dict(kind=self.kind, peak=self.peak, wide=bool(self.wide), tune=self.p)

    @staticmethod
    def from_json(d):
        return Look(d["kind"], d["peak"], d.get("wide"), **d.get("tune", {}))

    def decode(self, rgb16):
        if not self.wide:
            return self.table[rgb16]
        return by_rows(lambda q: np.maximum(self.table[q] @ M2020.T, 0), rgb16)

    def _curve(self, x):
        p = self.p
        k, lt, z, w = np.log(p["knee"]), np.log(self.peak), np.log(p["toe"]), p["width"]

        def sp(u, c):
            return w * np.logaddexp(0, (u - c) / w)
        return (np.log(p["top"]) + p["dark"] * (x - lt) + (p["slope"] - p["dark"]) * (sp(x, k) - sp(lt, k))
                - p["toe_slope"] * (sp(-x, -z) - sp(-lt, -z)))

    def soften(self, L, knee=0.6):
        """Keep some shading in the brightest spots of the CG, where the camera would have burnt out (HDR footage: `view` does it)."""
        if self.kind != "sdr":
            return L
        m = L.max(-1, keepdims=True)
        if float(m.max()) <= knee:
            return L
        return np.where(m > knee, L * (knee + (1 - knee) * (1 - np.exp(-(m - knee) / (1 - knee)))) / np.maximum(m, 1e-6), L).astype(np.float32)

    def _tones(self, y):
        """Luminance of the scene -> luminance on the screen (HDR footage)."""
        d, sh = np.exp(self._curve(np.log(y))), 0.90
        return np.where(d > sh, sh + (1 - sh) * (1 - np.exp(-(d - sh) / (1 - sh))), d)

    def view(self, L):
        """Linear light (…, 3) -> screen values 0-1."""
        if self._fast is None:
            self._fast = (Curve(lin_to_srgb), None) if self.kind == "sdr" else (Curve(lambda v: v ** (1 / self.p["gamma"])), Curve(self._tones, 1e-5))
        return by_rows(self._view, np.asarray(L, np.float32))

    def _view(self, L):
        out, tones = self._fast
        L = np.maximum(L, 0)
        if tones is None:
            d = np.minimum((L @ LUMA)[..., None], 1)
        else:
            y = np.maximum((L @ LUMA)[..., None], np.float32(1e-5))
            d = tones(y)
            L = np.maximum(y + (L - y) * np.float32(self.p["sat"]), 0) * (d / y)
        m = L.max(-1, keepdims=True)
        if float(m.max()) > 1:                                          # above white: keep the hue, fade to white
            L = np.where(m > 1, d + (L - d) * np.clip((1 - d) / np.maximum(m - d, np.float32(1e-6)), 0, 1), L)
        return np.minimum(out(np.clip(L, 0, 1)), 1)


def perceptual(L):
    """Linear light -> roughly even steps for the eye; used for edges and colour differences. 0-1 for L 0-1."""
    return np.cbrt(np.maximum(np.asarray(L, np.float32), 0))


def lab(L):
    """Linear BT.709 (white = 1) -> CIE Lab."""
    M = np.array([[0.4124564, 0.3575761, 0.1804375], [0.2126729, 0.7151522, 0.0721750], [0.0193339, 0.1191920, 0.9503041]])
    x = np.asarray(L, float) @ M.T / np.array([0.95047, 1.0, 1.08883])
    f = np.where(x > 0.008856, np.cbrt(np.maximum(x, 1e-9)), 7.787 * x + 16 / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def delta_e(a, b):
    """CIE76 distance of two Lab arrays (about 2.3 = just noticeable)."""
    return np.linalg.norm(np.asarray(a) - np.asarray(b), axis=-1)
