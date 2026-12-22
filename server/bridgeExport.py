"""What an EQG zone export takes from the open scene. The `terrain` collection's meshes become the zone's terrain, merged in world
coordinates with the boundaries (bridgeBoundaries) as triangles without a material; every other rendered mesh becomes a model placed
at its object's transform (copies sharing a mesh and without modifiers share one model), and every collection instance a model of its
collection's meshes and, to any depth, of the collections its members instance (a placed building's part holding placed pieces). Each
triangle carries whether players pass through it (a liquid or cutout material, an object marked passable, or a face flagged passable,
as a span's ropes and rails are: passableTriangles). Materials are told apart by their full names, so a kit's material and the zone's
own of one name both export, the kit's under its name and its kit file's stem. What is not the zone's own geometry (guides, plot
borders, regions, entries, placed client content, anything hidden from renders) is left out and listed with why. Collecting assumes
the scene passed bridgeExportChecks; it writes the meshes to modelArrays.npz and returns the models, materials, placements, swim
volumes and zone lines as regions, and the zone's housing. collisionTriangles collects what the client collides with in that same
zone, by the same rule, for the checks that need its ground. Runs under Blender's Python."""
import collections
import json
import os
import re

import bpy
import mathutils
import mathutils.bvhtree
import numpy

import bridgeBoundaries
import bridgeCaveLight
import bridgeCaves
import bridgeEnvironment
import bridgeGrading
import bridgeHousing
import bridgeMeshAccess
import bridgeStructureData
import bridgeSurfacing
import bridgeSwim

terrainCollectionName = "terrain"
modelArraysFileName = "modelArrays.npz"
uniformScaleTolerance = 1e-5
clientContentReasons = {
  "spawn": "a client spawn: the server's data, not zone geometry",
  "door": "a client door placed for reference (placeDump), not to ship: placeDoor places one that ships",
  "object": "a client object placed for reference (placeDump), not to ship: placeObject places one that ships",
  "zone": "part of an imported client zone: reference",
  "zoneFile": "part of an imported zone archive: reference",
}


def exclusionReason(sceneObject):
  """Why an object is not part of the exported zone, or None when it is."""
  kind = sceneObject.get(bridgeMeshAccess.clientContentProperty)
  if kind is not None and not isShippedClientModel(sceneObject):
    return clientContentReasons[kind]
  if sceneObject.type == "CAMERA":
    return "a camera"
  if bridgeMeshAccess.plotBorderProperty in sceneObject:
    return "a plot border: exported as a door in the housing list"
  if bridgeMeshAccess.guideProperty in sceneObject:
    return "a guide"
  if bridgeMeshAccess.regionIntentProperty in sceneObject:
    return "a region: the plan"
  if bridgeMeshAccess.swimProperty in sceneObject:
    return "a swim volume: written as a .zon region"
  if bridgeMeshAccess.zoneLineProperty in sceneObject:
    return "a zone line: written as a .zon region"
  if bridgeMeshAccess.entryProperty in sceneObject:
    return "an entry: where players arrive (server rows)"
  if bridgeMeshAccess.boundaryProperty in sceneObject:
    return None
  if sceneObject.hide_render:
    return "hidden from renders"
  if sceneObject.type == "EMPTY" and not bridgeEnvironment.isEmitter(sceneObject) and not bridgeMeshAccess.isCollectionInstance(sceneObject) and sceneObject.instance_type != "COLLECTION":
    return "an empty with nothing to export"
  return None


def isShippedClientModel(sceneObject):
  """A door or object placeDoor or placeObject placed to ship: its client model is copied into the archive."""
  return bridgeMeshAccess.clientModelProperty in sceneObject and sceneObject.get(bridgeMeshAccess.clientContentProperty) in ("door", "object")


def clientModelOf(sceneObject):
  return json.loads(sceneObject[bridgeMeshAccess.clientModelProperty])


def clientRowOf(sceneObject):
  """An interactive piece's row values besides its place (clientModelRows), or None for scenery."""
  return json.loads(sceneObject[bridgeMeshAccess.clientRowProperty]) if bridgeMeshAccess.clientRowProperty in sceneObject else None


