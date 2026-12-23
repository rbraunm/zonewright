"""Cliffs built as rock, not pushed out of a height grid: a face of buttresses, columns and beds standing against the ground's own wall
along a line drawn at its foot. Ground shaped from above keeps a wall as a few stretched triangles, which no texture turns into rock;
this builds the wall's planes, edges, cracks and broken crest as an artist blocks them out, each a flat face that takes its own light.
The face stands sheer from the foot, so where the ground's wall leans back its top is a ledge running back into the ground. Kept with its
definition, so it is changed and built again rather than edited. Runs under Blender's Python."""
import heapq
import json
import math
import random

import bpy
import mathutils
import mathutils.bvhtree
import numpy

import bridgeCaveData
import bridgeCaves
import bridgeExport
import bridgeGrading
import bridgeHousing
import bridgeMeshAccess
import bridgeObjects
import bridgeSweep

cliffProperty = "zonewrightCliff"
defaultShape = {
  # Buttresses: masses the whole height of the face, [least, most] long and standing out up to `out`.
  "buttress": {"length": [110, 260], "out": 46},
  # Columns within them, [least, most] wide, standing `out` of the cracks between them; edge is the share of a side a column's corner takes.
  "column": {"width": [24, 66], "out": 20, "edge": 0.2},
  # Blocks: the pieces a column has split into, [least, most] wide, each standing in or out up to `step` of it bed by bed, their joints and
  # tops broken unevenly.
  "block": {"width": [11, 26], "step": 6},
  # Beds: courses of rock [least, most] tall, a groove `groove` deep between them, each set in or out up to `step`.
  "bed": {"height": [38, 90], "groove": 6, "step": 7},
  # The crest: a buttress's top stands up to `drop` under the face's top, its columns about it by a third of that; one column in ten or so
  # is a pinnacle, standing up to `over` above the land behind.
  "crest": {"drop": 42, "over": 46},
  # Where the ground's wall leans back the beds step back with it in ledges, so the face stands no farther before it than this.
  "ledge": 24.0,
  # How far the foot stands out past the top, and the apron of fallen rock over the lowest `apron` of the height.
  "batter": 0.05, "apron": 0.16, "apronOut": 16,
}
# The line is read this often, and the ground's wall looked for this far from it.
lineStep = 6.0
wallReach = 420.0
# The face stands at least this far in front of the ground's wall, so the two never flicker through each other.
wallGap = 2.5
footSink = 6.0
# Where the ground falls away before the wall, the foot is carried down to it, up to this far.
footReach = 170.0
# Ground farther than this under a stretch of the line is the floor of a tier below: this one leaves the stretch open.
deepestFloor = 90.0
# The crest's material lies where the crest is about level; what tips more steeply is bare rock.
levelCrest = 0.93
# A column stands no higher than this over the ground behind the wall's rim, or it would show its hollow back.
overRim = 16.0
pinnacleShare = 0.1
# One column in fourteen or so is a cleft, gone back to the wall with its top fallen this share of the height, a break in the wall's rhythm.
cleftShare, cleftFall = 0.07, (0.1, 0.35)
# Columns are drawn from narrow to this many times their most, few of them wide: rock splits unevenly.
widestColumn = 2.4
# A joint between two blocks is cut this deep, over this share of a block's width either side of it.
jointDepth, jointShare = 3.0, 0.07
crestTuck = 14.0
endRun = 46.0
# Rock goes back this far over the top of a front of buildings under it.
frontHeadroom = 8.0
# A front whose foot lies no more than this over a cliff's bottom stands on the cliff's floor.
frontRise = 40.0
# Over a front the rock comes out from the back of its alcove to the open over this height, as a vault does, not as a cut-off slab.
vaultRise = 60.0
# Rock over a front is at least this thick where it starts to hang out.
thinnestBed = 14.0
# A front this near the wall, before it or within it, stands against it, and the rock goes back this far for it.
frontReach = 60.0
skyHeight = 5000.0
# A traced line runs this far apart from cell to cell, and may leave the straight way between its ends by this share of it, up to so far.
traceCell = 14.0
traceRoom = (0.7, 900.0)
# A graded way or a cave's mouth through the wall is left open this far past its own edge.
wayMargin = 22.0
wayHeadroom = 60.0
# What a way's banks raise is no wall: a traced line crosses ground this far past a way's edge as if it were open, at this many times the cost.
wayBanks, crossingCost = 34.0, 3.0


def requireShape(shape, base):
  """The base shape with what the caller changes; unknown names are refused."""
  merged = json.loads(json.dumps(base))
  for name, value in (shape or {}).items():
    if name not in merged:
      raise ValueError(f"A cliff's shape has {sorted(merged)}, not '{name}'")
    if isinstance(merged[name], dict):
      unknown = sorted(set(value) - set(merged[name])) if isinstance(value, dict) else [value]
      if unknown:
        raise ValueError(f"shape {name} takes {sorted(merged[name])}, got {value!r}")
      merged[name] |= value
    else:
      merged[name] = value
  for name, key in (("buttress", "length"), ("column", "width"), ("block", "width"), ("bed", "height")):
    low, high = merged[name][key]
    if not 0 < low <= high:
      raise ValueError(f"shape {name} {key} is [least, most], both positive, got {merged[name][key]}")
  return merged


