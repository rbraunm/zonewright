"""What would close the zone's traps, the places players get into and cannot leave, as the lanes map them (playerReach): over every hole seen
from the sky a surface hung between the hole's rims, nowhere lower than all that is round it, so whoever lands on it walks off at its
lowest rim; and across every gap under rock an upright wall."""
import numpy

import playerReach

# Across a hole wider than a crack (this far from its rim at its middle), a rim that is a wall is met low: at most so far over the lowest
# rim within so far of it.
crackHalf, rimClimb, rimReach = 6, 8.0, 20
# A gap's wall goes this far under its floors and over its ceiling, and no higher than this over its floor; one lower than this holds
# every body out.
wallPast, wallHeight, leastGap = 1.0, 40.0, 4.5
# Smaller holes than this many columns let no one in.
leastColumns = 4
settled, mostRounds = 0.01, 6000
aroundFour = [(1, 0), (-1, 0), (0, 1), (0, -1)]
aroundEight = [(dz, dx) for dz in (-1, 0, 1) for dx in (-1, 0, 1) if dz or dx]


def trapNodes(lanes, least):
  """Which of the lanes' shared nodes shut some body group in, in traps of at least `least` in area."""
  shut = None
  for lane in lanes.values():
    mine = (lane.read("state") & playerReach.trapState) != 0
    shut = numpy.zeros(len(mine), dtype=bool) if shut is None else shut
    chosen = numpy.flatnonzero(mine)
    if not len(chosen):
      continue
    columns = numpy.searchsorted(lane.read("columnStart"), chosen, side="right") - 1
    x, z = lane.columnPlaces(columns)
    numbered = playerReach.groups(lane, x.astype(numpy.int64), z.astype(numpy.int64))
    shut[chosen[numpy.bincount(numbered)[numbered] * lane.cellSize ** 2 >= least]] = True
  return shut


def joined(mask):
  """The connected parts of a grid's marked cells, corners touching, largest first, each [[row, column], ...]."""
  left, parts = mask.copy(), []
  for start in numpy.argwhere(mask).tolist():
    if not left[tuple(start)]:
      continue
    left[tuple(start)] = False
    cells = [tuple(start)]
    for row, column in cells:
      for down, across in aroundEight:
        other = (row + down, column + across)
        if 0 <= other[0] < mask.shape[0] and 0 <= other[1] < mask.shape[1] and left[other]:
          left[other] = False
          cells.append(other)
    parts.append(numpy.array(cells))
  return sorted(parts, key=len, reverse=True)


def halfWidths(hole):
  """How far each of the hole's cells lies from its rim, in cells."""
  left, away = hole.copy(), numpy.zeros(hole.shape, dtype=int)
  while left.any():
    away += left
    padded = numpy.pad(left, 1)
    left = left & padded[:-2, 1:-1] & padded[2:, 1:-1] & padded[1:-1, :-2] & padded[1:-1, 2:]
  return away


def hung(hole, rim, met):
  """Heights over the hole's cells, each the mean of its neighbours, held at the rim to what is met there."""
  live = hole | rim
  heights = numpy.where(live, met[rim].mean(), 0.0)
  heights[rim] = met[rim]
  padded = numpy.pad(live, 1).astype(float)
  sides = lambda grid: grid[:-2, 1:-1] + grid[2:, 1:-1] + grid[1:-1, :-2] + grid[1:-1, 2:]
  beside = numpy.maximum(sides(padded), 1)
  for _ in range(mostRounds):
    eased = sides(numpy.pad(heights * live, 1)) / beside
    moved = numpy.abs(eased[hole] - heights[hole]).max()
    heights[hole] = eased[hole]
    if moved < settled:
      break
  return heights


