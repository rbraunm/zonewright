"""Fronts of buildings carved against rock: storeys of arched openings, galleries, doors and lit windows along a line drawn before a cliff,
each storey stepping back over the one below to leave a terrace behind a parapet. The mass runs back into the rock. Every bay is named by
the caller in order, so a front is composed and not generated. Its openings hold warm light, baked into it and into the ground round it
(bridgeShade). Kept with its definition and built again rather than edited. Runs under Blender's Python."""
import json
import math

import bpy
import mathutils
import mathutils.bvhtree
import numpy

import bridgeExport
import bridgeHousing
import bridgeMeshAccess
import bridgeObjects
import bridgeShade
import bridgeSweep

frontageProperty = bridgeMeshAccess.frontageProperty
materialRoles = ("wall", "trim", "roof", "inner", "door", "window", "wood", "floor")
# Each kind of bay as built when the caller changes nothing: its own width, its opening [width, height] and its sill's height over the
# storey's floor, how deep the opening goes, what its back shows, and whether it holds a light.
bayKinds = {
  "wall": {"width": 20.0, "opening": None, "sill": 0.0, "recess": 0.0, "panel": None, "lit": False},
  "arch": {"width": 26.0, "opening": [15.0, 20.0], "sill": 0.0, "recess": 13.0, "panel": None, "lit": True},
  "arcade": {"width": 24.0, "opening": [16.0, 20.0], "sill": 0.0, "recess": 18.0, "panel": None, "lit": True},
  "door": {"width": 20.0, "opening": [8.0, 13.0], "sill": 0.0, "recess": 2.5, "panel": "door", "lit": True},
  "window": {"width": 16.0, "opening": [6.0, 9.0], "sill": 9.0, "recess": 1.6, "panel": "window", "lit": False},
  "twin": {"width": 24.0, "opening": [5.0, 9.0], "sill": 9.0, "recess": 1.6, "panel": "window", "lit": False},
  "grand": {"width": 60.0, "opening": [38.0, 44.0], "sill": 0.0, "recess": 34.0, "panel": "door", "lit": True},
  "stairs": {"width": 14.0, "opening": None, "sill": 0.0, "recess": 0.0, "panel": None, "lit": False},
  "passage": {"width": 34.0, "opening": [30.0, 24.0], "sill": 0.0, "recess": 26.0, "panel": None, "lit": True},
  "gap": {"width": 24.0, "opening": None, "sill": 0.0, "recess": 0.0, "panel": None, "lit": False},
}
bayKeys = {"kind", "width", "opening", "sill", "recess", "panel", "lit", "out", "rise", "wall"}
# A parapet the smallest body steps over (playerScale, 2.97, and the lane reads heights to a quarter): a player who drops onto a roof behind a taller one is shut in there.
storeyDefaults = {"height": 28.0, "setBack": 22.0, "parapet": 2.6, "beams": False, "cornice": True}
frontageDefaults = {
  "depth": 60.0, "foot": 16.0, "apron": 0.0, "steps": 0, "worldUnitsPerRepeat": 34.0,
  "light": {"color": [1.0, 0.6, 0.27], "radius": 52.0, "strength": 2.2},
}
arcSegments = 8
wallThickness = 3.0
parapetThickness = 1.8
ringWidth, ringOut = 1.8, 0.7
corniceHeight, corniceOut = 1.6, 1.1
beamSpacing, beamSide, beamOut = 7.0, 1.2, 2.6
stairRise, stairTread = 2.0, 2.4
# The room behind and beside a flight's top in a passage, for the largest body to turn aside, and how much of the flight's width is open.
landing, flightClear = 6.0, 12.0
# A gallery's ceiling stands this far under its storey's top.
ceilingDrop = 2.0
# Faces round a light are cut this fine, so it falls off across them.
lightCell = 7.0
wallCell = 18.0
panelProud = 0.25
# A roof's open part, cut finer than the rest of it, which runs under the rock.
terraceDepth, terraceCell = 48.0, 16.0
# An upper storey's floors lie this far over the terrace they stand on, or the two would flicker through each other.
floorLift = 0.4
# A lit window's own light, as a share of the front's light.
windowGlow = 0.95
# A lamp over a door lights the door and the step: a wider pool would light the wall's broad faces whole.
doorLampSize = 0.25


class Faces:
  """Faces gathered with the material, texture coordinates and own light of each."""

  def __init__(self, repeat):
    self.vertices, self.faces, self.roles, self.uvs, self.glows, self.repeat = [], [], [], [], [], repeat

  def add(self, corners, role, uvs=None, glow=0.0):
    corners = [numpy.asarray(corner, dtype=float) for corner in corners]
    uvs = self.projected(corners) if uvs is None else uvs
    kept = [index for index, corner in enumerate(corners) if numpy.linalg.norm(corner - corners[index - 1]) > 1e-4]
    if len(kept) < 3:
      return
    first = len(self.vertices)
    self.vertices += [corners[index] for index in kept]
    self.faces.append(tuple(range(first, first + len(kept))))
    self.roles.append(role)
    self.uvs += [uvs[index] for index in kept]
    self.glows += [glow] * len(kept)

  def projected(self, corners):
    """Along the face as it lies: level faces by the world's plan, standing ones along their run and up."""
    normal = sum(numpy.cross(corners[index] - corners[0], corners[index + 1] - corners[0]) for index in range(1, len(corners) - 1))
    length = numpy.linalg.norm(normal)
    if length < 1e-9 or abs(normal[2]) > 0.7 * length:
      return [corner[:2] / self.repeat for corner in corners]
    along = numpy.array([-normal[1], normal[0]]) / math.hypot(normal[0], normal[1])
    return [numpy.array([corner[:2] @ along, corner[2]]) / self.repeat for corner in corners]


