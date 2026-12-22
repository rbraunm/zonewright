"""A pass: one goal worked in some regions, kept only when a judge who does not know which picture is which prefers it to the zone as it
stood. The zone as the pass found it is always among the candidates, so a pass that only moves things about is taken back rather than
built on, and several variants of one pass can stand against each other. Records are JSON files under the tooling root, one folder per
work file; the pass in progress is the one without an end."""
import datetime
import json
import random
import string

import checkpoints

start = "start"
# A judge holds no more pictures of one view apart than this.
mostCandidates = 4


def passFolder(toolingRoot, workFile):
  return toolingRoot / "passes" / checkpoints.workFileKey(workFile)


def readPasses(toolingRoot, workFile):
  return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(passFolder(toolingRoot, workFile).glob("*.json"))]


def writePass(toolingRoot, record):
  folder = passFolder(toolingRoot, record["workFile"])
  folder.mkdir(parents=True, exist_ok=True)
  (folder / f"{record['pass']}.json").write_text(json.dumps(record, indent=1), encoding="utf-8")


def openPass(toolingRoot, workFile):
  return next((record for record in readPasses(toolingRoot, workFile) if record["ended"] is None), None)


def requirePass(toolingRoot, workFile):
  record = openPass(toolingRoot, workFile)
  if record is None:
    raise ValueError("No pass is in progress; startPass begins one")
  return record


def newPass(workFile, goal, regions, views):
  if not goal.strip():
    raise ValueError("A pass needs its goal: the one thing about these regions a player should see change")
  now = datetime.datetime.now(datetime.UTC)
  return {
    "pass": now.strftime("%Y%m%d-%H%M%S"), "workFile": workFile, "goal": goal, "regions": regions, "views": views,
    "candidates": {}, "seal": None, "ended": None,
  }


def requireNewCandidate(record, name):
  if not name.strip() or name in record["candidates"]:
    raise ValueError(f"A variant needs a name of its own; the pass holds {list(record['candidates'])}")
  if len(record["candidates"]) >= mostCandidates:
    raise ValueError(f"A judge compares at most {mostCandidates} pictures of a view, the start among them; the pass holds {list(record['candidates'])}")


def addCandidate(record, name, checkpoint, renders):
  record["candidates"][name] = {"checkpoint": checkpoint, "renders": renders}
  record["seal"] = None


def seal(record):
  """Letters for the candidates, drawn anew for every view, so neither the order nor a run of answers tells which is which."""
  names = list(record["candidates"])
  if len(names) < 2:
    raise ValueError("The pass holds nothing to compare with its start: change the zone, then keepVariant")
  shuffler = random.SystemRandom()
  record["seal"] = {}
  for view in record["views"]:
    shuffler.shuffle(names)
    record["seal"][view["name"]] = dict(zip(string.ascii_uppercase, names))
  return record["seal"]


def tally(record, verdicts, broken):
  """The candidate the judge's picks choose. verdicts {view: letter or "same"}, every view answered; broken [{view, letter}] names
  pictures showing something no player should see. A view a candidate breaks and the start does not is no win for it, however it was
  liked: that costs the view and not the pass, since what is broken is most often a prop to put right (toFix). The candidate preferred
  in the most views wins; it must beat the start, or the start stands."""
  if record["seal"] is None:
    raise ValueError("The pass was not judged since its last change; judgePass draws the sheets to judge")
  sealed = record["seal"]
  if set(verdicts) != set(sealed):
    raise ValueError(f"Give a verdict for every view: {sorted(set(sealed) - set(verdicts))} missing, {sorted(set(verdicts) - set(sealed))} not of this pass")
  for view, letter in [*verdicts.items(), *((item["view"], item["letter"]) for item in broken)]:
    if view not in sealed or letter not in sealed[view] and letter != "same":
      raise ValueError(f"'{letter}' is no picture of view '{view}'; its letters are {list(sealed.get(view, {}))}, or \"same\"")
  wins = {name: 0 for name in record["candidates"]}
  breaks = {name: {item["view"] for item in broken if sealed[item["view"]][item["letter"]] == name} for name in wins}
  picks = {view: "same" if letter == "same" else sealed[view][letter] for view, letter in verdicts.items()}
  for view, name in picks.items():
    if name == start or name != "same" and view not in breaks[name] - breaks[start]:
      wins[name] += 1
  winner = max(wins, key=lambda name: (wins[name], name == start))
  return {"winner": winner, "wins": wins, "picks": picks, "toFix": [item for item in broken if sealed[item["view"]][item["letter"]] == winner]}
