"""Broken rock between a floor and the wall over it: ledges of stacked, tilted slabs and the blocks fallen from them, strewn along a cliff's
foot, a rim or a drawn line, or set at chosen spots. A floor that meets a wall in a straight line reads as a stage set; this is what lies
there. One set is one mesh of the terrain, built again whole under its name. Runs under Blender's Python."""
import json
import math
import random

import bpy
import mathutils
import mathutils.bvhtree
import numpy

import bridgeCliffs
import bridgeExport
import bridgeFrontages
import bridgeHousing
import bridgeMeshAccess
import bridgeObjects
import bridgeSweep

ledgesProperty = "zonewrightLedges"
ledgesDefaults = {
  "ground": "ground", "path": None, "spots": None, "side": None, "spacing": [40.0, 90.0], "out": [4.0, 40.0], "length": [16.0, 46.0], "height": [3.0, 12.0], "blocks": [1, 4],
  "benches": None, "crestMaterial": None, "worldUnitsPerRepeat": 60.0, "seed": 0,
}
sides = {"left": (-1,), "right": (1,), "both": (-1, 1)}
# How wide a ledge is to its length, and how much of its height one slab of it is, [least, most].
widthShare, slabHeight = (0.5, 0.92), (1.5, 3.6)
# Each slab stands in from the one under it by this share of its size, and is shifted and tilted a little.
stepIn, slabTilt = (0.16, 0.36), 0.04
# A slab's upper edge is broken off this far in and down, as a share of its size and of its own height over the slab below.
chip = (0.07, 0.4)
rootDepth = 4.0
blockLength = 14.0
seatAbove, seatBelow = 60.0, 160.0
# A ledge whose ground falls further than this share of its length from end to end would hang.
steepestFall = 0.32
# A bench follows its wall in stretches cut this long, its front jogging in or out this far, each step this wide, its back this far in the rock.
benchStretch, benchJog, benchStep, benchBack = 24.0, (9.0, 22.0), (11.0, 19.0), 30.0
benchFall = 18.0
plotMargin, frontMargin = 6.0, 6.0
# In a cave ledges lie along its walls: this share of its half width is left open down the middle.
caveMiddle = 0.55
# The rock over a floor is looked for from this far off its line, this high over the floor there.
footLook, footHeight = 90.0, 6.0


def slabOutline(generator, length, width):
  """An irregular outline about its middle, long along x, with a few straight breaks as bedded rock splits."""
  # A fallen block needs few corners.
  count = generator.randint(5, 6) if length < blockLength else generator.randint(8, 11)
  turns = sorted(generator.uniform(-0.2, 0.2) + 2 * math.pi * index / count for index in range(count))
  return numpy.array([[math.cos(turn) * length / 2 * generator.uniform(0.78, 1.08), math.sin(turn) * width / 2 * generator.uniform(0.78, 1.08)] for turn in turns])


def turned(points, angle):
  cosine, sine = math.cos(angle), math.sin(angle)
  return points @ numpy.array([[cosine, sine], [-sine, cosine]])


class Rock:
  """Vertices and faces gathered with the bed each lies in: 0 the lowest, "crest" a slab's open top."""

  def __init__(self):
    self.vertices, self.faces, self.beds = [], [], []

  def slab(self, outline, middle, bottom, tops, rise, bed):
    """One slab, open above: sheer sides, an upper edge chipped off, and its top."""
    first, count = len(self.vertices), len(outline)
    rings = [
      [[*point, bottom] for point in outline], [[*point, top - chip[1] * rise] for point, top in zip(outline, tops)],
      [[*(middle + (point - middle) * (1 - chip[0])), top] for point, top in zip(outline, tops)],
    ]
    self.vertices += [vertex for ring in rings for vertex in ring]
    for ring in (0, count):
      for index in range(count):
        following = (index + 1) % count
        a, b, c, d = first + ring + index, first + ring + following, first + ring + count + following, first + ring + count + index
        self.faces += [(a, b, c), (a, c, d)]
        self.beds += [bed, bed]
    # The top runs out from the middle, which every corner of the outline can see.
    self.vertices.append([*middle, sum(tops) / count])
    for index in range(count):
      self.faces.append((first + 3 * count, first + 2 * count + index, first + 2 * count + (index + 1) % count))
      self.beds.append("crest")