def classifyObjects():
  """What a zone export ships, each object with its role (terrain, boundary, mesh, instance, light, emitter, or clientModel); what it leaves out,
  each with why; and what it cannot take, each a failure with why. Nothing is unhidden, retagged, or removed."""
  terrainCollection = bpy.data.collections.get(terrainCollectionName)
  terrainNames = {member.name for member in terrainCollection.all_objects} if terrainCollection is not None else set()
  shipped, excluded, failures = [], [], []
  for sceneObject in bpy.context.scene.objects:
    reason = exclusionReason(sceneObject)
    if reason is not None:
      excluded.append({"object": sceneObject.name, "reason": reason})
    elif bridgeMeshAccess.boundaryProperty in sceneObject:
      # A boundary that is not a mesh is bridgeBoundaries.boundaryErrors' failure, so it is not listed twice.
      if sceneObject.type == "MESH":
        shipped.append((sceneObject, "boundary"))
    elif isShippedClientModel(sceneObject):
      shipped.append((sceneObject, "clientModel"))
    elif sceneObject.name in terrainNames:
      if sceneObject.type == "MESH":
        shipped.append((sceneObject, "terrain"))
      else:
        failures.append({"failure": "not a mesh", "object": sceneObject.name, "message": f"'{sceneObject.name}' in the terrain collection is a {sceneObject.type}; terrain takes meshes"})
    elif sceneObject.type == "LIGHT":
      shipped.append((sceneObject, "light"))
    elif bridgeEnvironment.isEmitter(sceneObject):
      shipped.append((sceneObject, "emitter"))
    elif sceneObject.type == "MESH":
      shipped.append((sceneObject, "mesh"))
    elif bridgeMeshAccess.isCollectionInstance(sceneObject):
      shipped.append((sceneObject, "instance"))
    elif sceneObject.type == "EMPTY" and sceneObject.instance_type == "COLLECTION":
      failures.append(placementWithoutCollection(sceneObject))
    else:
      failures.append({"failure": "not a mesh", "object": sceneObject.name, "message": f"'{sceneObject.name}' is a {sceneObject.type}; zone export takes meshes and collection instances"})
  if terrainCollection is None or not any(member.type == "MESH" for member in terrainCollection.all_objects):
    failures.append({"failure": "no terrain", "message": f"The scene has no '{terrainCollectionName}' collection with meshes; its meshes become the zone's terrain"})
  elif not any(role == "terrain" for _, role in shipped):
    failures.append({"failure": "no terrain", "message": f"Every mesh in the '{terrainCollectionName}' collection is left out: {[entry for entry in excluded if entry['object'] in terrainNames]}"})
  return shipped, sorted(excluded, key=lambda entry: entry["object"]), failures


def placementWithoutCollection(sceneObject):
  """A placement set to draw a collection that names none (its kit collection left the file) draws nothing, so it is refused, not skipped."""
  structure = sceneObject.get(bridgeStructureData.partProperty)
  failure = {"failure": "placement without a collection", "object": sceneObject.name, "at": [round(float(value), 1) for value in sceneObject.matrix_world.translation]}
  if structure is not None:
    failure["structure"] = structure
    remedy = f"lay '{structure}' again (editStructure) or take it back (removeStructure)"
  else:
    remedy = "place it again or delete it"
  failure["message"] = f"'{sceneObject.name}' is set to place a collection but names none (its kit collection left the file), so it draws nothing; {remedy}"
  return failure


def exportedObjects():
  """What a zone export ships, each object with its role, and what it leaves out, each with why; a scene export cannot take is refused."""
  shipped, excluded, failures = classifyObjects()
  if failures:
    raise ValueError("; ".join(failure["message"] for failure in failures))
  return shipped, excluded


def decisionsToConfirm(shipped):
  """Shaping passes and surfacing layers that are off on shipped meshes, which leave the zone as if never made (which may be meant); the
  caves and defined passes whose ground moved since they were made (stale), which export as they stand and a game export refuses; and
  the caves whose daylight goes out as the terrain placement's baked light (its .lit), which the client's use of on a terrain placement
  is unverified until a test load."""
  decisions = []
  for sceneObject, role in shipped:
    if sceneObject.type != "MESH":
      continue
    keys = sceneObject.data.shape_keys
    offPasses = [key.name for key in keys.key_blocks if key != keys.reference_key and (key.mute or key.value == 0)] if keys is not None else []
    mutedLayers = [layer["name"] for layer in bridgeMeshAccess.surfaceLayers(sceneObject) if layer["muted"]]
    staleCaves = bridgeCaves.staleCaves(sceneObject)
    staleDefined = [name for entry in bridgeGrading.describeDefinedPasses(sceneObject) if entry["stale"] for name in entry["passes"]]
    daylit = bridgeCaveLight.daylitCaves(sceneObject)
    if offPasses or mutedLayers or staleCaves or staleDefined or daylit:
      decisions.append({
        "object": sceneObject.name, "passesOff": offPasses, "layersMuted": mutedLayers, "staleCaves": staleCaves, "staleDefinedPasses": staleDefined,
        "daylitCaves": daylit,
      })
  return decisions


