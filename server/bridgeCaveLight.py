"""Light in caves, and the light a terrain carries baked. The share of scene light each cave's lining takes (its runs' daylight, eased along them as their widths are) is worked
out where it is used and never stored on the mesh: a client-shaded preview draws a terrain holding daylit caves from a copy carrying it
as the share of scene light its lining takes, and export writes it as the terrain placement's baked light (alpha the share). Point
lights anchored on a cave's lining (placeLights onCave) keep their anchor and are placed again whenever their cave is cut again. Runs
under Blender's Python."""
import json

import bpy
import mathutils
import mathutils.kdtree
import numpy

import bridgeCaveData
import bridgeCaveRuns
import bridgeCaves
import bridgeClientLight
import bridgeMeshAccess
import bridgePointLights
import clientPointLights

anchorProperty = "zonewrightCaveAnchor"
anchorKeys = ({"objectName", "cave", "at", "side", "out"}, {"run", "over"})
anchorSides = ("left", "right", "ceiling")
previewCopySuffix = "Daylit"
# The shade bridgeShade bakes, each vertex's share of scene light; its caves' daylight multiplies it.
shadeAttribute = "zonewrightShade"
# The light bridgeShade bakes round lamps and lit openings, as a color per vertex.
glowAttribute = "zonewrightGlow"
# A run's section is measured against lining vertices at its middles (half its height over its floor) sampled this often along it.
sampleSpacing = 2.0


def daylitCaves(sceneObject):
  """The caves of a mesh that set daylight on any run."""
  daylit = []
  for name, record in sorted(bridgeCaveData.caves(sceneObject).items()):
    definition = record["definition"]
    if definition.get("daylight") is not None or any(branch.get("daylight") is not None for branch in definition.get("branches") or []):
      daylit.append(name)
  return daylit


def daylightShares(sceneObject):
  """Each vertex's share of scene light: for a lining vertex of a daylit cave, the daylight of the run it lines (runLinedBy), eased
  along that run (1 for a run that sets none); 1 for the ground; None for a mesh without daylit caves."""
  names = daylitCaves(sceneObject)
  if not names:
    return None
  mesh = sceneObject.data
  shown, _ = bridgeMeshAccess.readVertexArrays(sceneObject)
  shares = numpy.ones(len(mesh.vertices))
  known = bridgeCaveData.caves(sceneObject)
  for name in names:
    record = known[name]
    definition = bridgeCaves.caveDefinition(**record["definition"])
    lines = bridgeCaves.recordedLines(name, record)
    lining = numpy.flatnonzero(bridgeCaveData.attributeValues(mesh, bridgeCaveData.vertexTagPrefix + name) == bridgeCaveData.liningTag)
    gaps, values = [], []
    for runName, run, _ in bridgeCaves.runSpecs(definition):
      gap, along = sectionGaps(lines[runName], shown[lining])
      gaps.append(gap)
      values.append(numpy.ones(len(lining)) if run["daylight"] is None else lines[runName].eased(run["daylight"], along))
    lined = numpy.argmin(numpy.array(gaps), axis=0)
    shares[lining] = numpy.array(values)[lined, numpy.arange(len(lining))]
  return shares


def sceneLightShares(sceneObject):
  """Each vertex's share of scene light as the preview draws it and export writes it: its baked shade times its caves' daylight, or None
  for a mesh in full scene light."""
  daylight = daylightShares(sceneObject) if bridgeCaveData.holdsCaves(sceneObject) else None
  attribute = sceneObject.data.attributes.get(shadeAttribute)
  if attribute is None:
    return daylight
  baked = numpy.empty(len(sceneObject.data.vertices), dtype=numpy.float32)
  attribute.data.foreach_get("value", baked)
  return baked.astype(numpy.float64) * (1.0 if daylight is None else daylight)


def bakedGlow(sceneObject):
  """Each vertex's baked light as red, green, and blue, or None for a mesh without any."""
  attribute = sceneObject.data.attributes.get(glowAttribute)
  if attribute is None:
    return None
  colors = numpy.empty(len(sceneObject.data.vertices) * 4, dtype=numpy.float32)
  attribute.data.foreach_get("color", colors)
  return colors.reshape(-1, 4)[:, :3].astype(numpy.float64)