def resampled(path, step):
  """The line at even steps: points, unit normals to its right, and distances along it, the normals eased round its corners."""
  corners = numpy.array(path, dtype=float)
  if corners.ndim != 2 or corners.shape[1] != 2 or len(corners) < 2:
    raise ValueError("path is at least two [x, y] points along the foot of the wall, in the open")
  lengths = numpy.linalg.norm(numpy.diff(corners, axis=0), axis=1)
  if (lengths < 1).any():
    raise ValueError("Two path points stand on one spot")
  marks = numpy.concatenate([[0], numpy.cumsum(lengths)])
  count = max(3, int(round(marks[-1] / step)) + 1)
  along = numpy.linspace(0, marks[-1], count)
  points = numpy.stack([numpy.interp(along, marks, corners[:, axis]) for axis in (0, 1)], axis=1)
  tangents = numpy.gradient(points, axis=0)
  reach = 5
  padded = numpy.pad(tangents, ((reach, reach), (0, 0)), mode="edge")
  tangents = numpy.stack([padded[index:index + 2 * reach + 1].mean(axis=0) for index in range(count)])
  tangents /= numpy.linalg.norm(tangents, axis=1, keepdims=True)
  return points, numpy.stack([tangents[:, 1], -tangents[:, 0]], axis=1), along


class Wall:
  """The ground's wall as seen level from the line."""

  def __init__(self, ground):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    self.ground = ground
    self.tree = mathutils.bvhtree.BVHTree.FromObject(ground, depsgraph)
    self.matrix = ground.matrix_world.copy()
    self.inverse = self.matrix.inverted()

  def cast(self, origin, direction, distance):
    hit = self.tree.ray_cast(self.inverse @ mathutils.Vector(origin), (self.inverse.to_3x3() @ mathutils.Vector(direction)).normalized())
    if hit[0] is None:
      return None
    point = self.matrix @ hit[0]
    run = (point - mathutils.Vector(origin)).length
    return (run, point) if run <= distance else None

  def heightUnder(self, x, y, start, distance):
    hit = self.cast((x, y, start), (0, 0, -1), distance)
    return None if hit is None else hit[1].z


def traceFoot(ground, trace):
  """The line along the foot of the ground's wall between two points, a cell or so out from where the ground rises past `level`."""
  if set(trace) != {"level", "from", "to"}:
    raise ValueError(f"path is [[x, y], ...], {{\"level\": height, \"from\": [x, y], \"to\": [x, y]}} or {{\"outline\": [[x, y], ...]}}, got {trace!r}")
  start, end, level = numpy.array(trace["from"], dtype=float), numpy.array(trace["to"], dtype=float), float(trace["level"])
  room = max(160.0, min(traceRoom[0] * float(numpy.linalg.norm(end - start)), traceRoom[1]))
  low, high = numpy.minimum(start, end) - room, numpy.maximum(start, end) + room
  columns, rows = (int(math.ceil(side / traceCell)) + 1 for side in high - low)
  wall = Wall(ground)
  top = max((ground.matrix_world @ mathutils.Vector(corner)).z for corner in ground.bound_box) + 10
  ways = openings(ground, wall)
  rock, crossing, land = (numpy.zeros((columns, rows), dtype=bool) for _ in range(3))
  for column in range(columns):
    for row in range(rows):
      point = low + numpy.array([column, row]) * traceCell
      height = wall.heightUnder(*point, top, 1e5)
      if height is None:
        continue
      land[column, row] = True
      crossing[column, row] = wayDistance(ways, point, level - 60, level + 200) < wayBanks
      rock[column, row] = height > level and not crossing[column, row]
  padded = numpy.pad(rock, 1, constant_values=False)
  beside = numpy.zeros_like(rock)
  for across in (-1, 0, 1):
    for along in (-1, 0, 1):
      beside |= padded[1 + across:columns + 1 + across, 1 + along:rows + 1 + along]
  foot = beside & land & ~rock
  cells = numpy.argwhere(foot)
  foot |= crossing
  if not len(cells):
    raise ValueError(f"The ground nowhere rises past {level} between {trace['from']} and {trace['to']}")
  nearest = lambda point: tuple(int(value) for value in cells[numpy.linalg.norm(low + cells * traceCell - point, axis=1).argmin()])
  first, last = nearest(start), nearest(end)
  queue, cost, previous = [(0.0, first)], {first: 0.0}, {}
  while queue:
    spent, cell = heapq.heappop(queue)
    if cell == last:
      break
    if spent > cost[cell]:
      continue
    for across in (-1, 0, 1):
      for along in (-1, 0, 1):
        other = (cell[0] + across, cell[1] + along)
        if other == cell or not (0 <= other[0] < columns and 0 <= other[1] < rows) or not foot[other]:
          continue
        total = spent + math.hypot(across, along) * (crossingCost if crossing[other] else 1)
        if total < cost.get(other, math.inf):
          cost[other], previous[other] = total, cell
          heapq.heappush(queue, (total, other))
  if last != first and last not in previous:
    raise ValueError(f"The foot of the wall at {level} does not run on from {trace['from']} to {trace['to']}; build each unbroken stretch its own cliff")
  line = [last]
  while line[-1] != first:
    line.append(previous[line[-1]])
  points = low + numpy.array(line[::-1]) * traceCell
  eased = numpy.stack([points[max(0, index - 3):index + 4].mean(axis=0) for index in range(len(points))])
  eased[0], eased[-1] = points[0], points[-1]
  kept = eased[::4] if (len(eased) - 1) % 4 == 0 else numpy.vstack([eased[::4], eased[-1:]])
  if len(kept) < 2 or numpy.linalg.norm(numpy.diff(kept, axis=0), axis=1).sum() < 60:
    raise ValueError("The traced line is under 60 long; give points farther apart along the wall")
  return [[round(float(x), 1), round(float(y), 1)] for x, y in kept]