def ledge(rock, generator, middle, angle, length, height, floors):
  """A ledge at a spot: slabs stacked to its height, its lowest rooted under the ground around it."""
  width = length * generator.uniform(*widthShare)
  outline = slabOutline(generator, length, width)
  low, high = min(floors), max(floors)
  base, bed = low - rootDepth, 0
  top = high
  goal = high + height
  # Its slabs draw back from one side and stand flush over the other, so it is a step and not a cake.
  shift, facing = numpy.zeros(2), generator.uniform(0, 2 * math.pi)
  flush = numpy.array([math.cos(facing) * length, math.sin(facing) * width]) / 2
  while top < goal - 0.5:
    # A fallen block is one piece.
    rise = goal - top if length < blockLength else min(generator.uniform(*slabHeight), goal - top) if goal - top > slabHeight[0] else goal - top
    top += rise
    tilt = numpy.array([generator.uniform(-slabTilt, slabTilt), generator.uniform(-slabTilt, slabTilt)])
    placed = numpy.array(middle) + turned(outline, angle) + shift
    rock.slab(placed, numpy.array(middle) + shift, base, [top + float((point - middle) @ tilt) for point in placed], rise, bed)
    base = top - 1.2
    bed += 1
    inward = 1 - generator.uniform(*stepIn)
    outline = outline * numpy.array([inward, inward * generator.uniform(0.86, 1.0)])
    shift = shift + turned(flush[None] * (1 - inward) * generator.uniform(0.6, 1.0), angle)[0]
    flush = flush * inward


def bench(rock, outer, inner, floors, steps, rise, width):
  """A stepped shelf along a wall: its front line, its back in the rock behind, and the floor before it, point by point."""
  outer, inner = numpy.array(outer), numpy.array(inner)
  into = (inner - outer) / numpy.linalg.norm(inner - outer, axis=1, keepdims=True)
  base = numpy.array(floors) - rootDepth
  for step in range(steps):
    # It lies level however its floor runs, and each step ends a little short of the one under it.
    top = float(numpy.median(floors)) + (step + 1) * rise
    ends = slice(step, len(outer) - step)
    front, back = (outer + into * width * step)[ends], inner[ends]
    if len(front) < 3:
      return
    first, count, edge = len(rock.vertices), len(front), min(1.2, rise * 0.3)
    rows = [(front, base[ends]), (front, [top - edge] * count), (front + into[ends] * edge, [top] * count), (back, [top] * count), (back, base[ends])]
    rock.vertices += [[*point, float(height)] for line, heights in rows for point, height in zip(line, heights)]
    for row in range(3):
      for index in range(count - 1):
        a, b = first + row * count + index, first + row * count + index + 1
        rock.faces += [(a, b, b + count), (a, b + count, a + count)]
        rock.beds += ["crest" if row == 2 else step] * 2
    for index, turned in ((0, False), (count - 1, True)):
      ring = [first + row * count + index for row in range(5)]
      for second, third in zip(ring[1:], ring[2:]):
        rock.faces.append((ring[0], third, second) if not turned else (ring[0], second, third))
        rock.beds.append(step)
  return


def layBenches(rock, generator, points, foot, side, spots, form, level):
  """Benches along a line, stretch by stretch with gaps between; returns how many lie and why others do not."""
  runs = numpy.diff(points, axis=0)
  lengths = numpy.linalg.norm(runs, axis=1)
  marks = numpy.concatenate([[0], numpy.cumsum(lengths)])
  along, laid, refused = generator.uniform(0, 60), 0, {}
  while along < marks[-1] - form["length"][0] * 0.6:
    long = min(generator.uniform(*form["length"]), marks[-1] - along)
    depth, steps, rise = generator.uniform(*form["depth"]), generator.randint(*form["steps"]), generator.uniform(*form["rise"])
    outer, inner, floors, why = [], [], [], None
    for at in numpy.linspace(along, along + long, max(4, int(long / benchStretch) + 1)):
      leg = min(int(numpy.searchsorted(marks, at, side="right")) - 1, len(runs) - 1)
      tangent = runs[leg] / lengths[leg]
      out = numpy.array([tangent[1], -tangent[0]]) * side
      place = points[leg] + tangent * (at - marks[leg])
      met = (0.0, level) if foot is None else foot.standsOut(place, out)
      if met is None:
        continue
      if generator.random() < 0.5:
        depth = min(form["depth"][1], max(form["depth"][0], depth + generator.choice((-1, 1)) * generator.uniform(*benchJog)))
      front = place + out * (met[0] + depth * min(1.0, 0.3 + min(at - along, along + long - at) / 45))
      held, why = spots.floors(front, 0.0, 1.0, met[1])
      if held is None:
        break
      outer.append(front)
      inner.append(place + out * (met[0] - benchBack))
      floors.append(held[0])
    along += long + generator.uniform(24, 100)
    if why is None and (len(outer) < 4 or max(floors) - min(floors) > benchFall):
      why = "no even floor"
    if why is not None:
      refused[why] = refused.get(why, 0) + 1
      continue
    if (numpy.cross(outer[-1] - outer[0], inner[0] - outer[0])) < 0:
      outer, inner, floors = outer[::-1], inner[::-1], floors[::-1]
    bench(rock, outer, inner, floors, steps, rise, generator.uniform(*benchStep))
    laid += 1
  return laid, refused


