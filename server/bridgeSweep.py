"""Many looks at the zone from one lit preview. What costs time in a client-shaded view is the light of every lit mesh, not the drawing,
so a sweep lights the preview once and only moves the camera; each view also gives what its rays meet. The eyes a sweep looks from are
chosen by a rule, never by whoever built the zone, so what nobody thought to look at is looked at too. Runs under Blender's Python."""
import collections
import math
import random

import bpy
import mathutils
import mathutils.bvhtree
import numpy

import bridgeCaveLight
import bridgeEmitterDrawing
import bridgeExport
import bridgeMeshAccess
import bridgePointLights
import bridgeViews
import playerScale
import viewCells

frameSize = (640, 360)
# Rays cast through each view to say what it shows, across and down.
rayGrid = (64, 36)
eyeHeight = playerScale.group("medium").eyeHeight
# Ground an eye stands on is no steeper than this, has this much room over it, and no water over it deeper than this.
steepestStanding = math.cos(math.radians(35))
leastHeadroom = 12.0
deepestWading = 3.0
headings = 16
# A heading's sight is the mean run of rays this far either side of it, each counted no farther than sightCap.
sightSpread = (-25, -12, 0, 12, 25)
sightCap = 900.0
# An eye looks where something stands this near; every second one down its longest sight instead.
middleSight = 160.0
shortestSight = 40.0
candidatesPerEye = 14
columnSearches = 6
# A kept eye steps aside this far, the nearest first, until nothing stands within leastRoom of it.
sidesteps = (0, 12, 24, 40, 60)
leastRoom = 9.0


def insideOutline(x, y, outline):
  inside = False
  for (x1, y1), (x2, y2) in zip(outline, numpy.roll(outline, -1, axis=0)):
    if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
      inside = not inside
  return inside


def regionPrisms():
  """Every region as (name, outline, bottom, top, area, access), the smallest first: a point belongs to the smallest region holding it."""
  prisms = []
  for regionObject in bpy.context.scene.objects:
    if bridgeMeshAccess.regionIntentProperty not in regionObject:
      continue
    outline, bottom, top = bridgeMeshAccess.regionShape(regionObject)
    x, y = outline[:, 0], outline[:, 1]
    area = abs(float(numpy.dot(x, numpy.roll(y, -1)) - numpy.dot(y, numpy.roll(x, -1)))) / 2
    prisms.append((regionObject.name, outline, bottom, top, area, regionObject.get(bridgeMeshAccess.regionAccessProperty)))
  return sorted(prisms, key=lambda prism: prism[4])


def underRoof(footing):
  """Whether what stands over a footing shows only from above: the hollow of a building nobody enters, which a view from it would see
  through."""
  return footing.overhead is not None and footing.overhead[1].z > 0


def footingsInColumn(surfaces, x, y, bottom, top):
  """The standing places in a column from the highest down, those with room for a player and not under a roof."""
  found, height = [], top
  for _ in range(columnSearches):
    footing = surfaces.footingOn(mathutils.Vector((x, y, height)), height - bottom)
    if footing is None:
      break
    headroom = math.inf if footing.overhead is None else footing.overhead[0].z - footing.point.z
    if footing.normal.z >= steepestStanding and headroom >= leastHeadroom and not underRoof(footing):
      found.append(footing.point.copy())
    height = footing.point.z - 1.0
    if height <= bottom:
      break
  return found


def sights(surfaces, eye):
  """How far an eye sees level along each heading (degrees, 0 = +Y, clockwise): the mean run of the rays about it."""
  runs = {}
  def run(angle):
    if angle not in runs:
      direction = bridgeViews.headingPitchForward(angle, 0)
      hit = surfaces.cast(eye, direction, sightCap)
      runs[angle] = sightCap if hit is None else (hit - eye).length
    return runs[angle]
  return {heading: sum(run((heading + offset) % 360) for offset in sightSpread) / len(sightSpread) for heading in (index * 360 / headings for index in range(headings))}


def facing(surfaces, eye, longest):
  """The heading an eye looks along: its longest sight, or the one whose sight is nearest middleSight; None where every sight is short."""
  seen = sights(surfaces, eye)
  best = max(seen, key=seen.get)
  if seen[best] < shortestSight:
    return None
  return best if longest else min(seen, key=lambda heading: (abs(math.log(max(seen[heading], 1.0) / middleSight)), heading))