class Leg:
  """One straight run of a storey's front; its points are given by their distance along it (u), out from it (d), and height (z)."""

  def __init__(self, start, end, outward):
    self.start = numpy.asarray(start, dtype=float)
    run = numpy.asarray(end, dtype=float) - self.start
    self.length = float(numpy.linalg.norm(run))
    self.along, self.outward = run / self.length, numpy.asarray(outward, dtype=float)
    # Whether u grows to the left as seen from outside.
    self.turned = self.along[0] * self.outward[1] - self.along[1] * self.outward[0] > 0

  def at(self, u, d, z):
    return numpy.array([*(self.start + self.along * u + self.outward * d), z])


class Front:
  """The faces of a leg, each named by where it looks."""

  def __init__(self, faces, leg):
    self.faces, self.leg, self.wall = faces, leg, "wall"

  def quad(self, corners, role, uvs=None, glow=0.0):
    """Corners run counter to the clock seen from where the face looks, with u growing to the right seen from outside."""
    placed = [self.leg.at(*corner) for corner in corners]
    role = self.wall if role == "wall" else role
    if self.leg.turned:
      placed.reverse()
      uvs = None if uvs is None else uvs[::-1]
    self.faces.add(placed, role, uvs, glow)

  def outer(self, u0, u1, z0, z1, d, role, **more):
    if u1 - u0 > 1e-4 and z1 - z0 > 1e-4:
      self.quad([(u0, d, z0), (u1, d, z0), (u1, d, z1), (u0, d, z1)], role, **more)

  def inner(self, u0, u1, z0, z1, d, role, **more):
    if u1 - u0 > 1e-4 and z1 - z0 > 1e-4:
      self.quad([(u1, d, z0), (u0, d, z0), (u0, d, z1), (u1, d, z1)], role, **more)

  def level(self, u0, u1, near, far, z, role, up=True, **more):
    if u1 - u0 > 1e-4 and near - far > 1e-4:
      corners = [(u0, near, z), (u1, near, z), (u1, far, z), (u0, far, z)]
      self.quad(corners if up else corners[::-1], role, **more)

  def side(self, u, near, far, z0, z1, role, onRight, **more):
    """A standing face across the front, looking toward growing u (onRight) or back."""
    if near - far > 1e-4 and z1 - z0 > 1e-4:
      corners = [(u, near, z0), (u, far, z0), (u, far, z1), (u, near, z1)]
      self.quad(corners if onRight else corners[::-1], role, **more)

  def box(self, u0, u1, near, far, z0, z1, role, **more):
    """A box standing out from a wall: every side but its back."""
    self.outer(u0, u1, z0, z1, near, role, **more)
    self.level(u0, u1, near, far, z1, role, **more)
    self.level(u0, u1, near, far, z0, role, up=False, **more)
    self.side(u0, near, far, z0, z1, role, False, **more)
    self.side(u1, near, far, z0, z1, role, True, **more)

  def parapetReturn(self, u, near, far, z0, z1, onRight):
    """A parapet running back along a side."""
    inside = u - parapetThickness if onRight else u + parapetThickness
    self.side(u, near, far, z0, z1, "wall", onRight)
    self.side(inside, near - parapetThickness, far, z0, z1, "wall", not onRight)
    self.level(min(u, inside), max(u, inside), near - parapetThickness, far, z1, "trim")


def cells(low, high, size=lightCell):
  count = max(1, int(math.ceil((high - low) / size - 1e-6)))
  marks = numpy.linspace(low, high, count + 1).tolist()
  return list(zip(marks, marks[1:]))


def archOutline(middle, width, sill, height):
  """An opening's edge from its foot on the left over its crown to its foot on the right as (u, z); the arch is a half circle, or a
  flatter one in a low opening."""
  half = width / 2
  rise = min(half, height * 0.6)
  spring = sill + height - rise
  arc = [(middle - half * math.cos(math.pi * step / arcSegments), spring + rise * math.sin(math.pi * step / arcSegments)) for step in range(arcSegments + 1)]
  return [(middle - half, sill)] + arc + [(middle + half, sill)]


def openingsOf(bay, u0, u1):
  """The middles of a bay's openings."""
  if bay["opening"] is None:
    return []
  middle = (u0 + u1) / 2
  return [middle - (u1 - u0) / 5, middle + (u1 - u0) / 5] if bay["kind"] == "twin" else [middle]