def imagePath(image):
  return os.path.normpath(bpy.path.abspath(image.filepath, library=image.library))


def nodeImagePath(material, nodeName):
  """The file a material's named texture node shows, or None without that node."""
  node = material.node_tree.nodes.get(nodeName)
  return None if node is None else imagePath(node.image)


def materialRecord(material):
  """A createMaterial material's textures (absolute paths) and cutout flag, or a createLiquidMaterial material's textures and shader
  values."""
  liquid = bridgeSurfacing.liquidOf(material)
  record = {"name": material.name, "diffusePath": nodeImagePath(material, bridgeSurfacing.diffuseNodeName), "normalPath": nodeImagePath(material, bridgeSurfacing.normalNodeName), "liquid": None, "cutout": False}
  if liquid is None:
    return record | {"cutout": bool(material[bridgeMeshAccess.cutoutProperty])}
  return record | {"liquid": liquid | {
    "environmentPath": nodeImagePath(material, bridgeSurfacing.environmentNodeName), "secondDiffusePath": nodeImagePath(material, bridgeSurfacing.secondDiffuseNodeName),
  }}


def passableTriangles(mesh, slotMaterials, marked):
  """Which of an evaluated mesh's loop triangles players pass through: every one when its object is marked passable, else those of a
  liquid or cutout material and those on a face flagged passable. The archive's flags and the collision collector both read it."""
  count = len(mesh.loop_triangles)
  if marked:
    return numpy.ones(count, dtype=bool)
  slots = numpy.empty(count, dtype=numpy.int64)
  mesh.loop_triangles.foreach_get("material_index", slots)
  polygons = numpy.empty(count, dtype=numpy.int64)
  mesh.loop_triangles.foreach_get("polygon_index", polygons)
  flagged = numpy.zeros(len(mesh.polygons), dtype=bool)
  attribute = mesh.attributes.get(bridgeMeshAccess.passableAttribute)
  if attribute is not None and attribute.domain == "FACE":
    attribute.data.foreach_get("value", flagged)
  passableSlots = numpy.array([bridgeMeshAccess.isPassableMaterial(material) for material in slotMaterials] + [False], dtype=bool)
  return passableSlots[numpy.minimum(slots, len(slotMaterials))] | flagged[polygons]