class Spots:
  """Where a ledge may lie: level enough ground clear of plots, ways, fronts and water."""

  def __init__(self, ground, owner):
    self.wall = bridgeCliffs.Wall(ground)
    self.plots = [bridgeHousing.footprint(plot, plotMargin) for plot in bridgeHousing.plotObjects()]
    self.fronts = bridgeFrontages.standing(frontMargin)
    self.ways = bridgeCliffs.openings(ground, self.wall, caveMiddle)
    self.swim, self.surfaces = bridgeMeshAccess.swimSurfaces(), bridgeMeshAccess.PlayerSurfaces()

  def floors(self, middle, angle, length, near):
    """The ground's heights under a ledge, or why there is no place for it."""
    reach = numpy.array([[0, 0], [0.42, 0], [-0.42, 0], [0, 0.22], [0, -0.22]]) * length
    points = numpy.array(middle) + turned(reach, angle)
    heights = [self.wall.heightUnder(*point, near + seatAbove, seatAbove + seatBelow) for point in points]
    if any(height is None for height in heights):
      return None, "no ground"
    if max(heights) - min(heights) > steepestFall * length:
      return None, "too steep"
    if any(bridgeSweep.insideOutline(*point, plot) for plot in self.plots for point in points):
      return None, "a plot"
    if any(low - 10 < heights[0] < high and any(bridgeSweep.insideOutline(*point, front) for point in points) for front, low, high in self.fronts):
      return None, "a front"
    # No opening is at hand where the nearest stands farther than the ledge reaches.
    if self.ways and bridgeCliffs.wayDistance(self.ways, numpy.array(middle), heights[0] - 6, heights[0] + 20) < length * 0.5 + 4:
      return None, "a way"
    if bridgeMeshAccess.waterDepthAt(self.swim, self.surfaces, mathutils.Vector((*middle, heights[0]))) is not None:
      return None, "water"
    return heights, None


def requireRange(definition, key, least):
  low, high = definition[key]
  if not least <= low <= high:
    raise ValueError(f"{key} is [least, most], at least {least:g}, got {definition[key]}")


def ledgesDefinition(name, existing, given):
  stored = {} if existing is None else json.loads(existing[ledgesProperty])
  if ("path" in given) != ("spots" in given):
    # A set follows a line or stands at spots, whichever is given last.
    stored = {key: value for key, value in stored.items() if key not in ("path", "spots")}
  definition = ledgesDefaults | stored | given
  if "material" not in definition:
    raise ValueError(f"New ledges need their material; '{name}' was not built before")
  if (definition["path"] is None) == (definition["spots"] is None):
    raise ValueError("Ledges lie along a path or at spots: give one of them")
  if definition["side"] is not None and definition["side"] not in sides:
    raise ValueError(f"side is one of {list(sides)} of the path as drawn, or none for both, or for a cliff's open side, got {definition['side']!r}")
  for key, least in (("spacing", 4), ("length", 4), ("height", 1), ("blocks", 0), ("out", 0)):
    requireRange(definition, key, least)
  if definition["benches"] is not None:
    if definition["path"] is None or set(definition["benches"]) != {"length", "depth", "steps", "rise"}:
      raise ValueError(f"benches lie along a path and are {{length, depth, steps, rise}}, each [least, most], got {definition['benches']!r}")
    for key, least in (("length", 60), ("depth", 8), ("steps", 1), ("rise", 1)):
      requireRange(definition["benches"], key, least)
  for spot in definition["spots"] or []:
    if len(spot) != 5:
      raise ValueError(f"A spot is [x, y, length, height, turn in degrees], got {spot}")
  for material in [definition["material"], definition["crestMaterial"], *(band["material"] for band in definition.get("bands") or [])]:
    if material is not None and bpy.data.materials.get(material) is None:
      raise ValueError(f"No material named '{material}'")
  return definition