def chooseEyes(regions, perRegion, seed):
  """The eyes of a sweep. With regions (names), perRegion eyes in each, standing where players can stand in the part of it no smaller
  region holds, spread apart; without, perRegion eyes over the whole scene, on the lower ground (a client zone's, which names no
  regions). Each looks level: every second one down its longest sight, the others where something stands at middle distance. The same
  scene and seed give the same eyes."""
  surfaces = bridgeMeshAccess.PlayerSurfaces()
  swim = bridgeMeshAccess.swimSurfaces()
  prisms = regionPrisms()
  if regions is None:
    corners = numpy.array([corner for owner in bridgeMeshAccess.playerSolidObjects() for corner in bridgeMeshAccess.worldBoundsCorners(owner, bpy.context.evaluated_depsgraph_get())])
    low, high = corners.min(axis=0), corners.max(axis=0)
    outline = numpy.array([[low[0], low[1]], [high[0], low[1]], [high[0], high[1]], [low[0], high[1]]])
    areas = [(None, outline, float(low[2]) - 1, float(high[2]) + 1)]
  else:
    known = {prism[0]: prism for prism in prisms}
    unknown = sorted(set(regions) - set(known))
    if unknown:
      raise ValueError(f"Not regions: {unknown}; regions: {sorted(known)}")
    areas = [known[name][:4] for name in regions]
  eyes, short = [], []
  for areaIndex, (name, outline, bottom, top) in enumerate(areas):
    generator = random.Random(f"{seed}:{name}")
    low, high = outline.min(axis=0), outline.max(axis=0)
    standing = []
    wanted = perRegion * candidatesPerEye
    for _ in range(wanted * 12):
      if len(standing) >= wanted:
        break
      x, y = generator.uniform(low[0], high[0]), generator.uniform(low[1], high[1])
      if not insideOutline(x, y, outline):
        continue
      for ground in footingsInColumn(surfaces, x, y, bottom, top):
        if name is not None:
          holder = next(prism for prism in prisms if prism[2] <= ground.z <= prism[3] and insideOutline(x, y, prism[1]))
          if holder[0] != name:
            continue
        depth = bridgeMeshAccess.waterDepthAt(swim, surfaces, ground)
        if depth is None or depth <= deepestWading:
          standing.append(ground)
    if name is None and standing:
      # A client zone names no regions, so nothing says which ground players never reach; most of what they never reach is high.
      level = numpy.percentile([ground.z for ground in standing], 65)
      standing = [ground for ground in standing if ground.z <= level]
    chosen = []
    while standing and len(chosen) < perRegion:
      if chosen:
        standing.sort(key=lambda ground: min((ground - other["ground"]).length for other in chosen))
      ground = standing.pop()
      eye = ground + mathutils.Vector((0, 0, eyeHeight))
      heading = facing(surfaces, eye, len(chosen) % 2 == 0)
      if heading is not None:
        chosen.append({"ground": ground, "region": name, "heading": heading})
    if len(chosen) < perRegion:
      short.append({"region": name, "eyes": len(chosen)})
    eyes += [{
      "name": f"{name or 'zone'}{index + 1}", "region": name, "ground": [round(value, 3) for value in item["ground"]],
      "headingDegrees": item["heading"],
    } for index, item in enumerate(chosen)]
  return {"eyes": eyes, "short": short}


def clearFooting(surfaces, ground, headingDegrees):
  """Where a player stands at a kept eye's ground or, where something has since been built there, the nearest place beside it with room
  round the eye and ahead of it; the kept place where there is none so near, or None with nothing to stand on."""
  kept = None
  for aside in sidesteps:
    for turn in range(0, 360, 45) if aside else (0,):
      at = ground + bridgeViews.headingPitchForward(headingDegrees + turn, 0) * aside
      found = surfaces.footingOn(at + mathutils.Vector((0, 0, 60)), 120)
      if found is None or underRoof(found) or abs(found.point.z - ground.z) > max(aside, 25.0):
        continue
      footing = found.point
      if kept is None:
        kept = footing
      eye = footing + mathutils.Vector((0, 0, eyeHeight))
      around = [surfaces.cast(eye, bridgeViews.headingPitchForward(headingDegrees + spread, 0), leastRoom) for spread in (0, -30, 30, 90, 180, 270)]
      if not any(around):
        return footing
  return kept