def meshArrays(sceneObject, depsgraph, matrix, materialNames, marked):
  """An object's evaluated mesh as the file keeps it: one vertex per distinct position, corner normal, and texture coordinate (v up
  from the texture's top, as static EQG models store it), transformed by matrix, and each triangle's material name and whether players
  pass through it (passableTriangles)."""
  evaluated = sceneObject.evaluated_get(depsgraph)
  mesh = evaluated.to_mesh()
  try:
    mesh.calc_loop_triangles()
    loopCount = len(mesh.loops)
    positions = numpy.empty(len(mesh.vertices) * 3, dtype=numpy.float64)
    mesh.vertices.foreach_get("co", positions)
    loopVertices = numpy.empty(loopCount, dtype=numpy.int64)
    mesh.loops.foreach_get("vertex_index", loopVertices)
    normals = numpy.empty(loopCount * 3, dtype=numpy.float64)
    mesh.corner_normals.foreach_get("vector", normals)
    uvs = numpy.empty(loopCount * 2, dtype=numpy.float64)
    mesh.uv_layers.active.data.foreach_get("uv", uvs)
    triangleLoops = numpy.empty(len(mesh.loop_triangles) * 3, dtype=numpy.int64)
    mesh.loop_triangles.foreach_get("loops", triangleLoops)
    triangleSlots = numpy.empty(len(mesh.loop_triangles), dtype=numpy.int64)
    mesh.loop_triangles.foreach_get("material_index", triangleSlots)
    slotMaterials = [slot.material for slot in evaluated.material_slots]
    passable = passableTriangles(mesh, slotMaterials, marked)
  finally:
    evaluated.to_mesh_clear()
  positions = positions.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]
  normalMatrix = numpy.linalg.inv(matrix[:3, :3]).T
  normals = normals.reshape(-1, 3) @ normalMatrix.T
  normals /= numpy.maximum(numpy.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
  uvs = uvs.reshape(-1, 2) * (1, -1) + (0, 1)
  corners = numpy.concatenate([loopVertices[:, None].astype(numpy.float64), normals, uvs], axis=1)
  unique, firstLoop, loopToVertex = numpy.unique(corners, axis=0, return_index=True, return_inverse=True)
  loopToVertex = loopToVertex.ravel()
  triangles = loopToVertex[triangleLoops].reshape(-1, 3)
  # A mirroring matrix turns every face's corners the other way round; reversed, each face keeps the front the preview draws.
  if numpy.linalg.det(matrix[:3, :3]) < 0:
    triangles = triangles[:, ::-1]
  return {
    "positions": positions[loopVertices[firstLoop]], "normals": normals[firstLoop], "uvs": uvs[firstLoop], "sourceVertices": loopVertices[firstLoop],
    "triangles": triangles,
    "materials": [materialNames(slotMaterials[slot]) for slot in triangleSlots], "passable": passable,
  }


def solidTriangles(sceneObject, depsgraph, matrix, marked):
  """A mesh's evaluated triangles players do not pass through (passableTriangles): world positions by matrix, and the triangles."""
  evaluated = sceneObject.evaluated_get(depsgraph)
  mesh = evaluated.to_mesh()
  try:
    mesh.calc_loop_triangles()
    positions = numpy.empty(len(mesh.vertices) * 3, dtype=numpy.float64)
    mesh.vertices.foreach_get("co", positions)
    triangles = numpy.empty(len(mesh.loop_triangles) * 3, dtype=numpy.int64)
    mesh.loop_triangles.foreach_get("vertices", triangles)
    passable = passableTriangles(mesh, [slot.material for slot in evaluated.material_slots], marked)
  finally:
    evaluated.to_mesh_clear()
  return positions.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3], triangles.reshape(-1, 3)[~passable]


def collisionTriangles():
  """What the client collides with in the zone as exported: the world triangles of every shipped terrain, boundary (a wall's facing
  both ways, as the archive holds it), mesh, collection instance's parts (nested instances included), and client model placed as scenery
  (an interactive piece is a server row, which the zone's collision never holds), without those players pass through; {positions, triangles, owners (each triangle's index into ownerNames), ownerNames}. Reference content, guides, regions,
  sketches, and entries do not ship, so none of them is here."""
  bpy.context.view_layer.update()
  depsgraph = bpy.context.evaluated_depsgraph_get()
  shipped, _, _ = classifyObjects()
  positions, triangles, owners, ownerNames, offset = [], [], [], [], 0
  for sceneObject, role in shipped:
    marked = bridgeMeshAccess.passableProperty in sceneObject
    if role == "boundary":
      arrays = bridgeBoundaries.boundaryArrays(sceneObject, depsgraph)
      parts = [(arrays["positions"], arrays["triangles"])]
    elif role in ("terrain", "mesh") or (role == "clientModel" and clientRowOf(sceneObject) is None):
      parts = [solidTriangles(sceneObject, depsgraph, numpy.array(sceneObject.matrix_world), marked)]
    elif role == "instance":
      parts = [
        solidTriangles(member, depsgraph, numpy.array(sceneObject.matrix_world @ matrix), marked or bridgeMeshAccess.passableProperty in member)
        for member, matrix in bridgeMeshAccess.collectionParts(sceneObject.instance_collection)
      ]
    else:
      continue
    for partPositions, partTriangles in parts:
      positions.append(partPositions)
      triangles.append(partTriangles + offset)
      owners.append(numpy.full(len(partTriangles), len(ownerNames), dtype=numpy.int64))
      offset += len(partPositions)
    ownerNames.append(sceneObject.name)
  if not positions:
    return {"positions": numpy.zeros((0, 3)), "triangles": numpy.zeros((0, 3), dtype=numpy.int64), "owners": numpy.zeros(0, dtype=numpy.int64), "ownerNames": ownerNames}
  return {"positions": numpy.concatenate(positions), "triangles": numpy.concatenate(triangles), "owners": numpy.concatenate(owners), "ownerNames": ownerNames}