class CliffFoot:
  """Where the floor meets the rock along a built cliff's line: the first thing a level look across the floor meets, the cliff or the
  ground's own wall."""

  def __init__(self, cliff, wall):
    self.wall, self.matrix = wall, cliff.matrix_world.inverted()
    self.tree = mathutils.bvhtree.BVHTree.FromObject(cliff, bpy.context.evaluated_depsgraph_get())

  def floorBeside(self, point, out):
    return self.wall.heightUnder(*(point + out * footLook), bridgeCliffs.skyHeight, 1e5)

  def standsOut(self, point, out):
    """How far from the line the floor ends on a side, and its height there, or None where nothing rises from it."""
    floor = self.floorBeside(point, out)
    if floor is None:
      return None
    start = (*(point + out * footLook), floor + footHeight)
    met = [hit[0] for hit in [self.wall.cast(start, (*-out, 0), 2 * footLook)] if hit is not None]
    hit = self.tree.ray_cast(self.matrix @ mathutils.Vector(start), self.matrix.to_3x3() @ mathutils.Vector((*-out, 0)), 2 * footLook)
    met += [] if hit[0] is None else [hit[3]]
    return (footLook - min(met), floor) if met else None

  def openSide(self, points):
    """The side its floor lies on: the lower one."""
    heights = {"left": [], "right": []}
    for start, end in zip(points, points[1:]):
      along = (end - start) / numpy.linalg.norm(end - start)
      for side in heights:
        floor = self.floorBeside((start + end) / 2, numpy.array([along[1], -along[0]]) * sides[side][0])
        heights[side].append(math.inf if floor is None else floor)
    return min(heights, key=lambda side: float(numpy.median(heights[side])))


def linePoints(path):
  """The line a set follows and its height: drawn, or a built cliff's foot by its name."""
  if isinstance(path, str):
    cliff = bridgeMeshAccess.requireObject(path)
    if bridgeCliffs.cliffProperty not in cliff:
      raise ValueError(f"'{path}' is no cliff to strew ledges along")
    record = json.loads(cliff[bridgeCliffs.cliffProperty])
    points = record["path"] or [*record["outline"], record["outline"][0]]
    return numpy.array(points, dtype=float), record["bottom"]
  points = numpy.array(path, dtype=float)
  if points.ndim != 2 or points.shape[1] != 3 or len(points) < 2:
    raise ValueError("path is a cliff's name or at least two [x, y, z] points")
  return points[:, :2], float(numpy.median(points[:, 2]))