def sectionGaps(line, points):
  """How far each point stands outside a run's section (its floor, walls, and top at its middle nearest the point, every sampleSpacing
  along it), 0 inside it; and that middle's distance along the run. A lining vertex lies on its own run's section, give or take the
  breakup, and at least minimumRock off any other's."""
  alongs = line.samples(sampleSpacing)
  floors, directions, widths, heights = line.at(alongs)
  tree = mathutils.kdtree.KDTree(len(alongs))
  for index, point in enumerate((floors + numpy.column_stack([numpy.zeros((len(alongs), 2)), heights / 2])).tolist()):
    tree.insert(point, index)
  tree.balance()
  nearest = numpy.array([tree.find(point)[1] for point in points.tolist()], dtype=numpy.int64)
  offsets = ((points[:, :2] - floors[nearest, :2]) * numpy.column_stack([directions[nearest, 1], -directions[nearest, 0]])).sum(axis=1)
  across = numpy.maximum(numpy.abs(offsets) - widths[nearest] / 2, 0.0)
  up = numpy.maximum(numpy.maximum(floors[nearest, 2] - points[:, 2], points[:, 2] - floors[nearest, 2] - heights[nearest]), 0.0)
  return numpy.hypot(across, up), alongs[nearest]


def applyDaylight(preview):
  """Draw each terrain holding daylit caves, baked shade or baked light from a copy carrying the share of scene light (as the shade, 1 less
  the share, that the client light group reads; a mesh without it is in full scene light) and the baked light; the copies replace their
  originals in the preview scene only."""
  depsgraph = preview.depsgraph()
  copied = []
  for sceneObject in list(preview.scene.collection.objects):
    if sceneObject.type != "MESH":
      continue
    shares = sceneLightShares(sceneObject)
    glow = bakedGlow(sceneObject)
    if shares is None and glow is None:
      continue
    mesh = bpy.data.meshes.new_from_object(sceneObject.evaluated_get(depsgraph), preserve_all_data_layers=True, depsgraph=depsgraph)
    mesh.name = f"{sceneObject.name}{previewCopySuffix}"
    if shares is not None:
      mesh.attributes.new(bridgeClientLight.caveShadeAttribute, "FLOAT", "POINT").data.foreach_set("value", (1.0 - shares).astype(numpy.float32))
    if glow is not None:
      colors = numpy.column_stack([glow, numpy.ones(len(glow))]).astype(numpy.float32)
      mesh.attributes.new(bridgeClientLight.bakedGlowAttribute, "FLOAT_COLOR", "POINT").data.foreach_set("color", colors.ravel())
    copy = bpy.data.objects.new(f"{sceneObject.name}{previewCopySuffix}", mesh)
    copy.matrix_world = sceneObject.matrix_world.copy()
    for key in sceneObject.keys():
      copy[key] = sceneObject[key]
    copy[bridgePointLights.previewTerrainProperty] = True
    preview.addObject(copy)
    preview.scene.collection.objects.unlink(sceneObject)
    copied.append(sceneObject.name)
  return copied


# Anchored lights

def anchorDefinition(anchor):
  """An anchor as a light keeps it: {objectName, cave, run, at, side, over, out}, refusing one that is not well formed."""
  required, optional = anchorKeys
  if not isinstance(anchor, dict):
    raise ValueError(f"onCave is {{objectName, cave, run, at, side, over, out}}, got {anchor!r}")
  missing, unknown = sorted(required - set(anchor)), sorted(set(anchor) - required - optional)
  if missing or unknown:
    raise ValueError(f"onCave takes {sorted(required)} and optionally {sorted(optional)}; missing {missing}, unknown {unknown}")
  if anchor["side"] not in anchorSides:
    raise ValueError(f"onCave side is {list(anchorSides)}: a wall looking along the run, or its vault, got {anchor['side']!r}")
  over = anchor.get("over")
  if anchor["side"] == "ceiling" and over is not None:
    raise ValueError("A light on a cave's ceiling hangs under its vault over the run's middle: give no `over`")
  if anchor["side"] != "ceiling" and (over is None or not over > 0):
    raise ValueError(f"A light on a cave's wall stands `over` its floor, a positive height, got {over!r}")
  if not anchor["out"] >= 0:
    raise ValueError(f"onCave out is how far the light stands out from the rock into the cave, at least 0, got {anchor['out']!r}")
  return {
    "objectName": anchor["objectName"], "cave": anchor["cave"], "run": anchor.get("run", bridgeCaveRuns.mainRun),
    "at": bridgeCaveRuns.requirePosition(anchor["at"], "onCave at"), "side": anchor["side"], "over": None if over is None else float(over),
    "out": float(anchor["out"]),
  }


