"""Turn supplied blind-reader observations into a recommendation."""

import json
from collections import Counter
from pathlib import Path

from .store import identifier


def assessment_rows(path, runs):
    with Path(path).open("rb") as source:
        raw = source.read(65537)
    if len(raw) > 65536:
        raise ValueError("Assessment evidence is too large")
    document = json.loads(raw)
    pairs = document.get("pairs") if isinstance(document, dict) else None
    if not isinstance(pairs, list) or len(pairs) > 4:
        raise ValueError("Supply up to four assessed pairs")

    recorded = {(run["case_id"], run["side"]): run for run in runs}
    rows = []
    cases, runtime_ids = set(), set()
    for pair in pairs:
        case = pair.get("case") if isinstance(pair, dict) else None
        if not identifier(case) or case in cases:
            raise ValueError("Invalid or repeated assessment case")
        cases.add(case)
        row = {"case": case}
        for side in ("baseline", "trial"):
            run = recorded.get((case, side))
            evidence = pair.get(side)
            runtime = evidence.get("runtime_id") if isinstance(evidence, dict) else None
            if (run is None or not identifier(runtime) or runtime != run["evidence"]["runtime_id"]
                    or runtime in runtime_ids):
                raise ValueError("Assessment runtime does not match a unique completed comparison")
            runtime_ids.add(runtime)
            scores = evidence.get("scores")
            preserved = evidence.get("preserved")
            if (type(preserved) is not bool or not isinstance(scores, list) or len(scores) != 2
                    or any(not isinstance(reading, list) or not reading
                           or any(type(score) is not bool for score in reading) for reading in scores)):
                raise ValueError("Each side needs two question score lists and a preservation result")
            row[side] = {"runtime_id": runtime, "scores": scores, "preserved": preserved}
        if len({len(reading) for side in ("baseline", "trial") for reading in row[side]["scores"]}) != 1:
            raise ValueError("Both readings and sides must score the same questions")
        baseline, trial = (recorded[(case, side)] for side in ("baseline", "trial"))
        if baseline["input_sha"] != trial["input_sha"]:
            raise ValueError("Assessment sides have different fixed inputs")
        topic = trial["evidence"].get("topic")
        row["topic"] = topic if baseline["evidence"].get("topic") == topic else None
        row["material_hashes"] = sorted(set(trial["evidence"]["conditions"]["material"].values()))
        rows.append(row)
    return sorted(rows, key=lambda row: row["case"])


def verdict(rows):
    topics = Counter(row["topic"] for row in rows)
    if None in topics or sorted(topics.values()) != [2, 2]:
        return "extend", "고정 자료 두 주제에서 각 두 쌍의 채점 근거가 필요합니다."
    materials_by_topic = {topic: {tuple(row["material_hashes"]) for row in rows if row["topic"] == topic}
                          for topic in topics}
    first_materials, second_materials = materials_by_topic.values()
    if () in first_materials | second_materials or first_materials & second_materials:
        return "extend", "각 주제를 뒷받침하는 서로 다른 고정 자료가 필요합니다."
    if any(not row["trial"]["preserved"] for row in rows):
        return "rollback", "시험판의 원자료 보존에 실패한 사례가 있습니다."

    directions = []
    for pair in rows:
        baseline = pair["baseline"]["scores"]
        trial = pair["trial"]["scores"]
        deltas = [sum(after) - sum(before) for before, after in zip(baseline, trial)]
        variation = sum(first != second for readings in (baseline, trial)
                        for first, second in zip(*readings))
        direction = 0
        if min(deltas) > variation:
            direction = 1
        elif max(deltas) < -variation:
            direction = -1
        directions.append(direction)
    if all(direction == 1 for direction in directions):
        return "keep", "두 주제의 각 두 쌍에서 반복 채점 변동을 넘는 이해도 개선과 원자료 보존을 확인했습니다."
    if directions.count(-1) >= 2:
        return "rollback", "반복 채점 변동을 넘는 이해도 하락이 두 쌍 이상에서 확인됐습니다."
    return "extend", "이해도 차이가 반복 채점의 변동을 넘지 못했거나 사례별로 엇갈립니다."
