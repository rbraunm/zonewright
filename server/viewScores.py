"""What a view of a zone amounts to, in numbers that say where a zone is weakest, never whether a view is good: each view is measured
from its picture and its rays (bridgeSweep.rayFacts) and placed among the same measures of client zones' views, taken by the same rule.
Whether a change is better is judged by looking (zonePasses)."""
import json

import numpy
from PIL import Image

import viewCells

# Each scored measure with the way it is better: the client's artists' views run high in the first kind, low in the second.
measures = {
  "materials": (1, "distinct materials standing out in the view"),
  "largestMaterialShare": (-1, "the share of the view one material fills"),
  "relief": (1, "how much the surfaces turn between neighbouring points, in degrees: near 0 is flat walls and floors"),
  "massContrast": (1, "how far the big light and dark shapes stand apart, texture averaged out"),
  "colorSpread": (1, "how far the big shapes' colors stand apart"),
}


def labColors(pixels):
  """CIE L*a*b* of sRGB pixels (0 to 1)."""
  linear = numpy.where(pixels <= 0.04045, pixels / 12.92, ((pixels + 0.055) / 1.055) ** 2.4)
  xyz = linear @ numpy.array([[0.4124, 0.2126, 0.0193], [0.3576, 0.7152, 0.1192], [0.1805, 0.0722, 0.9505]]) / numpy.array([0.9505, 1.0, 1.089])
  curved = numpy.where(xyz > 0.008856, numpy.cbrt(xyz), 7.787 * xyz + 16 / 116)
  return numpy.stack([116 * curved[..., 1] - 16, 500 * (curved[..., 0] - curved[..., 1]), 200 * (curved[..., 1] - curved[..., 2])], axis=-1)


def measureView(path, facts):
  """A view's scored measures: those its rays gave, and those of its picture brought down to one cell per ray, the sky's left out."""
  sky = viewCells.unpacked(facts["sky"])
  rows, columns = sky.shape
  with Image.open(path) as image:
    cells = numpy.asarray(image.convert("RGB").resize((columns, rows), Image.Resampling.BOX), dtype=numpy.float64) / 255
  colors = labColors(cells)[~sky]
  if not len(colors):
    return None
  return {
    "materials": facts["materials"], "largestMaterialShare": facts["largestMaterialShare"], "relief": facts["relief"],
    "massContrast": round(float(colors[:, 0].std()), 2),
    "colorSpread": round(float(numpy.linalg.norm(colors[:, 1:] - colors[:, 1:].mean(axis=0), axis=1).mean()), 2),
  }


def percentile(value, values):
  """Where value stands among sorted values, 0 to 100, ties counted half."""
  below, level = numpy.searchsorted(values, value, "left"), numpy.searchsorted(values, value, "right")
  return 100 * (below + level) / 2 / len(values)


class Reference:
  """The client views a zone's are placed among."""

  def __init__(self, folder):
    self.views = []
    for path in sorted(folder.glob("*.json")):
      self.views += json.loads(path.read_text(encoding="utf-8"))["views"]
    self.zones = sorted(path.stem for path in folder.glob("*.json"))
    self.sorted = {name: numpy.sort([view["measures"][name] for view in self.views]) for name in measures}

  def standings(self, measured):
    """Each measure's percentile among the client's views, turned so that higher is better, and their mean, the view's standing."""
    each = {name: percentile(measured[name], self.sorted[name]) for name in measures}
    each = {name: round(value if measures[name][0] > 0 else 100 - value) for name, value in each.items()}
    return each, round(sum(each.values()) / len(each))


def byRegion(views, before=None):
  """The regions of a sweep from the weakest: each one's mean standing, its weakest measure, and its change since a sweep before."""
  regions = {}
  for view in views:
    if view["standing"] is not None:
      regions.setdefault(view["region"], []).append(view)
  earlier = {}
  for view in before or []:
    if view["standing"] is not None:
      earlier.setdefault(view["region"], []).append(view["standing"])
  rows = []
  for region, held in regions.items():
    standing = sum(view["standing"] for view in held) / len(held)
    each = {name: sum(view["standings"][name] for view in held) / len(held) for name in measures}
    weakest = min(each, key=each.get)
    row = {"region": region, "standing": round(standing), "weakest": weakest, "weakestStanding": round(each[weakest]), "views": len(held)}
    if region in earlier:
      row["change"] = round(standing - sum(earlier[region]) / len(earlier[region]))
    rows.append(row)
  return sorted(rows, key=lambda row: row["standing"])