def openHoles(lanes, least):
  """The holes seen from the sky whose floor is a trap's: {"rim", "cells": [[x, y, height], ...], "area", "deepest", "center"}, the
  largest first. A trap with rock over all of it has no hole here."""
  lane = next(iter(lanes.values()))
  start, low = lane.read("columnStart").astype(numpy.int64), lane.read("low")
  filled = numpy.flatnonzero(start[1:] > start[:-1])
  top = start[filled + 1] - 1
  x, z = lane.columnPlaces(filled)
  heights = numpy.full((lane.columnsZ, lane.columnsX), numpy.nan)
  heights[z, x] = lane.height(low[top])
  mask = numpy.zeros(heights.shape, dtype=bool)
  mask[z, x] = trapNodes(lanes, least)[top]
  found = []
  for cells in joined(mask):
    if len(cells) < leastColumns:
      break
    corner = numpy.maximum(cells.min(axis=0) - 2, 0)
    size = cells.max(axis=0) + 3 - corner
    here = heights[corner[0]:corner[0] + size[0], corner[1]:corner[1] + size[1]]
    hole = numpy.zeros(here.shape, dtype=bool)
    hole[tuple((cells - corner).T)] = True
    padded, rim = numpy.pad(hole, 1), numpy.zeros(here.shape, dtype=bool)
    # Side by side only: corner to corner may reach through a sheer face, down to the floor before it.
    for down, across in aroundFour:
      rim |= padded[1 + down:1 + down + here.shape[0], 1 + across:1 + across + here.shape[1]]
    rim &= ~hole & ~numpy.isnan(here)
    if not rim.any():
      continue
    places, over = numpy.argwhere(rim), here[rim]
    met, middles = numpy.zeros(here.shape), numpy.argwhere(halfWidths(hole) > crackHalf)
    for index in range(0, len(places), 500):
      apart = numpy.abs(places[index:index + 500, None] - places[None]).max(axis=2)
      lowest = numpy.where(apart * lane.cellSize <= rimReach, over[None], numpy.inf).min(axis=1)
      wide = numpy.zeros(len(apart), dtype=bool)
      if len(middles):
        wide = numpy.abs(places[index:index + 500, None] - middles[None]).max(axis=2).min(axis=1) <= 2 * crackHalf
      # A crack is filled as high as most of the rim near a place stands: up a lone high rim it would stand as a pole.
      usual = numpy.nanmedian(numpy.where(apart * lane.cellSize <= rimReach, over[None], numpy.nan), axis=1)
      met[tuple(places[index:index + 500].T)] = numpy.minimum(over[index:index + 500], numpy.where(wide, lowest, usual) + rimClimb)
    surface = hung(hole, rim, met)

    def points(chosen):
      rows, columns = numpy.nonzero(chosen)
      planX = lane.origin[2] + (rows + corner[0] + 0.5) * lane.cellSize
      planY = lane.origin[0] + (columns + corner[1] + 0.5) * lane.cellSize
      return numpy.stack([planX, planY, surface[chosen]], axis=1)

    inner = points(hole)
    found.append({
      "rim": points(rim).round(2).tolist(), "cells": inner.round(2).tolist(), "area": round(len(inner) * lane.cellSize ** 2, 1),
      "deepest": round(float((surface[hole] - here[hole]).max()), 1), "center": inner[numpy.linalg.norm(inner[:, :2] - inner[:, :2].mean(axis=0), axis=1).argmin()].round(1).tolist(),
    })
  return found