def buildLedges(name, given):
  """Strew ledges, or strew again the set of that name with what is given changed."""
  existing = bpy.data.objects.get(name)
  if existing is not None and ledgesProperty not in existing:
    raise ValueError(f"'{name}' is an object of another kind")
  definition = ledgesDefinition(name, existing, given)
  ground = bridgeMeshAccess.requireMeshObject(definition["ground"])
  generator, spots, rock, refused = random.Random(definition["seed"]), Spots(ground, existing), Rock(), {}
  laid = 0

  def lay(middle, angle, length, height, near):
    nonlocal laid
    floors, why = spots.floors(middle, angle, length, near)
    if floors is None:
      refused[why] = refused.get(why, 0) + 1
      return False
    ledge(rock, generator, numpy.array(middle, dtype=float), angle, length, height, floors)
    laid += 1
    return True

  if definition["spots"] is not None:
    top = max((ground.matrix_world @ mathutils.Vector(corner)).z for corner in ground.bound_box)
    for x, y, length, height, turn in definition["spots"]:
      near = spots.wall.heightUnder(x, y, top + 10, 1e5)
      if near is not None:
        lay((x, y), math.radians(turn), length, height, near)
  else:
    points, level = linePoints(definition["path"])
    runs = numpy.diff(points, axis=0)
    lengths = numpy.linalg.norm(runs, axis=1)
    marks = numpy.concatenate([[0], numpy.cumsum(lengths)])
    foot, side = None, definition["side"] or "both"
    if isinstance(definition["path"], str):
      cliff = bpy.data.objects[definition["path"]]
      foot = CliffFoot(cliff, spots.wall)
      side = definition["side"] or foot.openSide(points)
    if definition["benches"] is not None:
      for turn in sides[side]:
        count, why = layBenches(rock, generator, points, foot, turn, spots, definition["benches"], level)
        laid += count
        refused |= {reason: refused.get(reason, 0) + times for reason, times in why.items()}
    for side in sides[side] if definition["benches"] is None else ():
      along = generator.uniform(0, definition["spacing"][1])
      while along < marks[-1]:
        leg = min(int(numpy.searchsorted(marks, along, side="right")) - 1, len(runs) - 1)
        tangent = runs[leg] / lengths[leg]
        out = numpy.array([tangent[1], -tangent[0]]) * side
        # Long pieces lie near the wall and small ones farther from it, as rock falls and rolls.
        share = generator.random() ** 1.5
        reach = definition["out"][0] + share * (definition["out"][1] - definition["out"][0])
        length = definition["length"][1] - share * (definition["length"][1] - definition["length"][0])
        length *= generator.uniform(0.7, 1.0)
        height = definition["height"][0] + (1 - share) * generator.random() * (definition["height"][1] - definition["height"][0])
        middle = points[leg] + tangent * (along - marks[leg])
        met = (0.0, level) if foot is None else foot.standsOut(middle, out)
        if met is None:
          along += generator.uniform(*definition["spacing"])
          continue
        middle, near = middle + out * (reach + met[0]), met[1]
        angle = math.atan2(tangent[1], tangent[0]) + generator.uniform(-0.35, 0.35)
        if lay(middle, angle, length, height, near):
          for _ in range(generator.randint(*definition["blocks"])):
            turn, far = generator.uniform(0, 2 * math.pi), length * generator.uniform(0.55, 1.1)
            size = length * generator.uniform(0.12, 0.3)
            lay(middle + numpy.array([math.cos(turn), math.sin(turn)]) * far, generator.uniform(0, math.pi), size, max(1.0, size * generator.uniform(0.25, 0.6)), near)
        along += generator.uniform(*definition["spacing"])
  if not rock.faces:
    raise ValueError(f"No ledge found a place: {refused}")
  vertices = numpy.array(rock.vertices)
  bands = [definition["material"], *(band["material"] for band in definition.get("bands") or [])]
  crest = definition["crestMaterial"]
  names = list(dict.fromkeys(bands + ([] if crest is None else [crest])))
  mesh = bpy.data.meshes.new(name)
  mesh.from_pydata(vertices.tolist(), [], rock.faces)
  for material in names:
    mesh.materials.append(bpy.data.materials[material])
  # Slab over slab the bands take turns, so the beds show.
  mesh.polygons.foreach_set("material_index", [names.index((crest or bands[0]) if bed == "crest" else bands[bed % len(bands)]) for bed in rock.beds])
  mesh.uv_layers.new(name="UVMap").data.foreach_set("uv", bridgeCliffs.faceProjection(vertices, rock.faces, definition["worldUnitsPerRepeat"]).astype(numpy.float32).ravel())
  mesh.shade_flat()
  if existing is None:
    owner = bpy.data.objects.new(name, mesh)
    bridgeObjects.targetCollection(bridgeExport.terrainCollectionName).objects.link(owner)
  else:
    owner, old = existing, existing.data
    owner.data = mesh
    if old.users == 0:
      bpy.data.meshes.remove(old)
  owner[ledgesProperty] = json.dumps(definition)
  bpy.context.view_layer.update()
  return {"name": owner.name, "ledges": laid, "triangles": len(rock.faces), "refused": refused, "rebuilt": existing is not None}


def getLedges():
  return {"ledges": [{"name": owner.name, "triangles": len(owner.data.polygons)} | json.loads(owner[ledgesProperty]) for owner in bpy.context.scene.objects if ledgesProperty in owner]}


commands = {
  "buildLedges": (buildLedges, True),
  "getLedges": (getLedges, False),
}