def anchoredPosition(anchor):
  """Where an anchored light stands on its cave's lining as cut: from the run's middle at `at` (at `over` its floor), out toward its
  wall (or up to its vault) to the lining, and `out` from it into the cave; with the floor's point below it. Refuses an anchor whose
  point lies in rock or outside the cave, and an unknown cave or run."""
  sceneObject = bridgeMeshAccess.requireMeshObject(anchor["objectName"])
  record = bridgeCaves.requireCave(sceneObject, anchor["cave"])
  lines = bridgeCaves.recordedLines(anchor["cave"], record)
  if anchor["run"] not in lines:
    raise ValueError(f"Cave '{anchor['cave']}' of '{anchor['objectName']}' has no run '{anchor['run']}'; its runs are {list(lines)}")
  line = lines[anchor["run"]]
  along = bridgeCaveRuns.positionAlong(line, anchor["at"], "onCave at")
  if not 0 <= along <= line.length:
    raise ValueError(f"onCave at {along:.1f} is off run '{anchor['run']}', which runs from 0 to {line.length:.1f}")
  floors, directions, widths, heights = line.at(numpy.array([along]))
  floor, direction, width, height = floors[0], directions[0], float(widths[0]), float(heights[0])
  right = numpy.array([direction[1], -direction[0], 0.0])
  if anchor["side"] == "ceiling":
    # From half the run's height, over any rubble or pad its floor strokes raise (they stay below the walls' straight part).
    origin, toward, reach = floor + [0.0, 0.0, height / 2], numpy.array([0.0, 0.0, 1.0]), 3 * height
  else:
    origin, toward, reach = floor + [0.0, 0.0, anchor["over"]], right if anchor["side"] == "right" else -right, 2 * width
  lining = bridgeCaveData.faceTags(sceneObject, anchor["cave"]) == bridgeCaveData.liningFaceTag
  depsgraph = bpy.context.evaluated_depsgraph_get()
  inverse = sceneObject.matrix_world.inverted()
  localOrigin = inverse @ mathutils.Vector(origin.tolist())
  localToward = (inverse.to_3x3() @ mathutils.Vector(toward.tolist())).normalized()
  hit, location, normal, index = sceneObject.ray_cast(localOrigin, localToward, distance=reach, depsgraph=depsgraph)
  where = f"{anchor['side']} of cave '{anchor['cave']}' run '{anchor['run']}' at {along:.1f} along it" + ("" if anchor["over"] is None else f", {anchor['over']:g} over its floor")
  if not hit or not lining[index] or normal.dot(localToward) >= 0:
    raise ValueError(f"The light's anchor on the {where} lies in rock or outside the cave (no lining faces it toward {roundedPoint(origin)}); move it along the run or lower it")
  normalWorld = (sceneObject.matrix_world.to_3x3().inverted().transposed() @ normal).normalized()
  position = sceneObject.matrix_world @ location + normalWorld * anchor["out"]
  return [float(value) for value in position], [float(value) for value in floor]


def roundedPoint(point):
  return [round(float(value), 1) for value in point]


def placeAnchoredLights(sceneObject, cave):
  """Place again every light anchored on a cave just cut, on its lining as it now stands; refused (the cut with it) where an anchor no
  longer finds its lining, naming the light."""
  placed = []
  for lightObject in [candidate for candidate in bpy.data.objects if candidate.type == "LIGHT" and anchorProperty in candidate]:
    anchor = json.loads(lightObject[anchorProperty])
    if anchor["objectName"] != sceneObject.name or anchor["cave"] != cave:
      continue
    try:
      position, _ = anchoredPosition(anchor)
    except ValueError as error:
      raise ValueError(f"The light '{lightObject.name}' anchored on cave '{cave}' would no longer stand on it: {error}. Move its anchor (placeLights) or delete it") from error
    placed.append((lightObject, position))
  for lightObject, position in placed:
    lightObject.location = position
  return [{"light": lightObject.name, "position": roundedPoint(position)} for lightObject, position in placed]


def anchoredLights(sceneObject, cave):
  return sorted(lightObject.name for lightObject in bpy.data.objects if lightObject.type == "LIGHT" and anchorProperty in lightObject
                and json.loads(lightObject[anchorProperty])["objectName"] == sceneObject.name and json.loads(lightObject[anchorProperty])["cave"] == cave)


def anchoredReport(lightObject, floor):
  return {"light": lightObject.name, "onCave": json.loads(lightObject[anchorProperty]), "position": roundedPoint(lightObject.location), "floorBelow": roundedPoint(floor),
          "lightsTerrain": clientPointLights.lightsBakedGeometry({"name": lightObject.name})}