def collisionSurfaces(collision):
  """Ray casts (bridgeMeshAccess.PlayerSurfaces) against collisionTriangles' collision, a tree per shipped object named by it; None when
  the zone ships nothing players collide with."""
  trees = []
  for index, name in enumerate(collision["ownerNames"]):
    used, corners = numpy.unique(collision["triangles"][collision["owners"] == index], return_inverse=True)
    if len(used):
      positions = collision["positions"][used]
      tree = mathutils.bvhtree.BVHTree.FromPolygons(positions.tolist(), corners.reshape(-1, 3).tolist())
      trees.append(bridgeMeshAccess.surfaceTree(name, mathutils.Matrix.Identity(4), tree, positions))
  return bridgeMeshAccess.PlayerSurfaces(trees=trees) if trees else None


def mergeArrays(parts):
  offsets = numpy.cumsum([0] + [len(part["positions"]) for part in parts[:-1]])
  return {
    "positions": numpy.concatenate([part["positions"] for part in parts]), "normals": numpy.concatenate([part["normals"] for part in parts]),
    "uvs": numpy.concatenate([part["uvs"] for part in parts]),
    "triangles": numpy.concatenate([part["triangles"] + offset for part, offset in zip(parts, offsets)]),
    "materials": [name for part in parts for name in part["materials"]], "passable": numpy.concatenate([part["passable"] for part in parts]),
  }


def placementTransform(sceneObject):
  """An object's world transform as a placement: position, the turns about X, Y, and Z in radians (applied X first, as the zone reader
  composes them), and one scale."""
  location, rotation, scale = sceneObject.matrix_world.decompose()
  turns = rotation.to_euler("XYZ")
  return {"position": [float(component) for component in location], "rotation": [turns.z, turns.y, turns.x], "scale": float(scale[0])}


def isOnePositiveScale(sceneObject):
  scale = sceneObject.matrix_world.to_scale()
  return max(scale) - min(scale) <= uniformScaleTolerance * max(abs(component) for component in scale) and min(scale) > 0


def fileStem(text):
  return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def modelKey(sceneObject, role):
  """The model a shipped mesh or collection instance places: copies sharing a mesh and without modifiers share one, unless one is
  marked passable and the other not; the name is the key's second entry, whether it is marked its last."""
  marked = bridgeMeshAccess.passableProperty in sceneObject
  if role == "mesh":
    return ("mesh", sceneObject.data.name, marked) if not sceneObject.modifiers else ("object", sceneObject.name, marked)
  collection = sceneObject.instance_collection
  return ("collection", collection.name, collection.library.filepath if collection.library else "", marked)


def modelStem(key):
  return fileStem(key[1]) + ("_passable" if key[-1] else "")


def modelFile(sceneObject, role):
  """The model file a shipped mesh or collection instance is placed as."""
  return f"obj_{modelStem(modelKey(sceneObject, role))}.mod"


def libraryStem(material):
  return os.path.splitext(os.path.basename(bpy.path.abspath(material.library.filepath)))[0]


def exportedMaterialNames(materials):
  """Each material's name in the archive, by its full name: its own, or, where another exported material has the same name, a linked
  one's name and its kit file's stem (<name>_<stem>)."""
  counts = collections.Counter(material.name for material in materials)
  return {
    material.name_full: material.name if counts[material.name] == 1 or material.library is None else f"{material.name}_{libraryStem(material)}"
    for material in materials
  }