def wallWithOpenings(front, u0, u1, z0, z1, d, outlines, role, inward=False):
  """A wall cut round its openings, all of it cut at the same heights so baked light runs level across it and not in stripes."""
  face, edge = front.inner if inward else front.outer, u0
  crown = max((z for outline in outlines for _, z in outline), default=None)
  over = None if crown is None else min(crown + ringWidth, z1)
  marks = {z0, z1} | ({outlines[0][0][1], outlines[0][1][1], over} if outlines else set())
  heights = [height for low, high in zip(sorted(marks), sorted(marks)[1:]) for height, _ in cells(low, high, wallCell)] + [z1]
  for outline in [*outlines, None]:
    left = u1 if outline is None else outline[0][0]
    for low, high in zip(heights, heights[1:]):
      face(edge, left, low, high, d, role)
    if outline is None:
      break
    edge = right = outline[-1][0]
    face(left, right, z0, outline[0][1], d, role)
    for (a, low), (b, high) in zip(outline[1:-1], outline[2:-1]):
      corners = [(a, d, low), (b, d, high), (b, d, over), (a, d, over)]
      front.quad(corners[::-1] if inward else corners, role)
    for low, high in zip(heights, heights[1:]):
      if low >= over - 1e-6:
        face(left, right, low, high, d, role)


def reveal(front, outline, near, far, role, floorRole):
  """The sides, soffit and floor of an opening, from its face back; without a floor role, open below."""
  left, right, sill = outline[0][0], outline[-1][0], outline[0][1]
  for deep, shallow in cells(far, near):
    for (a, low), (b, high) in zip(outline, outline[1:]):
      # The jambs are cut at half their height, for the light along them.
      heights = [low, (low + high) / 2, high] if a == b and abs(high - low) > lightCell else [low, high]
      for lower, upper in zip(heights, heights[1:]):
        front.quad([(a, shallow, lower), (a, deep, lower), (b, deep, upper), (b, shallow, upper)], role)
    for a, b in cells(left, right) if floorRole is not None else ():
      front.level(a, b, shallow, deep, sill, floorRole)


def archFill(front, outline, d, role, asPanel, glow):
  """The back of an opening, shaped as it is; a panel's texture spans it once."""
  left, right, sill = outline[0][0], outline[-1][0], outline[0][1]
  crown = max(z for _, z in outline)
  for (a, low), (b, high) in zip(outline[1:-1], outline[2:-1]):
    middleA, middleB = (sill + low) / 2, (sill + high) / 2
    for corners in ([(a, sill), (b, sill), (b, middleB), (a, middleA)], [(a, middleA), (b, middleB), (b, high), (a, low)]):
      uvs = [numpy.array([(u - left) / (right - left), (z - sill) / (crown - sill)]) for u, z in corners] if asPanel else None
      front.quad([(u, d, z) for u, z in corners], role, uvs=uvs, glow=glow)


def ring(front, outline, d, role):
  """The dressed edge of an opening, standing a little out of the wall."""
  middle, spring = (outline[0][0] + outline[-1][0]) / 2, outline[1][1]
  outer = []
  for index, (u, z) in enumerate(outline):
    if index in (0, 1, len(outline) - 2, len(outline) - 1):
      outer.append((u + math.copysign(ringWidth, u - middle), z))
    else:
      reach = math.hypot(u - middle, z - spring)
      outer.append((u + (u - middle) / reach * ringWidth, z + (z - spring) / reach * ringWidth))
  proud = d + ringOut
  for a, b, farB, farA in zip(outline, outline[1:], outer[1:], outer):
    front.quad([(a[0], proud, a[1]), (b[0], proud, b[1]), (farB[0], proud, farB[1]), (farA[0], proud, farA[1])], role)
    front.quad([(farA[0], proud, farA[1]), (farB[0], proud, farB[1]), (farB[0], d, farB[1]), (farA[0], d, farA[1])], role)
    front.quad([(b[0], proud, b[1]), (a[0], proud, a[1]), (a[0], d, a[1]), (b[0], d, b[1])], role)


def panelOn(front, middle, width, z0, height, d, role):
  """A door or a window on a wall's face, in a dressed frame."""
  left, right = middle - width / 2, middle + width / 2
  front.box(left - 1, right + 1, d + panelProud, d, z0, z0 + height + 1.2, "trim")
  uvs = [numpy.array(corner, dtype=float) for corner in ((0, 0), (1, 0), (1, 1), (0, 1))]
  front.outer(left, right, z0, z0 + height, d + 2 * panelProud, role, uvs=uvs, glow=windowGlow if role == "window" else 0.0)


def stairsRun(height):
  """How far back a flight that climbs height goes, and its steps."""
  count = int(math.ceil(height / stairRise))
  return count * stairTread, count


def stairs(front, u0, u1, z0, z1, d):
  """A flight straight back into the mass, up to the terrace over it."""
  _, count = stairsRun(z1 - z0)
  rise = (z1 - z0) / count
  for step in range(count):
    near, top = d - step * stairTread, z0 + (step + 1) * rise
    front.outer(u0, u1, top - rise, top, near, "trim")
    front.level(u0, u1, near, near - stairTread, top, "trim")
    front.side(u0, near, near - stairTread, top, z1, "wall", True)
    front.side(u1, near, near - stairTread, top, z1, "wall", False)