def openings(ground, wall, cavesShare=1.0):
  """Where the wall must stay open: ([points, half width]) of each graded way on the ground and each cave's runs, a cave's to a share of
  its half width."""
  ways, top = [], max((ground.matrix_world @ mathutils.Vector(corner)).z for corner in ground.bound_box) + 10
  for feature in bridgeGrading.definedFeatures(ground):
    if feature["kind"] == bridgeGrading.routeKind:
      points = [
        [point[0], point[1], point[2] if len(point) > 2 and point[2] is not None else wall.heightUnder(point[0], point[1], top, 1e5)]
        for point in feature["definition"]["points"]
      ]
      ways.append((numpy.array(points, dtype=float), max(feature["definition"]["widths"]) / 2))
  for name, record in bridgeCaveData.caves(ground).items():
    for line in bridgeCaves.recordedLines(name, record).values():
      floors, _, widths, _ = line.at(line.samples(20.0))
      ways.append((numpy.asarray(floors, dtype=float), cavesShare * float(numpy.max(widths)) / 2))
  return ways


def wayDistance(ways, point, bottom, top):
  """How far a point in plan stands outside the nearest way whose floor there lies within the face's height."""
  nearest = math.inf
  for points, half in ways:
    if len(points) < 2:
      continue
    starts, runs = points[:-1], numpy.diff(points, axis=0)
    share = numpy.clip(((point - starts[:, :2]) * runs[:, :2]).sum(axis=1) / numpy.maximum((runs[:, :2] ** 2).sum(axis=1), 1e-9), 0, 1)
    at = starts + runs * share[:, None]
    level = (at[:, 2] > bottom - 30) & (at[:, 2] < top - 4)
    if level.any():
      nearest = min(nearest, float(numpy.linalg.norm(at[level, :2] - point, axis=1).min()) - half)
  return nearest


def onAWay(ways, point):
  """Whether a point stands in the room over a way's floor, where players pass."""
  for points, half in ways:
    if len(points) < 2:
      continue
    starts, runs = points[:-1], numpy.diff(points, axis=0)
    share = numpy.clip(((point[:2] - starts[:, :2]) * runs[:, :2]).sum(axis=1) / numpy.maximum((runs[:, :2] ** 2).sum(axis=1), 1e-9), 0, 1)
    at = starts + runs * share[:, None]
    over = point[2] - at[:, 2]
    if ((numpy.linalg.norm(at[:, :2] - point[:2], axis=1) < half + 2) & (over > -1) & (over < wayHeadroom)).any():
      return True
  return False


def risingSide(ground, path):
  """Which side of a traced line the ground rises to, "right" or "left": what the trace went along, however near another wall stands."""
  wall, top = Wall(ground), max((ground.matrix_world @ mathutils.Vector(corner)).z for corner in ground.bound_box) + 10
  points, normals, _ = resampled(path, traceCell)
  rise = 0.0
  for point, normal in zip(points, normals):
    right, left = (wall.heightUnder(*(point + normal * turn * 2 * traceCell), top, 1e5) for turn in (1, -1))
    if right is not None and left is not None:
      rise += right - left
  return "right" if rise > 0 else "left"