def gapEdges(lanes, least):
  """Where a body steps from floor it can leave into a trap under rock: [side of the column (0 to 3), x, z, bottom, top], the sides as
  aroundFour's."""
  lane = next(iter(lanes.values()))
  start, low, high = lane.read("columnStart").astype(numpy.int64), lane.read("low").astype(numpy.int64), lane.read("high").astype(numpy.int64)
  shut, edges = trapNodes(lanes, least), []
  for one in lanes.values():
    state = one.read("state")
    mine = ((state & playerReach.trapState) != 0) & shut
    free = ((state & playerReach.reachedState) != 0) & ((state & playerReach.trapState) == 0)
    trap = numpy.flatnonzero(mine)
    columns = numpy.searchsorted(start, trap, side="right") - 1
    covered = trap != start[columns + 1] - 1
    trap, columns = trap[covered], columns[covered]
    x, z = (places.astype(numpy.int64) for places in lane.columnPlaces(columns))
    for side, (down, across) in enumerate(aroundFour):
      beside = lane.tileCells ** 2 * ((z + down) // lane.tileCells * lane.tilesX + (x + across) // lane.tileCells) + (z + down) % lane.tileCells * lane.tileCells + (x + across) % lane.tileCells
      for layer in range(int(numpy.diff(start).max())):
        other = start[beside] + layer
        there = other < start[beside + 1]
        if not there.any():
          break
        a, t = other[there], trap[there]
        floor, ceiling = numpy.maximum(low[a], low[t]), numpy.minimum(high[a], high[t])
        passes = free[a] & ((ceiling - floor) * lane.cellHeight >= leastGap)
        bottom = lane.height(numpy.minimum(low[a], low[t])[passes]) - wallPast
        top = numpy.minimum(lane.height(ceiling[passes]) + wallPast, lane.height(floor[passes]) + wallHeight)
        edges.append(numpy.stack([numpy.full(passes.sum(), side), x[there][passes], z[there][passes], bottom, top], axis=1))
  return numpy.unique(numpy.concatenate(edges), axis=0) if edges else numpy.zeros((0, 5))


def openGaps(lanes, least):
  """The gaps under rock that lead into traps, each {"walls": [[x1, y1, x2, y2, bottom, top], ...], "length", "center"}, the longest first:
  upright pieces along the columns' sides, those in line and at about one height as one."""
  lane, runs = next(iter(lanes.values())), {}
  for side, x, z, bottom, top in gapEdges(lanes, least).tolist():
    down, across = aroundFour[int(side)]
    # The line the side lies on, and where along it: sides across zone x run along zone y.
    key = (0, z + max(down, 0)) if down else (1, x + max(across, 0))
    runs.setdefault(key, []).append([x if down else z, bottom, top])
  walls = []
  for (kind, line), pieces in runs.items():
    pieces.sort()
    current = None
    for at, bottom, top in pieces:
      if current is not None and at <= current[1] + 1 and bottom < current[3] and top > current[2]:
        current[1], current[2], current[3] = at, min(current[2], bottom), max(current[3], top)
        continue
      current = [at, at, bottom, top]
      walls.append((kind, line, current))
  pieces = []
  for kind, line, (first, last, bottom, top) in walls:
    fixed = (lane.origin[2] if kind == 0 else lane.origin[0]) + line * lane.cellSize
    begin, end = ((lane.origin[0] if kind == 0 else lane.origin[2]) + place * lane.cellSize for place in (first, last + 1))
    pieces.append([fixed, begin, fixed, end, bottom, top] if kind == 0 else [begin, fixed, end, fixed, bottom, top])
  gaps, left = [], list(range(len(pieces)))
  while left:
    members = [left.pop()]
    for member in members:
      a = pieces[member]
      near = [other for other in left if pieces[other][4] < a[5] and pieces[other][5] > a[4] and max(min(pieces[other][0], pieces[other][2]) - max(a[0], a[2]), min(a[0], a[2]) - max(pieces[other][0], pieces[other][2]), min(pieces[other][1], pieces[other][3]) - max(a[1], a[3]), min(a[1], a[3]) - max(pieces[other][1], pieces[other][3])) <= 2 * lane.cellSize]
      members += near
      left = [other for other in left if other not in near]
    chosen = numpy.array([pieces[member] for member in members])
    gaps.append({
      "walls": chosen.round(2).tolist(), "length": round(float(numpy.hypot(chosen[:, 2] - chosen[:, 0], chosen[:, 3] - chosen[:, 1]).sum()), 1),
      "center": [round(float((chosen[:, 0] + chosen[:, 2]).mean() / 2), 1), round(float((chosen[:, 1] + chosen[:, 3]).mean() / 2), 1), round(float(chosen[:, 4].mean()), 1)],
    })
  return sorted(gaps, key=lambda gap: -gap["length"])