def buildBay(front, bay, u0, u1, z0, top, base, storey):
  """A bay's front wall and what is in it; returns the lights it holds, as (u, d, z, size)."""
  d, lights = bay["out"], []
  sill = z0 + bay["sill"]
  middles = openingsOf(bay, u0, u1)
  width, tall = bay["opening"] or (0.0, 0.0)
  outlines = [archOutline(middle, width, sill, tall) for middle in middles]
  # What goes into the ground is a face of its own: its buried corners would darken the wall standing on it.
  front.outer(u0, u1, base, z0, d, "wall")
  wallWithOpenings(front, u0, u1, z0, top + storey["parapet"], d, outlines, "wall")
  inside = d - bay["recess"]
  for middle, outline in zip(middles, outlines):
    if bay["panel"] == "window" and bay["recess"] < lightCell:
      reveal(front, outline, d, inside, "trim", "trim")
      archFill(front, outline, inside, "window", True, windowGlow)
      front.box(middle - width / 2 - 1, middle + width / 2 + 1, d + 1.0, d, sill - 1.2, sill, "trim")
      continue
    ring(front, outline, d, "trim")
    if bay["kind"] == "arcade":
      reveal(front, outline, d, d - wallThickness, "trim", "floor")
      light = (middle, d - wallThickness - bay["recess"] * 0.45, sill + tall * 0.8, 1.0)
    elif bay["panel"] == "door" and bay["recess"] < lightCell:
      reveal(front, outline, d, inside, "trim", "floor")
      archFill(front, outline, inside, "door", True, 0.0)
      lamp = sill + tall + 3.0
      if bay["lit"]:
        front.box(middle - 0.6, middle + 0.6, d + 2.0, d, lamp, lamp + 2.0, "window", glow=1.0)
      light = (middle, d + 3.2, lamp + 1.0, doorLampSize)
    else:
      # A flight comes up through a passage's floor, which is the roof it stands on.
      reveal(front, outline, d, inside, "inner", None if bay["kind"] == "passage" else "floor")
      archFill(front, outline, inside, "inner", False, 0.0)
      if bay["panel"] is not None:
        panelOn(front, middle, width * 0.36, sill, tall * 0.42, inside, bay["panel"])
      light = (middle, d - bay["recess"] * 0.5, sill + tall * 0.6, max(1.0, width / 18))
    if bay["lit"]:
      lights.append(light)
  if storey["beams"]:
    under = top - corniceHeight - 2.2
    for a, b in cells(u0, u1, beamSpacing):
      middle = (a + b) / 2
      if all(max(z for _, z in outline) + ringWidth < under for outline in outlines):
        front.box(middle - beamSide / 2, middle + beamSide / 2, d + beamOut, d, under, under + beamSide, "wood")
  return lights


def turnsOutward(leg, following):
  """Whether the line turns away from the side it faces where one leg goes on into the next: an outer corner, their masses overlapping."""
  return float(numpy.dot(following.along, leg.outward)) < -0.01


def meeting(legs, laid, tops, place):
  """What each end of a leg meets: (whether another leg goes on from it, the top of the bay round an outer corner or None)."""
  ends = []
  for other, bay, first in ((place - 1, -1, True), (place + 1, 0, False)):
    if not 0 <= other < len(legs):
      ends.append((False, None))
      continue
    outer = turnsOutward(legs[other], legs[place]) if first else turnsOutward(legs[place], legs[other])
    ends.append((True, tops[other][bay] if outer and laid[other][0][bay]["kind"] != "gap" else None))
  return ends


def buildStorey(faces, leg, bays, marks, z0, bases, storey, depth, ends):
  """One storey along one leg, each bay built up from its base; ends is what the leg meets at its start and its end (meeting); returns the
  lights its openings hold, each a place and a size."""
  front, lights, parapet = Front(faces, leg), [], storey["parapet"]
  tops = [z0 + storey["height"] + bay["rise"] for bay in bays]
  for index, (bay, u0, u1, top) in enumerate(zip(bays, marks, marks[1:], tops)):
    if bay["kind"] == "gap":
      continue
    base = bases[index]
    d, roofFrom, stepped = bay["out"], bay["out"], bay["kind"] == "stairs"
    front.wall = bay["wall"] or "wall"
    if stepped:
      front.outer(u0, u1, base, z0, d, "wall")
      stairs(front, u0, u1, z0, top, d)
      roofFrom -= stairsRun(top - z0)[0]
    else:
      lights += [(leg.at(u, out, z), size) for u, out, z, size in buildBay(front, bay, u0, u1, z0, top, base, storey)]
      if parapet > 0:
        front.level(u0, u1, d, d - parapetThickness, top + parapet, "trim")
        front.inner(u0, u1, top, top + parapet, d - parapetThickness, "wall")
      if storey["cornice"]:
        front.box(u0, u1, d + corniceOut, d, top - corniceHeight, top, "trim")
    for deep, shallow in cells(max(-depth, roofFrom - terraceDepth), roofFrom, terraceCell):
      front.level(u0, u1, shallow, deep, top, "roof")
    front.level(u0, u1, roofFrom - terraceDepth, -depth, top, "roof")
    front.inner(u0, u1, base, top, -depth, "wall")
    for neighbour, u, onRight in ((index - 1, u0, False), (index + 1, u1, True)):
      beside = bays[neighbour] if 0 <= neighbour < len(bays) and bays[neighbour]["kind"] != "gap" else None
      # How far back this bay's side stands open, below its neighbour's top and over it.
      openTo = -depth if beside is None else min(beside["out"], d)
      joined, roundTop = ends[onRight] if index == (len(bays) - 1 if onRight else 0) else (False, None)
      if roundTop is None:
        front.side(u, d, openTo, base, top, "wall", onRight)
      else:
        # Behind the line the side lies in the next leg's own wall and would show through it.
        if d > 0:
          front.side(u, d, 0.0, base, top, "wall", onRight)
        if top - roundTop - parapet > 0.1:
          front.side(u, min(d, 0.0), -depth, roundTop + parapet, top, "wall", onRight)
      if beside is not None and top - tops[neighbour] > 0.1:
        front.side(u, openTo, -depth, tops[neighbour], top, "wall", onRight)
        openTo = -depth
      if parapet > 0 and not stepped:
        # Where the line turns, the next leg's parapet goes on from here: this one ends in a post, at an outer corner in the next one's own
        # face, and does not run back over the roof.
        back = min(openTo, d - parapetThickness)
        if joined:
          back = d - 2 * parapetThickness if roundTop is None or top - roundTop > 0.1 else 0.0
        if back < d:
          front.parapetReturn(u, d, back, top, top + parapet, onRight)
  galleries(front, bays, marks, z0, tops)
  return lights


