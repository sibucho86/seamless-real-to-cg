"""A second practice machine: a hand-cranked pusher (crank, connecting rod, piston). It is the material of the first eval.

It differs from the one that ships with the skill in everything that could be copied: another kind of motion (a slide, and a
rod that is carried by it), another view, another lens, a pale housing, another table and other lamps.
"""
import numpy as np

from r2clib.demo import circle, extrude, join, rounded, slot

R, L, ZC = 9.0, 30.0, 30.0                          # crank radius, rod length, height of the crank shaft
PHI = 90.0                                          # where the crank pin stands in the 3D files (degrees from +x, towards +z)
PIN = (L * L - R * R) ** 0.5                        # the piston pin in that position

PROJECT = {
    "parts": {
        "frame": {"color": "#dedad0"},
        "cover": {"color": "#3f8f52"},
        "crank": {"color": "#e2ae1e", "axis": "crank"},
        "rod": {"color": "#c23f2d", "axis": "rod"},
        "piston": {"color": "#2c4c93", "axis": "piston"},
    },
    "axes": {
        "crank": {"at": [0, 0, ZC], "dir": "-y"},
        "piston": {"kind": "slide", "dir": "x", "follows": "crank",
                   "expr": "9*cos(crank + 90) + sqrt(900 - (9*sin(crank + 90))**2) - sqrt(819)"},
        "rod": {"at": [PIN, 0, ZC], "dir": "-y", "on": "piston", "follows": "crank", "expr": "asin(9/30) - asin(9*sin(crank + 90)/30)"},
    },
}


def shapes():
    c = np.array([[62, 33.4], [62, 54], [-24, 54], [-24, 4], [62, 4], [62, 26.6], [57, 26.6], [57, 9], [-19, 9], [-19, 49], [57, 49], [57, 33.4]], float)
    screws = [extrude(circle(x, z, 2.2, 32), -13.4, -12) for x in (-19.5, 57.5) for z in (8.5, 49.5)]
    a = np.radians(PHI)
    px, pz = R * np.cos(a), ZC + R * np.sin(a)
    return {
        "frame": join(extrude(rounded(-36, -28, 72, 24, 5), 0, 5, axis="z"), extrude(c, -9, 9), extrude(rounded(-24, 4, 62, 54, 0.5), 9, 12)),
        "cover": join(extrude(rounded(-24, 4, 62, 54, 4), -12, -9, [circle(0, ZC, 4.5)]), *screws),
        "crank": join(extrude(circle(0, ZC, 13), -5, -1), extrude(circle(px, pz, 2.5, 40), -1, 4), extrude(circle(0, ZC, 4), -18, -5),
                      extrude(slot(0, ZC, 22, ZC, 6.5, 5), -20, -16), extrude(circle(22, ZC, 4, 48), -38, -19)),
        "rod": extrude(slot(px, pz, PIN, ZC, 5, 4.2), -0.7, 3.2, [circle(px, pz, 2.7, 40), circle(PIN, ZC, 2.2, 40)]),
        "piston": join(extrude(rounded(PIN - 8, 21, PIN + 9, 39, 1.5), 3.6, 8.6), extrude(circle(PIN, ZC, 2.0, 40), -1, 3.8),
                       extrude(rounded(PIN + 8, 27, PIN + 45, 33, 0.6), 3.6, 8.6), extrude(rounded(PIN + 44, 19, PIN + 49, 41, 1.5), -3, 12)),
    }


def crank_angle(t):
    return 31 + 104 * t + 6.0 * np.sin(1.6 * t + 1.1) + 2.0 * np.sin(4.4 * t)


SET = dict(shapes=shapes, project=PROJECT, angle=crank_angle, fps=30, seconds=5.0, lens=26, center=(24.0, 0, 26.0), eye=(92, -122, 46), roll=-1.1, seed=11, tick=180,
           table="cloth", wall=(0.55, 0.50, 0.42), lamps=[((260, -210, 380), (0, 0, 20), 110, 2.0e6, (1.0, 0.93, 0.84)), ((-460, -120, 300), (0, 0, 40), 380, 1.5e6, (0.80, 0.90, 1.0))],
           things=[("coin", (34, -54, 0.9)), ("pen", (-80, 4, 4))])