def collectZoneExport(outputFolder, zoneName):
  depsgraph = bpy.context.evaluated_depsgraph_get()
  materials = {}

  def materialName(material):
    materials.setdefault(material.name_full, material)
    return material.name_full

  shipped, _ = exportedObjects()
  regions = bridgeSwim.swimRegions() + bridgeBoundaries.zoneLineRegions()
  terrainParts, terrainShares, terrainGlow, models, placements, lights, emitters, clientModels = [], [], [], {}, [], [], [], []
  for sceneObject, role in shipped:
    if role == "clientModel":
      clientModels.append({"object": sceneObject.name, "kind": sceneObject[bridgeMeshAccess.clientContentProperty], "model": clientModelOf(sceneObject), "row": clientRowOf(sceneObject)} | placementTransform(sceneObject))
      continue
    if role == "light":
      lights.append(bridgeEnvironment.lightRecord(sceneObject))
      continue
    if role == "emitter":
      emitters.append(bridgeEnvironment.emitterRecord(sceneObject))
      continue
    if role == "terrain":
      part = meshArrays(sceneObject, depsgraph, numpy.array(sceneObject.matrix_world), materialName, bridgeMeshAccess.passableProperty in sceneObject)
      shares = bridgeCaveLight.sceneLightShares(sceneObject)
      terrainParts.append(part)
      terrainShares.append(numpy.ones(len(part["positions"])) if shares is None else shares[part["sourceVertices"]])
      glow = bridgeCaveLight.bakedGlow(sceneObject)
      terrainGlow.append(numpy.zeros((len(part["positions"]), 3)) if glow is None else glow[part["sourceVertices"]])
      continue
    if role == "boundary":
      terrainParts.append(bridgeBoundaries.boundaryArrays(sceneObject, depsgraph))
      terrainShares.append(numpy.ones(len(terrainParts[-1]["positions"])))
      terrainGlow.append(numpy.zeros((len(terrainParts[-1]["positions"]), 3)))
      continue
    key = modelKey(sceneObject, role)
    if key not in models and role == "mesh":
      models[key] = {"stem": modelStem(key), "arrays": meshArrays(sceneObject, depsgraph, numpy.identity(4), materialName, key[-1])}
    elif key not in models:
      parts = [
        meshArrays(member, depsgraph, numpy.array(matrix), materialName, key[-1] or bridgeMeshAccess.passableProperty in member)
        for member, matrix in bridgeMeshAccess.collectionParts(sceneObject.instance_collection)
      ]
      models[key] = {"stem": modelStem(key), "arrays": mergeArrays(parts)}
    placements.append({"key": key, "object": sceneObject.name} | placementTransform(sceneObject))
  exportedNames = exportedMaterialNames(materials.values()) | {None: None}
  arrays, modelList = {}, []
  for index, (key, model) in enumerate(models.items()):
    modelList.append({"file": f"obj_{model['stem']}.mod", "materials": [exportedNames[name] for name in model["arrays"]["materials"]], "arrays": f"model{index}"})
    model["file"] = modelList[-1]["file"]
    for field in ("positions", "normals", "uvs", "triangles", "passable"):
      arrays[f"model{index}_{field}"] = model["arrays"][field]
  terrain = mergeArrays(terrainParts)
  for field in ("positions", "normals", "uvs", "triangles", "passable"):
    arrays[f"terrain_{field}"] = terrain[field]
  shares, glow = numpy.concatenate(terrainShares), numpy.concatenate(terrainGlow)
  bakedLight = bool((shares < 1).any() or (glow > 0).any())
  if bakedLight:
    arrays["terrain_shares"], arrays["terrain_glow"] = shares, glow
  os.makedirs(outputFolder, exist_ok=True)
  numpy.savez(os.path.join(outputFolder, modelArraysFileName), **arrays)
  counts = {}
  placementList = []
  for placement in placements:
    model = models[placement["key"]]
    counts[model["stem"]] = counts.get(model["stem"], 0) + 1
    placementList.append({
      "model": model["file"], "name": f"OBJ_{model['stem']}{counts[model['stem']]:02d}", "object": placement["object"],
      "position": placement["position"], "rotation": placement["rotation"], "scale": placement["scale"],
    })
  return {
    "zone": zoneName, "arrays": os.path.join(outputFolder, modelArraysFileName),
    "terrain": {"file": f"ter_{zoneName}.ter", "materials": [exportedNames[name] for name in terrain["materials"]], "arrays": "terrain", "bakedLight": bakedLight},
    "models": modelList, "materials": [materialRecord(material) | {"name": exportedNames[name]} for name, material in materials.items()],
    "placements": placementList, "lights": lights, "emitters": emitters,
    "regions": regions, "housing": bridgeHousing.collectHousing(), "clientModels": clientModels,
  }