def galleries(front, bays, marks, z0, tops):
  """The covered walk behind each run of arcade bays alike in depth."""
  index = 0
  while index < len(bays):
    last = index
    if bays[index]["kind"] == "arcade":
      while last + 1 < len(bays) and bays[last + 1]["kind"] == "arcade" and all(bays[last + 1][key] == bays[index][key] for key in ("out", "rise", "recess")):
        last += 1
      gallery(front, bays[index:last + 1], marks[index:last + 2], z0, tops[index] - ceilingDrop)
    index = last + 1


def gallery(front, bays, marks, z0, ceiling):
  near = bays[0]["out"] - wallThickness
  far = near - bays[0]["recess"]
  for bay, u0, u1 in zip(bays, marks, marks[1:]):
    outlines = [archOutline(middle, *(bay["opening"][0], z0 + bay["sill"], bay["opening"][1])) for middle in openingsOf(bay, u0, u1)]
    wallWithOpenings(front, u0, u1, z0, ceiling, near, outlines, "inner", inward=True)
    for a, b in cells(u0, u1):
      for deep, shallow in cells(far, near):
        front.level(a, b, shallow, deep, z0, "floor")
        front.level(a, b, shallow, deep, ceiling, "inner", up=False)
      for low, high in cells(z0, ceiling):
        front.outer(a, b, low, high, far, "inner")
    if bay["panel"] == "door":
      panelOn(front, (u0 + u1) / 2, 7.0, z0, 12.0, far, "door")
    elif bay["panel"] == "window":
      panelOn(front, (u0 + u1) / 2, 6.0, z0 + 5.0, 8.0, far, "window")
  for deep, shallow in cells(far, near):
    for low, high in cells(z0, ceiling):
      front.side(marks[0], shallow, deep, low, high, "inner", True)
      front.side(marks[-1], shallow, deep, low, high, "inner", False)


def buildApron(faces, leg, z0, definition):
  """The paved ledge before the front, stepping down to the ground."""
  front, width = Front(faces, leg), definition["apron"]
  if width <= 0:
    return
  for a, b in cells(0, leg.length, 9.0):
    for low, high in cells(0, width, 8.0):
      front.level(a, b, high, low, z0, "floor")
  edge, z = width, z0
  for step in range(definition["steps"] + 1):
    drop = stairRise if step < definition["steps"] else definition["foot"]
    front.outer(0, leg.length, z - drop, z, edge, "trim")
    front.side(0, edge, 0, z - drop, z, "trim", False)
    front.side(leg.length, edge, 0, z - drop, z, "trim", True)
    if step < definition["steps"]:
      front.level(0, leg.length, edge + stairTread, edge, z - drop, "trim")
    edge, z = edge + stairTread, z - drop


def offsetLine(corners, normals, back):
  """The front's line moved back into the rock, its corners mitred."""
  moved = [corners[0] - normals[0] * back]
  for corner, before, after in zip(corners[1:-1], normals, normals[1:]):
    moved.append(corner - (before + after) / (1 + before @ after) * back)
  return moved + [corners[-1] - normals[-1] * back]


def requireBay(given, where):
  given = {"kind": given} if isinstance(given, str) else given
  if not isinstance(given, dict) or given.get("kind") not in bayKinds or set(given) - bayKeys:
    raise ValueError(f"{where}: a bay is one of {sorted(bayKinds)}, or {{\"kind\": one of them}} with any of {sorted(bayKeys - {'kind'})}, got {given!r}")
  bay = {"out": 0.0, "rise": 0.0, "wall": None} | bayKinds[given["kind"]] | given
  if bay["panel"] not in (None, "door", "window"):
    raise ValueError(f"{where}: a bay's panel is door, window or none, got {bay['panel']!r}")
  if bay["width"] <= 0 or bay["out"] < 0 or bay["rise"] < 0:
    raise ValueError(f"{where}: a bay's width is positive and its out and rise at least 0, got {bay}")
  if bay["wall"] is not None and bpy.data.materials.get(bay["wall"]) is None:
    raise ValueError(f"{where}: no material named '{bay['wall']}'")
  return bay