def standEyes(eyes):
  """Each kept eye as an {eye, target} view, stood again on the ground now under it (the ground moves as a zone is shaped), out of the
  way of what was built where it stood, or None where nothing is left to stand on near it."""
  surfaces = bridgeMeshAccess.PlayerSurfaces()
  views = []
  for item in eyes:
    footing = clearFooting(surfaces, mathutils.Vector(item["ground"]), item["headingDegrees"])
    if footing is None:
      views.append(None)
      continue
    eye = footing + mathutils.Vector((0, 0, eyeHeight))
    views.append({"eye": list(eye), "target": list(eye + bridgeViews.headingPitchForward(item["headingDegrees"], 0))})
  return {"views": views}


class SeenThings:
  """Everything a preview draws, to cast a view's rays against: a tree for each mesh, however often it is placed, and a sphere round each
  placement. Blender's own cast through a scene goes over every object for every ray, which a planted zone's thousands make the
  slowest part of a look."""

  def __init__(self, preview, terrainNames):
    depsgraph = preview.depsgraph()
    trees, self.items, centers, radii = {}, [], [], []
    for instance in depsgraph.object_instances:
      evaluated = instance.object
      if evaluated.type != "MESH" or not len(evaluated.data.polygons):
        continue
      mesh = evaluated.data
      if mesh.name not in trees:
        slots = numpy.empty(len(mesh.polygons), dtype=numpy.int64)
        mesh.polygons.foreach_get("material_index", slots)
        names = [None if material is None else material.name for material in mesh.materials] or [None]
        corners = numpy.array([corner[:] for corner in evaluated.bound_box])
        middle = (corners.min(axis=0) + corners.max(axis=0)) / 2
        trees[mesh.name] = (mathutils.bvhtree.BVHTree.FromObject(evaluated, depsgraph), slots, names, mathutils.Vector(middle), float(numpy.linalg.norm(corners - middle, axis=1).max()))
      matrix = instance.matrix_world.copy()
      tree, slots, names, middle, radius = trees[mesh.name]
      owner = evaluated.original
      self.items.append({
        "tree": tree, "slots": slots, "materials": names, "inverse": matrix.inverted(), "normals": matrix.to_3x3().inverted().transposed(),
        "model": owner.get(bridgePointLights.previewModelProperty) or owner.data.name,
        "terrain": owner.name in terrainNames or bool(owner.get(bridgePointLights.previewTerrainProperty)),
      })
      centers.append(matrix @ middle)
      radii.append(radius * max(matrix.to_scale()))
    self.centers, self.radii = numpy.array([center[:] for center in centers]), numpy.array(radii)

  def cast(self, origin, directions, far):
    """The nearest thing each unit direction meets from origin: its item's index (-1 for none), distance, normal, and material's name."""
    count = len(directions)
    nearest, item = numpy.full(count, far), numpy.full(count, -1)
    normals, materials = numpy.zeros((count, 3)), [None] * count
    toCenter = self.centers - origin
    away = numpy.linalg.norm(toCenter, axis=1)
    start = mathutils.Vector(origin)
    # Nearest first, so what stands behind is left out before it is cast at.
    for index in numpy.argsort(away - self.radii):
      closest = away[index] - self.radii[index]
      if closest > far:
        break
      along = directions @ toCenter[index]
      aside = numpy.sqrt(numpy.maximum(away[index] ** 2 - along ** 2, 0))
      rays = numpy.flatnonzero((aside <= self.radii[index]) & (along > -self.radii[index]) & (nearest > closest))
      if not len(rays):
        continue
      thing = self.items[index]
      localStart, turn = thing["inverse"] @ start, thing["inverse"].to_3x3()
      for ray in rays.tolist():
        local = turn @ mathutils.Vector(directions[ray])
        # A distance along the turned direction, left at its own length, is the distance in the world.
        hit = thing["tree"].ray_cast(localStart, local, nearest[ray] * local.length)
        if hit[0] is None:
          continue
        nearest[ray] = hit[3] / local.length
        item[ray] = index
        normals[ray] = (thing["normals"] @ hit[1]).normalized()
        slot = thing["slots"][hit[2]]
        materials[ray] = thing["materials"][min(slot, len(thing["materials"]) - 1)]
    return item, nearest, normals, materials


