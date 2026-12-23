"""Which rock would close the zone's traps: over every hole players fall into and cannot leave, as the lanes map them (playerReach), a
surface hung between the hole's rims. It is nowhere lower than all that is round it, so whoever lands on it walks off at its lowest rim."""
import numpy

import playerReach

# A hole's rim that is a wall is met low: at most this far over the lowest rim within so far of it.
rimClimb, rimReach = 8.0, 20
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
    met = numpy.zeros(here.shape)
    for index in range(0, len(places), 500):
      apart = numpy.abs(places[index:index + 500, None] - places[None]).max(axis=2)
      lowest = numpy.where(apart * lane.cellSize <= rimReach, over[None], numpy.inf).min(axis=1)
      met[tuple(places[index:index + 500].T)] = numpy.minimum(over[index:index + 500], lowest + rimClimb)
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