def requireStorey(given, index, room):
  """A storey as it is built, `room` the depth of the mass behind its front."""
  if not isinstance(given, dict) or set(given) - {"bays"} - set(storeyDefaults) or not given.get("bays"):
    raise ValueError(f"Storey {index + 1} is {{\"bays\": [...]}} with any of {sorted(storeyDefaults)}, got {given!r}")
  storey = storeyDefaults | ({"setBack": 0.0} if index == 0 else {}) | given
  storey["bays"] = [requireBay(bay, f"Storey {index + 1}, bay {place + 1}") for place, bay in enumerate(given["bays"])]
  room -= storey["setBack"]
  for place, bay in enumerate(storey["bays"]):
    height = storey["height"] + bay["rise"]
    if bay["opening"] is not None and bay["sill"] + bay["opening"][1] + ceilingDrop + 0.5 > height:
      raise ValueError(f"Storey {index + 1}, bay {place + 1}: its opening's crown at {bay['sill'] + bay['opening'][1]:g} leaves no wall under the top at {height:g}")
    deep = stairsRun(height)[0] if bay["kind"] == "stairs" else bay["recess"] + (wallThickness if bay["kind"] == "arcade" else 0)
    if deep > room + bay["out"] - 2:
      raise ValueError(f"Storey {index + 1}, bay {place + 1} goes {deep:g} back, and the mass behind the storey's front is {room:g} deep; give the front more depth")
  return storey, room


def requireStorys(given, depth):
  storeys, room = [], depth
  for index, one in enumerate(given):
    storey, room = requireStorey(one, index, room)
    storeys.append(storey)
  return storeys


def requireStairsClear(storeys, laid):
  """Refuse a flight that arrives under the storey over it, but in a gap or a passage with room beside and behind its top."""
  for index, (storey, above) in enumerate(zip(storeys, storeys[1:])):
    for (bays, marks), (over, overMarks) in zip(laid[index], laid[index + 1]):
      for bay, u0, u1 in zip(bays, marks, marks[1:]):
        run = stairsRun(storey["height"] + bay["rise"])[0]
        def lets(other, low, high):
          if other["kind"] != "passage":
            return other["kind"] == "gap"
          half = other["opening"][0] / 2
          clear = min((low + high) / 2 + half, u1) - max((low + high) / 2 - half, u0)
          return clear >= flightClear and 2 * half - clear >= landing and above["setBack"] - other["out"] + other["recess"] >= run + landing

        built = any(low < u1 and high > u0 and not lets(other, low, high) for other, low, high in zip(over, overMarks, overMarks[1:]))
        if bay["kind"] == "stairs" and built and run + 5 > above["setBack"] + bay["out"]:
          raise ValueError(f"Storey {index + 1}'s stairs arrive {run:.0f} back, under storey {index + 2}, set back {above['setBack']:g}; leave a gap over them, a passage open over {flightClear:g} of their width, with {landing:g} beside them and behind their top, or set it back {run + 5:.0f} or more")


def layBays(storey, legs):
  """Each leg's bays and where they stand along it: the storey's bays run on over the legs, each taking whole bays by their widths,
  stretched to fill it."""
  bays, lengths = storey["bays"], [leg.length for leg in legs]
  scale = sum(lengths) / sum(bay["width"] for bay in bays)
  laid, place = [], 0
  for index, length in enumerate(lengths):
    chosen, reached = [], 0.0
    while place < len(bays) and (index == len(lengths) - 1 or reached + bays[place]["width"] * scale / 2 < length):
      chosen.append(bays[place])
      reached += bays[place]["width"] * scale
      place += 1
    if not chosen:
      raise ValueError(f"A storey of {len(bays)} bays leaves leg {index + 1} of the line ({length:.0f} long) without one; give it more bays or the line fewer corners")
    marks = numpy.concatenate([[0], numpy.cumsum([bay["width"] for bay in chosen])])
    marks = (marks * length / marks[-1]).tolist()
    for bay, u0, u1 in zip(chosen, marks, marks[1:]):
      wide = 0 if bay["opening"] is None else bay["opening"][0] * (2.4 if bay["kind"] == "twin" else 1) + 2 * ringWidth
      if wide > u1 - u0:
        raise ValueError(f"A {bay['kind']} bay is {u1 - u0:.1f} wide as laid along the line, too narrow for its opening of {bay['opening'][0]:g}; give fewer bays or a longer line")
    laid.append((chosen, marks))
  return laid