def rayFacts(preview, things):
  """What a view shows, by rays through it: the share of sky, the share of terrain and of placed things among the rest, how many
  materials and models stand out, the largest one material's share, and the relief, the mean turn in degrees between the surfaces
  neighbouring rays meet on one object (0 a flat wall, whatever its texture)."""
  matrix = preview.camera.evaluated_get(preview.depsgraph()).matrix_world
  width, height = preview.frameSize()
  tangent = math.tan(preview.camera.data.angle / 2)
  columns, rows = rayGrid
  across = (2 * (numpy.arange(columns) + 0.5) / columns - 1) * tangent * width / height
  up = (1 - 2 * (numpy.arange(rows) + 0.5) / rows) * tangent
  directions = numpy.stack([numpy.tile(across, rows), numpy.repeat(up, columns), -numpy.ones(rows * columns)], axis=1) @ numpy.array(matrix.to_3x3()).T
  directions /= numpy.linalg.norm(directions, axis=1, keepdims=True)
  item, distance, normals, materials = things.cast(numpy.array(matrix.translation), directions, preview.camera.data.clip_end)
  drawn = item >= 0
  count = int(drawn.sum())
  facts = {"skyShare": round(1 - count / drawn.size, 4), "sky": viewCells.packed(~drawn.reshape(rows, columns))}
  if not count:
    return facts | {"terrainShare": 0.0, "placedShare": 0.0, "materials": 0, "models": 0, "largestMaterialShare": 1.0, "largestMaterial": None, "relief": 0.0, "nearest": None}
  seen = [things.items[index] for index in item[drawn]]
  onTerrain = sum(thing["terrain"] for thing in seen) / count
  shares = collections.Counter(name for name, hit in zip(materials, drawn) if hit)
  largest, most = shares.most_common(1)[0]
  items, facing, turns = item.reshape(rows, columns), normals.reshape(rows, columns, 3), []
  for first, second in ((numpy.s_[:, :-1], numpy.s_[:, 1:]), (numpy.s_[:-1, :], numpy.s_[1:, :])):
    same = (items[first] >= 0) & (items[first] == items[second])
    turns.append(numpy.degrees(numpy.arccos(numpy.clip((facing[first] * facing[second]).sum(axis=2)[same], -1, 1))))
  turns = numpy.concatenate(turns)
  return facts | {
    "terrainShare": round(onTerrain, 4), "placedShare": round(1 - onTerrain, 4),
    "materials": sum(held >= max(1, 0.005 * count) for held in shares.values()), "models": len({thing["model"] for thing in seen if not thing["terrain"]}),
    "largestMaterialShare": round(most / count, 4), "largestMaterial": largest,
    "relief": round(float(turns.mean()) if len(turns) else 0.0, 2), "nearest": round(float(distance[drawn].min()), 1),
  }


def renderViews(views, outputPaths, zone, sky, emitters, facts=True, size=None):
  """Render each perspective view in client shading from one preview lit once, guides off, each to its path; with facts, what each
  view's rays meet (rayFacts). Views drawn so match renderView's of the same poses."""
  sourceScene = bpy.context.scene
  terrainCollection = bpy.data.collections.get(bridgeExport.terrainCollectionName)
  terrainNames = {member.name for member in terrainCollection.all_objects} if terrainCollection is not None else set()
  preview = bridgeViews.PreviewScene(sourceScene, zone, False, sky)
  frame = {"size": list(size or frameSize), "verticalFieldOfViewDegrees": bridgeViews.verticalFieldOfViewDegrees}
  results = []
  try:
    bridgeCaveLight.applyDaylight(preview)
    bridgePointLights.applyPointLights(preview, sourceScene, [])
    things = SeenThings(preview, terrainNames) if facts else None
    for view, outputPath in zip(views, outputPaths, strict=True):
      preview.setFrame(frame)
      description = bridgeViews.placeCamera(preview, view, None)
      if preview.camera.data.type != "PERSP":
        raise ValueError(f"A sweep takes perspective views, not {view!r}")
      seen = rayFacts(preview, things) if facts else None
      mark = preview.mark()
      preview.drawSky()
      bridgeEmitterDrawing.drawEmitters(preview, sourceScene, emitters)
      preview.scene.render.filepath = outputPath
      bpy.ops.render.render(write_still=True, scene=preview.scene.name)
      preview.dropSince(mark)
      results.append({"outputPath": outputPath, "eye": [round(value, 2) for value in description["eye"]], "facts": seen})
  finally:
    preview.remove()
  return {"views": results}