def wallSide(wall, points, normals, middle):
  """Which side of the line the wall stands on: 1 the right, -1 the left."""
  runs = {1: [], -1: []}
  for index in range(0, len(points), max(1, len(points) // 12)):
    for side in runs:
      hit = wall.cast((*points[index], middle), (*(normals[index] * side), 0), wallReach)
      runs[side].append(wallReach if hit is None else hit[0])
  right, left = numpy.mean(runs[1]), numpy.mean(runs[-1])
  if min(right, left) >= wallReach * 0.9:
    raise ValueError(f"No wall within {wallReach:g} of the line at height {middle:.0f}: draw it along the wall's foot, with bottom and top on the wall")
  if abs(right - left) < 0.15 * max(right, left):
    raise ValueError(f"Walls stand about as near on both sides of the line ({right:.0f} and {left:.0f} away): draw it nearer the one to build on, or give side")
  return 1 if right < left else -1


def cuts(generator, total, sizes, widest=None):
  """Lengths drawn from [least, most] filling total; with widest, up to so many times the most, the smaller the more often."""
  marks = [0.0]
  while total - marks[-1] > sizes[0]:
    marks.append(marks[-1] + (generator.uniform(*sizes) if widest is None else math.exp(generator.uniform(math.log(sizes[0]), math.log(sizes[1] * widest)))))
  if len(marks) == 1:
    return numpy.array([0.0, total])
  marks = numpy.array(marks)
  return marks * total / marks[-1]


def stations(generator, total, shape):
  """The upright lines of the face, from one end to the other: each one's distance along, its column, how far it stands out of the crack
  beside it (0) to its column's face (1), and its block, -1 in a crack or a joint; and how many blocks there are."""
  marks, column, face, block, count = [], [], [], [], 0
  edges = cuts(generator, total, shape["column"]["width"], widestColumn)

  def mark(place, share, index, piece):
    marks.append(place)
    face.append(share)
    column.append(index)
    block.append(piece)

  for index, (start, end) in enumerate(zip(edges, edges[1:])):
    width = end - start
    near, far = (generator.uniform(0.6, 1.5) * shape["column"]["edge"] * width for _ in range(2))
    mark(start, 0.0, index, -1)
    joints = start + near + cuts(generator, width - near - far, shape["block"]["width"])
    for place, (left, right) in enumerate(zip(joints, joints[1:])):
      lip = jointShare * (right - left)
      if place:
        mark(left, 1.0, index, -1)
      # A column's face bows out in its middle blocks.
      share = generator.uniform(0.85, 1.35) if 0 < place < len(joints) - 2 else generator.uniform(0.75, 1.0)
      mark(left + lip, share, index, count)
      mark(right - lip, share * generator.uniform(0.94, 1.06), index, count)
      count += 1
  mark(edges[-1], 0.0, len(edges) - 2, -1)
  return numpy.array(marks), numpy.array(column), numpy.array(face), numpy.array(block), count


class LoopBacking:
  """What stands behind the face of a butte: its own rock, the face running all round it and its crest in to the middle."""
  side = None

  def __init__(self, definition):
    outline = numpy.array(definition["outline"], dtype=float)
    self.points, self.normals, self.along = resampled(numpy.vstack([outline, outline[:1]]), lineStep)
    # Eased across the corner where the loop closes as at every other.
    self.normals[0] = self.normals[-1] = self.normals[0] + self.normals[-1]
    x, y = self.points[:-1, 0], self.points[:-1, 1]
    turned = float(numpy.dot(x, numpy.roll(y, -1)) - numpy.dot(y, numpy.roll(x, -1)))
    if turned > 0:
      self.normals = -self.normals
    self.middle = self.points[:-1].mean(axis=0)

  def meet(self, marks, plan, normal):
    self.plan = plan
    return numpy.zeros(len(marks))

  def ends(self, marks, total):
    return numpy.full(len(marks), math.inf)

  def setBack(self, index, height):
    return 0.0

  def rimHeight(self, index):
    return math.inf

  def crestEnd(self, index, level):
    return (*(self.plan[index] + 0.55 * (self.middle - self.plan[index])), level + 1.5)


class WallBacking:
  """What stands behind a cliff's face: the ground's own wall, which the face follows a little before it, goes back into at its ends, and
  runs its crest back into."""

  def __init__(self, definition, wall):
    self.points, normals, self.along = resampled(definition["path"], lineStep)
    bottom, top = definition["bottom"], definition["top"]
    self.wall, self.ledge = wall, definition["shape"]["ledge"]
    side = definition["side"]
    if side is None:
      wallSide(wall, self.points, normals, bottom + 0.3 * (top - bottom))
      # A line a little inside the slope sees the slope's back nearest: the rock stands where the ground rises.
      side = risingSide(wall.ground, definition["path"])
    self.side = {"right": 1, "left": -1}[side]
    self.normals = normals * self.side
    self.heights = numpy.linspace(bottom + 4, top - 2, 9)
    self.runs = numpy.full((len(self.points), len(self.heights)), wallReach)
    for row, point in enumerate(self.points):
      for level, height in enumerate(self.heights):
        hit = wall.cast((*point, height), (*self.normals[row], 0), wallReach)
        if hit is not None:
          self.runs[row, level] = hit[0]
    if (self.runs.min(axis=1) >= wallReach).mean() > 0.3:
      raise ValueError("A third of the line faces no wall between bottom and top; shorten it or set the heights")

  def meet(self, marks, plan, normal):
    """How far from the line the face stands at each mark: on the nearest of the wall it covers, eased along so a dent in the ground is
    no dent in the rock."""
    self.plan, self.normal = plan, normal
    nearest, reach = self.runs.min(axis=1), 7
    padded = numpy.pad(nearest, reach, mode="edge")
    base = numpy.array([padded[index:index + 2 * reach + 1].min() for index in range(len(nearest))])
    padded = numpy.pad(base, reach, mode="edge")
    base = numpy.array([padded[index:index + 2 * reach + 1].mean() for index in range(len(base))])
    base = numpy.minimum(base, nearest) - wallGap
    interpolate = lambda values: numpy.interp(marks, self.along, values)
    self.stand = interpolate(base)
    self.rim = interpolate(numpy.where(self.runs[:, -1] < wallReach, self.runs[:, -1], base + wallGap))
    wallRuns = numpy.stack([interpolate(self.runs[:, level]) for level in range(len(self.heights))], axis=1)
    # A look meets nothing above the rim, or land beyond it, and under the slope a traced line may stand on: the lean there is what it
    # was below, none at the foot.
    leans = numpy.maximum(wallRuns - self.stand[:, None], 0)
    met = numpy.stack([interpolate((self.runs[:, level] < wallReach).astype(float)) for level in range(len(self.heights))], axis=1) > 0.99
    leans[:, 0] = numpy.where(met[:, 0], leans[:, 0], 0)
    for level in range(1, len(self.heights)):
      leans[:, level] = numpy.where(met[:, level], numpy.maximum(leans[:, level], leans[:, level - 1]), leans[:, level - 1])
    reach = 9
    padded = numpy.pad(leans, ((reach, reach), (0, 0)), mode="edge")
    self.leans = numpy.stack([padded[index:index + 2 * reach + 1].min(axis=0) for index in range(len(leans))])
    return self.stand

  def ends(self, marks, total):
    return numpy.minimum(marks, total - marks)

  def setBack(self, index, height):
    """How far back of the foot a bed whose foot is at height stands, for the wall's lean."""
    return max(0.0, float(numpy.interp(height, self.heights, self.leans[index])) - self.ledge)

  def rimHeight(self, index):
    """The ground's height a little behind the wall's rim."""
    height = self.wall.heightUnder(*(self.plan[index] + self.normal[index] * (self.rim[index] + 3 * crestTuck)), skyHeight, 1e5)
    return math.inf if height is None else height

  def crestEnd(self, index, level):
    """Where the crest meets the rock behind: in the wall at its own height or, where the wall ends lower, down in the ground there."""
    back = self.wall.cast((*self.plan[index], level - 1), (*self.normal[index], 0), wallReach)
    at = self.plan[index] + self.normal[index] * ((self.rim[index] if back is None else back[0]) + crestTuck)
    ground = self.wall.heightUnder(*at, skyHeight, 1e5)
    return (*at, level - 1.5 if ground is None else min(level - 1.5, ground - 2.0))


def buildFace(definition, ground):
  """The cliff's vertices, its faces, each face's bed, and what it had to give way to."""
  shape = definition["shape"]
  generator = random.Random(definition["seed"])
  bottom, top = definition["bottom"], definition["top"]
  if not top - bottom >= 20:
    raise ValueError(f"A cliff is at least 20 tall, got bottom {bottom} and top {top}")
  wall = Wall(ground)
  loop = definition["outline"] is not None
  backing = LoopBacking(definition) if loop else WallBacking(definition, wall)
  points, normals, along = backing.points, backing.normals, backing.along
  total = along[-1]
  marks, columnOf, faceShare, blockOf, blockCount = stations(generator, total, shape)
  columnCount = columnOf.max() + 1
  masses = cuts(generator, total, shape["buttress"]["length"])
  massOut = numpy.array([generator.uniform(0.0, 1.0) for _ in range(len(masses))]) * shape["buttress"]["out"]
  massDrop = numpy.array([generator.uniform(0.0, 1.0) for _ in range(len(masses))]) * shape["crest"]["drop"]
  columnMiddle = numpy.array([marks[columnOf == index].mean() for index in range(columnCount)])
  massOf = numpy.clip(numpy.searchsorted(masses, columnMiddle) - 1, 0, len(masses) - 1)
  columnOut = numpy.array([generator.uniform(-0.35, 0.65) for _ in range(columnCount)]) * shape["column"]["out"]
  columnDrop = massDrop[massOf] + numpy.array([generator.uniform(0, 1) for _ in range(columnCount)]) * shape["crest"]["drop"] / 3
  columnTop = numpy.maximum(top - columnDrop, bottom + 0.45 * (top - bottom))
  beds = bottom + cuts(generator, top - bottom, shape["bed"]["height"])
  bedStep = {(column, bed): generator.uniform(-1, 1) * shape["bed"]["step"] for column in range(columnCount) for bed in range(len(beds) - 1)}
  bedShift = numpy.array([generator.uniform(-0.12, 0.12) for _ in range(columnCount)])
  # Blocks: how far each stands in or out bed by bed, its beds' joints off its neighbours', and its top broken lower.
  blockStep = numpy.array([[generator.uniform(-1, 1) * shape["block"]["step"] for _ in range(len(beds) - 1)] for _ in range(blockCount)])
  blockShift = numpy.array([generator.uniform(-0.1, 0.1) for _ in range(blockCount)])
  blockDrop = numpy.array([generator.uniform(0, 1) ** 2 for _ in range(blockCount)]) * shape["crest"]["drop"] / 3
  pinnacle = {column: generator.uniform(0.5, 1.0) * shape["crest"]["over"] for column in range(1, columnCount - 1) if generator.random() < pinnacleShare}
  columnWidth = numpy.array([numpy.ptp(marks[columnOf == index]) for index in range(columnCount)])
  # A pinnacle no taller than it is wide: a thinner one is a pole.
  pinnacle = {column: min(over, columnWidth[column]) for column, over in pinnacle.items()}
  cleft = {column: generator.uniform(*cleftFall) for column in range(1, columnCount - 1) if generator.random() < cleftShare and column not in pinnacle}

  interpolate = lambda values: numpy.interp(marks, along, values)
  plan = numpy.stack([interpolate(points[:, 0]), interpolate(points[:, 1])], axis=1)
  normal = numpy.stack([interpolate(normals[:, 0]), interpolate(normals[:, 1])], axis=1)
  normal /= numpy.linalg.norm(normal, axis=1, keepdims=True)
  stand = backing.meet(marks, plan, normal)
  if loop:
    # The loop's last line is its first again.
    columnOf[-1] = columnOf[0]
    massOut[-2] = massOut[0]
  rows, held = [], set()
  for bed, (low, high) in enumerate(zip(beds, beds[1:])):
    groove = min(0.16 * (high - low), 6.0)
    rows += [(bed, low + (groove * 0.4 if bed else 0), 1.0), (bed, high - groove, 1.0), (bed, high - groove * 0.25, 0.0)]
  span = top - bottom
  massMiddle = (masses[:-1] + masses[1:]) / 2
  grid = numpy.zeros((len(marks), len(rows) + 1, 3))
  # At its ends, and either side of a way through the wall or a stretch without a floor of its own, the rock comes down to the ground.
  low, high = plan.min(axis=0) - wallReach, plan.max(axis=0) + wallReach
  near = lambda corners: (numpy.max(corners, axis=0)[:2] >= low).all() and (numpy.min(corners, axis=0)[:2] <= high).all()
  ways = [way for way in openings(ground, wall) if near(way[0])]
  plots = [corners for corners in (bridgeHousing.footprint(plot, 4.0) for plot in bridgeHousing.plotObjects()) if near(corners)]
  fronts = [(front, -math.inf if low < bottom + frontRise else low, high) for front, low, high in frontages() if near(front)]
  clear = numpy.array([wayDistance(ways, plan[index] + normal[index] * stand[index], bottom, top) for index in range(len(marks))]) - wayMargin
  floors = [None] * len(marks)
  if not loop:
    # Looked for from the sky: on a sloping wall the line may stand higher than the bottom, and a look from there starts in the ground.
    floors = [wall.heightUnder(*(plan[index] + normal[index] * (stand[index] - 12)), skyHeight, 1e5) for index in range(len(marks))]
    bare = numpy.array([floor is None or floor < bottom - deepestFloor for floor in floors])
    if bare.any():
      clear = numpy.minimum(clear, numpy.abs(marks[:, None] - marks[bare][None]).min(axis=1) - 1.0)
  taper = numpy.clip(numpy.minimum(backing.ends(marks, total), numpy.inf if loop else clear) / endRun, 0, 1)
  taper = taper * taper * (3 - 2 * taper)
  # A column comes down whole, so the end of a cliff is steps of rock.
  columnTaper = numpy.array([taper[columnOf == column].mean() for column in range(columnCount)])
  # The land behind, column by column and eased over the next ones: a gap in a narrow rim lowers no column alone, which would leave its
  # neighbours standing as fins.
  behind = numpy.array([backing.rimHeight(index) for index in range(len(marks))])
  columnRim = numpy.array([numpy.median(behind[columnOf == column]) for column in range(columnCount)])
  columnRim = numpy.array([numpy.median(columnRim[max(0, column - 2):column + 3]) for column in range(columnCount)])
  # Plots on the land behind the rim: the crest ends before them and stands no higher than their ground, or it would roof them.
  high = [] if loop else [(corners, plot.matrix_world.translation.z) for plot in bridgeHousing.plotObjects() if plot.matrix_world.translation.z > bottom + 0.4 * (top - bottom) for corners in [bridgeHousing.footprint(plot, 5.0)] if near(corners)]
  limits = [crestLimit(high, plan[index] + normal[index] * stand[index], normal[index], backing.rim[index] - stand[index]) if high else None for index in range(len(marks))]
  columnLevel = {column: min(limits[index][1] for index in range(len(marks)) if columnOf[index] == column and limits[index] is not None) for column in {int(columnOf[index]) for index in range(len(marks)) if limits[index] is not None}}
  opened = clear <= 0
  if loop and opened.any():
    raise ValueError(f"A graded way or a cave runs into the butte near {[round(float(value)) for value in plan[int(opened.argmax())]]}; draw it clear of them")
  shoulder = numpy.array([generator.uniform(0, 1) for _ in range(len(marks))]) * 0.4 * shape["column"]["out"]
  if loop:
    shoulder[-1] = shoulder[0]
  for index, mark in enumerate(marks):
    column = columnOf[index]
    setBacks = [backing.setBack(index, low) for low in beds[:-1]]
    # Where a loop closes, its first line and its last stand between the same two blocks.
    sides = (1, len(marks) - 2) if loop and index in (0, len(marks) - 1) else (index - 1, index + 1)
    block, beside = blockOf[index], [blockOf[place] for place in sides if 0 <= place < len(marks) and blockOf[place] >= 0]
    tall = min(columnTop[column], columnRim[column] + overRim)
    if column in pinnacle and math.isfinite(columnRim[column]):
      tall = max(tall, min(columnRim[column], top) + pinnacle[column])
    tall -= cleft.get(column, 0.0) * (tall - bottom)
    tall = min(tall, columnLevel.get(column, math.inf))
    highest = bottom + (tall - bottom) * columnTaper[column]
    # A joint follows the blocks beside it.
    shift = bedShift[column] + (blockShift[block] if block >= 0 else numpy.mean([blockShift[one] for one in beside]) if beside else 0.0)
    broken = blockDrop[block] if block >= 0 else max((blockDrop[one] for one in beside), default=0.0)
    for row, (bed, height, proud) in enumerate(rows):
      z = height + shift * (beds[bed + 1] - beds[bed]) * (0 if row == 0 or bed == len(beds) - 2 else 1)
      if row:
        z = max(z, grid[index, row - 1, 2] + 0.1)
      share = numpy.clip((z - bottom) / span, 0, 1)
      out = numpy.interp(mark, massMiddle, massOut[:-1])
      # A buttress thins upward, so its top is a shoulder and not a slab.
      out *= 1 - 0.45 * share
      out += faceShare[index] * (shape["column"]["out"] + columnOut[column] + bedStep[column, bed]) - (1 - proud) * shape["bed"]["groove"] * (0.4 + 0.6 * faceShare[index])
      if faceShare[index] > 0:
        out += blockStep[block, bed] if block >= 0 else min((blockStep[one, bed] for one in beside), default=0.0) - jointDepth
      out += shape["batter"] * (top - z)
      if share < shape["apron"]:
        out += shape["apronOut"] * (1 - share / shape["apron"]) ** 1.6 * (0.5 + 0.5 * faceShare[index])
      out = max(out, 0.0) * (0.12 if column in cleft else 1.0)
      while out > 0.5 and any(bridgeSweep.insideOutline(*(plan[index] + normal[index] * (stand[index] - out)), plot) for plot in plots):
        out *= 0.6
        held.add(index)
      run = stand[index] + setBacks[bed] - out
      # A column's shoulders round off under its top, so the crest breaks as rock does and not as a battlement.
      crest = highest - broken - (1 - min(faceShare[index], 1.0)) * 0.35 * shape["column"]["out"] - shoulder[index]
      if row and grid[index, row - 1, 2] >= crest:
        grid[index, row] = grid[index, row - 1]
        continue
      grid[index, row] = (*(plan[index] + normal[index] * run), min(z, crest))
    # The crest runs back into the rock behind from the height its column ends at.
    grid[index, len(rows)] = backing.crestEnd(index, crest)
    if limits[index] is not None:
      back, level = limits[index]
      grid[index, len(rows)] = (*(plan[index] + normal[index] * (stand[index] + back)), min(crest, level) - 1.5)
  # In a tight corner the lines of the face cross as they stand out from it; a point that falls behind the one before it stays with it.
  tangent = numpy.stack([-normal[:, 1], normal[:, 0]], axis=1)
  if ((plan[1:] - plan[:-1]) * tangent[1:]).sum() < 0:
    tangent = -tangent
  for row in range(len(rows)):
    for index in range(1, len(marks) - (1 if loop else 0)):
      if numpy.dot(grid[index, row, :2] - grid[index - 1, row, :2], tangent[index]) < 0:
        grid[index, row, :2] = grid[index - 1, row, :2]
  makeRoom(grid, fronts, plan, normal, stand, floors)
  # Every foot goes down into the ground under it and under its neighbours, so no edge of it hangs.
  grounds = [wall.heightUnder(*grid[index, 0, :2], bottom + 40, 40 + footReach) for index in range(len(marks))]
  for index in range(len(marks)):
    beside = [height for height in grounds[max(0, index - 1):index + 2] if height is not None]
    grid[index, 0, 2] = (min(min(beside), bottom + 20) if beside else bottom - footReach) - footSink
  vertexCount = grid.shape[1]
  faces, bedOfFace = [], []
  flat = grid.reshape(-1, 3)
  for index in range(len(marks) - 1):
    if opened[index] or opened[index + 1]:
      continue
    for row in range(vertexCount - 1):
      corners = [index * vertexCount + row, (index + 1) * vertexCount + row, (index + 1) * vertexCount + row + 1, index * vertexCount + row + 1]
      for triangle in ((corners[0], corners[1], corners[2]), (corners[0], corners[2], corners[3])):
        a, b, c = flat[list(triangle)]
        if numpy.linalg.norm(numpy.cross(b - a, c - a)) > 0.5 and not (ways and onAWay(ways, (a + b + c) / 3)):
          faces.append(triangle)
          bedOfFace.append("crest" if row == vertexCount - 2 else rows[row][0])
  if loop:
    rim = [index * vertexCount + vertexCount - 1 for index in range(len(marks))]
    summit = len(flat)
    flat = numpy.vstack([flat, [*flat[rim[:-1], :2].mean(axis=0), float(numpy.median(flat[rim[:-1], 2])) + 3]])
    faces += [(first, second, summit) for first, second in zip(rim, rim[1:])]
    bedOfFace += ["crest"] * (len(rim) - 1)
  if not faces:
    raise ValueError("Nothing of the cliff is left: along its whole line the ground is far under its bottom, or a way runs through")
  # Faces look out of the rock, toward the line.
  a, b, c = (flat[numpy.array(faces)[:, corner]] for corner in range(3))
  outward = -(normal[numpy.minimum(numpy.array(faces)[:, 0] // vertexCount, len(marks) - 1)])
  if (numpy.cross(b - a, c - a)[:, :2] * outward).sum() < 0:
    faces = [(first, third, second) for first, second, third in faces]
  return flat, faces, bedOfFace, {"side": {None: None, 1: "right", -1: "left"}[backing.side], "beds": [round(float(height), 1) for height in beds], "heldOffPlots": len(held), "openedForWays": int(opened.sum()), "columns": int(columnCount), "length": round(float(total))}


def faceProjection(vertices, faces, repeat):
  """Texture coordinates laid on each face as a box projection: along the world by its facing, up by height, so beds in the texture stay
  level across columns."""
  coordinates = numpy.empty((len(faces) * 3, 2))
  corners = vertices[numpy.array(faces)]
  normals = numpy.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
  dominant = numpy.abs(normals).argmax(axis=1)
  first = numpy.where(dominant[:, None] == 0, corners[..., 1], corners[..., 0])
  second = numpy.where(dominant[:, None] == 2, corners[..., 1], corners[..., 2])
  coordinates[:, 0], coordinates[:, 1] = first.ravel() / repeat, second.ravel() / repeat
  return coordinates


def requireBands(bands, material):
  """The materials by height: [(from height, material)], the face's own from the bottom, and the crest's."""
  chosen = [(-math.inf, material)] + sorted((float(band["from"]), band["material"]) for band in bands or [])
  for _, name in chosen:
    if bpy.data.materials.get(name) is None:
      raise ValueError(f"No material named '{name}'")
  return chosen


cliffDefaults = {"ground": "ground", "side": None, "bands": None, "crestMaterial": None, "worldUnitsPerRepeat": 90.0, "seed": 0}


def cliffDefinition(name, existing, given):
  """What a cliff is built from: what is given, else what it was built from before, else the defaults."""
  stored = {} if existing is None else json.loads(existing[cliffProperty])
  if stored.get("outline") is not None:
    stored["path"] = {"outline": stored["outline"]}
  stored.pop("outline", None)
  if "path" in given:
    # Another line has its wall on a side of its own.
    stored.pop("side", None)
  shape = requireShape(given.get("shape"), requireShape(stored.get("shape"), defaultShape))
  spec = cliffDefaults | stored | given
  missing = sorted({"path", "bottom", "top", "material"} - set(spec))
  if missing:
    raise ValueError(f"A new cliff needs its {', '.join(missing)}; '{name}' was not built before")
  if spec["side"] not in (None, "left", "right"):
    raise ValueError(f"side is left or right of the line as drawn, or none to find the wall, got {spec['side']!r}")
  if spec["worldUnitsPerRepeat"] <= 0:
    raise ValueError(f"worldUnitsPerRepeat must be positive, got {spec['worldUnitsPerRepeat']}")
  path, outline, side = spec["path"], None, spec["side"]
  if isinstance(path, dict) and set(path) == {"outline"}:
    outline, path = [[float(x), float(y)] for x, y in path["outline"]], None
    if len(outline) < 3:
      raise ValueError("A butte's outline is at least three [x, y] points round its foot")
  elif isinstance(path, dict):
    ground = bridgeMeshAccess.requireMeshObject(spec["ground"])
    path = traceFoot(ground, path)
    side = side or risingSide(ground, path)
  else:
    path = [[float(x), float(y)] for x, y in path]
  return spec | {"path": path, "outline": outline, "side": side, "bottom": float(spec["bottom"]), "top": float(spec["top"]), "shape": shape}


def crestLimit(plots, start, normal, rim):
  """Where the crest over a line of the face must end for the first plot on the land behind it: (how far back, the plot's level), or
  None where it runs over none."""
  for run in numpy.arange(0.0, rim + crestTuck + 4.0, 4.0):
    for corners, level in plots:
      if bridgeSweep.insideOutline(*(start + normal * run), corners):
        return max(run - 4.0, 0.0), level
  return None


def makeRoom(grid, fronts, plan, normal, stand, floors):
  """Leave the rock out where a front of buildings stands: below the front's top the face goes back past it into the rock, square at the
  front's two ends, and over it the rock hangs out as it would."""
  # The front over each line of the face, wherever it lies near the wall there.
  over = []
  for index in range(len(plan)):
    reach = [plan[index] + normal[index] * (stand[index] + run) for run in numpy.linspace(-frontReach, frontReach, 13)]
    over.append(next(((low, high) for front, low, high in fronts if any(bridgeSweep.insideOutline(*point, front) for point in reach)), None))
  # The last row runs back into the rock behind and stays.
  for index in [index for index, held in enumerate(over) if held is not None]:
    low, high = over[index]
    # A front that stands on the floor before this cliff clears it to its foot, or rows left out under the front would tie back through it.
    if floors[index] is not None and floors[index] > low - frontRise / 2:
      low = -math.inf
    # Beside open rock the face turns straight in from its neighbour's own line.
    beside = next((neighbour for neighbour in (index - 1, index + 1) if 0 <= neighbour < len(over) and over[neighbour] is None), index)
    back = plan[beside] + normal[beside] * (stand[beside] + frontReach)
    rows = [row for row in range(grid.shape[1] - 1) if low <= grid[index, row, 2] < high]
    if rows == [0]:
      # The lowest bed is taller than the front: its upper edge comes down to the front's top, or the face would slant out across it.
      rows = [0, 1]
    # What little of a bed is left over the front's top goes back with the rest, or it would hang there as a slab.
    while rows and rows[-1] + 1 < grid.shape[1] - 1 and grid[index, rows[-1] + 1, 2] < high + thinnestBed:
      rows.append(rows[-1] + 1)
    for row in rows:
      grid[index, row, :2] = back
    if rows:
      grid[index, rows, 2] = numpy.minimum(grid[index, rows, 2], high)
      grid[index, rows[-1], 2] = high
      for row in range(rows[-1] + 1, grid.shape[1] - 1):
        share = (grid[index, row, 2] - high) / vaultRise
        if share < 1:
          grid[index, row, :2] = back + (grid[index, row, :2] - back) * max(share, 0.0) ** 0.6


def frontages():
  """The fronts of buildings standing against rock, as (outline, bottom, top)."""
  found = []
  for owner in bpy.context.scene.objects:
    if bridgeMeshAccess.frontageProperty in owner:
      record = json.loads(owner[bridgeMeshAccess.frontageProperty])
      found.append((numpy.array(record["outline"]), record["floor"] - record["foot"], record["top"] + frontHeadroom))
  return found


def buildCliff(name, given):
  """Build a cliff, or build again the one of that name with what is given changed."""
  existing = bpy.data.objects.get(name)
  if existing is not None and cliffProperty not in existing:
    raise ValueError(f"'{name}' is an object of another kind")
  definition = cliffDefinition(name, existing, given)
  groundObject = bridgeMeshAccess.requireMeshObject(definition["ground"])
  material, bands, crestMaterial, worldUnitsPerRepeat = (definition[key] for key in ("material", "bands", "crestMaterial", "worldUnitsPerRepeat"))
  chosen = requireBands(bands, material)
  names = [band[1] for band in chosen] + ([] if crestMaterial is None else [crestMaterial])
  if crestMaterial is not None:
    requireBands(None, crestMaterial)
  vertices, faces, bedOfFace, report = buildFace(definition, groundObject)
  mesh = bpy.data.meshes.new(name)
  mesh.from_pydata(vertices.tolist(), [], faces)
  slots = {slot: index for index, slot in enumerate(dict.fromkeys(names))}
  for slot in slots:
    mesh.materials.append(bpy.data.materials[slot])
  beds = report["beds"]
  indices = []
  for bed, face in zip(bedOfFace, faces):
    if bed == "crest":
      a, b, c = vertices[list(face)]
      across = numpy.cross(b - a, c - a)
      height = (a[2] + b[2] + c[2]) / 3
      level = crestMaterial is not None and across[2] > levelCrest * numpy.linalg.norm(across)
      indices.append(slots[crestMaterial if level else [slot for start, slot in chosen if start <= height][-1]])
    else:
      a, b, c = vertices[list(face)]
      across = numpy.cross(b - a, c - a)
      if crestMaterial is not None and across[2] > levelCrest * numpy.linalg.norm(across):
        # The top of a ledge.
        indices.append(slots[crestMaterial])
        continue
      middle = (beds[bed] + beds[bed + 1]) / 2
      indices.append(slots[[slot for height, slot in chosen if height <= middle][-1]])
  mesh.polygons.foreach_set("material_index", indices)
  layer = mesh.uv_layers.new(name="UVMap")
  layer.data.foreach_set("uv", faceProjection(vertices, faces, worldUnitsPerRepeat).astype(numpy.float32).ravel())
  mesh.shade_flat()
  if existing is None:
    cliff = bpy.data.objects.new(name, mesh)
    bridgeObjects.targetCollection(bridgeExport.terrainCollectionName).objects.link(cliff)
  else:
    cliff, old = existing, existing.data
    cliff.data = mesh
    if old.users == 0:
      bpy.data.meshes.remove(old)
  cliff[cliffProperty] = json.dumps(definition)
  bpy.context.view_layer.update()
  return {"name": cliff.name, "triangles": len(faces), "length": report.pop("length"), "rebuilt": existing is not None} | report


def getCliffs():
  return {"cliffs": [{"name": owner.name, "triangles": len(owner.data.polygons)} | json.loads(owner[cliffProperty]) for owner in bpy.context.scene.objects if cliffProperty in owner]}


commands = {
  "buildCliff": (buildCliff, True),
  "getCliffs": (getCliffs, False),
}