def frontageDefinition(name, existing, given):
  """What a front is built from: what is given, else what it was built from before or the front it is `like` was, else the defaults."""
  stored, given = {} if existing is None else json.loads(existing[frontageProperty]), dict(given)
  like = given.pop("like", None)
  if like is not None:
    pattern, own = bridgeMeshAccess.requireObject(like), ("path", "floor", "facing")
    if frontageProperty not in pattern:
      raise ValueError(f"'{like}' is no frontage to build like")
    stored = {key: value for key, value in json.loads(pattern[frontageProperty]).items() if key not in own} | {key: stored[key] for key in own if key in stored}
  definition = frontageDefaults | stored | given
  definition["light"] = frontageDefaults["light"] | (stored.get("light") or {}) | (given.get("light") or {})
  definition["materials"] = (stored.get("materials") or {}) | (given.get("materials") or {})
  missing = sorted({"path", "floor", "facing", "storeys"} - set(definition))
  if missing:
    raise ValueError(f"A new frontage needs its {', '.join(missing)}; '{name}' was not built before")
  if definition["facing"] not in ("left", "right"):
    raise ValueError(f"facing is the side of the line as drawn that the front looks to, left or right, got {definition['facing']!r}")
  if set(definition["light"]) != {"color", "radius", "strength"}:
    raise ValueError(f"light takes color, radius and strength, got {sorted(definition['light'])}")
  roles = set(definition["materials"])
  if roles != set(materialRoles):
    raise ValueError(f"materials names one for each of {list(materialRoles)}; missing {sorted(set(materialRoles) - roles)}, unknown {sorted(roles - set(materialRoles))}")
  for material in definition["materials"].values():
    if bpy.data.materials.get(material) is None:
      raise ValueError(f"No material named '{material}'")
  if len(definition["path"]) < 2 or any(len(point) != 2 for point in definition["path"]):
    raise ValueError("path is at least two [x, y] points along the front")
  if definition["depth"] <= 0 or definition["foot"] < 0 or definition["apron"] < 0 or definition["steps"] < 0:
    raise ValueError("depth is positive, and foot, apron and steps at least 0")
  return definition


def facings(corners, facing):
  """The way each leg of a front's line looks."""
  runs = [(second - first) / numpy.linalg.norm(second - first) for first, second in zip(corners, corners[1:])]
  return [numpy.array([run[1], -run[0]]) * (1 if facing == "right" else -1) for run in runs]


def standing(margin):
  """The ground each front of the scene and its apron stand on, `margin` past the apron, as (outline, bottom, top)."""
  found = []
  for owner in bpy.context.scene.objects:
    if frontageProperty in owner:
      record = json.loads(owner[frontageProperty])
      corners = [numpy.array(point, dtype=float) for point in record["path"]]
      near = record["apron"] + record["steps"] * stairTread + margin
      found.append((outline(corners, facings(corners, record["facing"]), near, record["depth"]), record["floor"] - record["foot"], record["top"]))
  return found


def outline(corners, normals, near, far):
  """The ground a front covers, from `near` out of its line to `far` behind it."""
  return [point.tolist() for point in offsetLine(corners, normals, -near) + offsetLine(corners, normals, far)[::-1]]


def rockInside(owner, legsOf, laid, floors):
  """The bays whose openings the land runs into: rock that a front stands too near to, or a floor under the ground."""
  others = [mesh for mesh in bridgeShade.terrainMeshes() if mesh is not owner]
  positions, triangles = bridgeMeshAccess.selectedTriangles(others, bridgeMeshAccess.solidFaces)
  tree = mathutils.bvhtree.BVHTree.FromPolygons(positions.tolist(), triangles.tolist())
  held = []
  for number, (legs, storeyLaid, floor) in enumerate(zip(legsOf, laid, floors), 1):
    place = 0
    for leg, (bays, marks) in zip(legs, storeyLaid):
      for bay, u0, u1 in zip(bays, marks, marks[1:]):
        place += 1
        deep = bay["recess"] + (wallThickness if bay["kind"] == "arcade" else 0)
        nearest = None
        for middle in openingsOf(bay, u0, u1):
          for across in (-0.4, 0, 0.4):
            for up in (0.03, 0.3, 0.7):
              start = leg.at(middle + across * bay["opening"][0], bay["out"] + 1, floor + bay["sill"] + up * bay["opening"][1])
              hit = tree.ray_cast(mathutils.Vector(start), mathutils.Vector((*-leg.outward, 0)), deep + 0.7)
              if hit[0] is not None:
                nearest = hit[3] - 1 if nearest is None else min(nearest, hit[3] - 1)
        if nearest is not None:
          held.append({"storey": number, "bay": place, "kind": bay["kind"], "behindFront": round(nearest, 1), "needs": round(deep, 1)})
  return held


def standsFrom(laid, footings, index, place, u0, u1):
  """What a bay of an upper storey is built up from: the roof under it or, over a gap, the roof the gap stands open on, or the way
  behind would show through under it."""
  under = index
  while under > 1 and any(bay["kind"] == "gap" and low < u1 - 0.01 and high > u0 + 0.01 for bay, low, high in zip(laid[under - 1][place][0], laid[under - 1][place][1], laid[under - 1][place][1][1:])):
    under -= 1
  return footings[under]


def buildFrontage(name, given):
  """Build a frontage, or build again the one of that name with what is given changed."""
  existing = bpy.data.objects.get(name)
  if existing is not None and frontageProperty not in existing:
    raise ValueError(f"'{name}' is an object of another kind")
  definition = frontageDefinition(name, existing, given)
  storeys = requireStorys(definition["storeys"], definition["depth"])
  corners = [numpy.array(point, dtype=float) for point in definition["path"]]
  normals = facings(corners, definition["facing"])
  apronEdge = definition["apron"] + definition["steps"] * stairTread
  ground = outline(corners, normals, max(apronEdge, max(bay["out"] for bay in storeys[0]["bays"])), 0.0)
  covered = [plot.name for plot in bridgeHousing.plotObjects() if overlap(ground, bridgeHousing.footprint(plot, 0.0))]
  if covered:
    raise ValueError(f"The front or its apron stands on the lots of {covered}")
  faces, lights, floor, back, legsOf, laid, floors = Faces(definition["worldUnitsPerRepeat"]), [], float(definition["floor"]), 0.0, [], [], []
  for storey in storeys:
    back += storey["setBack"]
    line = offsetLine(corners, normals, back)
    legsOf.append([Leg(first, second, normal) for first, second, normal in zip(line, line[1:], normals)])
    laid.append(layBays(storey, legsOf[-1]))
  requireStairsClear(storeys, laid)
  back, footings = 0.0, []
  for index, (storey, legs) in enumerate(zip(storeys, legsOf)):
    back += storey["setBack"]
    footings.append(floor - (0.0 if index else definition["foot"]))
    z0 = floor + (floorLift if index else 0.0)
    tops = [[z0 + storey["height"] + bay["rise"] for bay in bays] for bays, _ in laid[index]]
    for place, (leg, (bays, marks)) in enumerate(zip(legs, laid[index])):
      bases = [standsFrom(laid, footings, index, place, u0, u1) for u0, u1 in zip(marks, marks[1:])]
      lights += buildStorey(faces, leg, bays, marks, z0, bases, storey, definition["depth"] - back, meeting(legs, laid[index], tops, place))
      if index == 0:
        buildApron(faces, leg, z0, definition)
    floors.append(z0)
    floor = z0 + storey["height"]
  vertices = numpy.array(faces.vertices)
  mesh = bpy.data.meshes.new(name)
  mesh.from_pydata(vertices.tolist(), [], faces.faces)
  # A face's role names its material, or is a bay's own wall material.
  looks, slots = [definition["materials"].get(role, role) for role in faces.roles], {}
  for look in [definition["materials"][role] for role in materialRoles] + looks:
    slots.setdefault(look, len(slots))
  for material in slots:
    mesh.materials.append(bpy.data.materials[material])
  mesh.polygons.foreach_set("material_index", [slots[look] for look in looks])
  mesh.uv_layers.new(name="UVMap").data.foreach_set("uv", numpy.array(faces.uvs, dtype=numpy.float32).ravel())
  color, strength, radius = (definition["light"][key] for key in ("color", "strength", "radius"))
  own = numpy.ones((len(vertices), 4), dtype=numpy.float32)
  own[:, :3] = numpy.array(faces.glows)[:, None] * numpy.array(color)[None]
  mesh.attributes.new(bridgeShade.ownGlowAttribute, "FLOAT_COLOR", "POINT").data.foreach_set("color", own.ravel())
  mesh.shade_flat()
  if existing is None:
    owner = bpy.data.objects.new(name, mesh)
    bridgeObjects.targetCollection(bridgeExport.terrainCollectionName).objects.link(owner)
  else:
    owner, old = existing, existing.data
    owner.data = mesh
    if old.users == 0:
      bpy.data.meshes.remove(old)
  owner[frontageProperty] = json.dumps(definition | {"outline": outline(corners, normals, 0.0, definition["depth"]), "top": floor})
  owner[bridgeShade.glowSourcesProperty] = json.dumps([
    [*(round(float(value), 2) for value in at), round(radius * math.sqrt(size), 1), *(round(channel * strength, 3) for channel in color)] for at, size in lights
  ])
  bpy.context.view_layer.update()
  bridgeShade.castGlow([owner])
  return {
    "name": owner.name, "triangles": sum(len(face) - 2 for face in faces.faces), "lights": len(lights), "top": round(floor, 1),
    "length": round(sum(leg.length for leg in legsOf[0])), "rockInOpenings": rockInside(owner, legsOf, laid, floors), "rebuilt": existing is not None,
  }


def overlap(first, second):
  """Whether two outlines cover common ground, by their corners, their middles and points along their sides."""
  def points(outline):
    corners = [numpy.array(point[:2], dtype=float) for point in outline]
    along = [corner + (following - corner) * share for corner, following in zip(corners, corners[1:] + corners[:1]) for share in numpy.linspace(0, 1, 9)[:-1]]
    return along + [sum(corners) / len(corners)]
  return any(bridgeSweep.insideOutline(*point, second) for point in points(first)) or any(bridgeSweep.insideOutline(*point, first) for point in points(second))


def getFrontages():
  return {"frontages": [{"name": owner.name, "triangles": sum(len(face.vertices) - 2 for face in owner.data.polygons)} | json.loads(owner[frontageProperty]) for owner in bpy.context.scene.objects if frontageProperty in owner]}


commands = {
  "buildFrontage": (buildFrontage, True),
  "getFrontages": (getFrontages, False),
}
