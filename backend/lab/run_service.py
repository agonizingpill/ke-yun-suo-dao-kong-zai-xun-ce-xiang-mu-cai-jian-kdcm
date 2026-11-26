from fastapi import HTTPException
from sqlalchemy import select

from .audit import record
from .catalog import require_series
from .catalog_models import Measure
from .range_service import annotate_run, contexts_by_series, optional_measure_ids, series_context
from .run_models import CheckMark, WatchRun


def normalize_run(row, context=None, optional_ids=frozenset()):
    data = {"id": row.id, "series_id": row.series_id, "ref": row.ref, "day": row.day.isoformat(),
            "shift": row.shift, "camera_review": row.camera_review, "recorder": row.recorder,
            "marks": [{"measure_id": mark.measure_id, "value": mark.value} for mark in row.marks]}
    if context is not None:
        data.update(annotate_run(row, context, optional_ids))
    return data


def normalize_runs(db, rows):
    contexts = contexts_by_series(db, {row.series_id for row in rows})
    optional_ids = optional_measure_ids(db)
    return [normalize_run(row, contexts.get(row.series_id), optional_ids) for row in rows]


def record_run(db, body, actor):
    require_series(db, body.series_id)
    book = {row.id: row for row in db.scalars(select(Measure))}
    submitted = {mark.measure_id for mark in body.marks}
    if submitted - book.keys():
        raise HTTPException(422, "存在未登记的巡测项目。")
    protected = [row.label for key, row in book.items() if row.locked and key not in submitted]
    if protected:
        raise HTTPException(409, f"记录缺少锁定项目：{'、'.join(protected)}。")
    # Readings are stored raw.  The capture shift (day + shift) decides which
    # range they belong to, so a late record filed today is converted with the
    # range it was shot on.  When no rule exists yet, the raw reading is still
    # accepted; fitting will hold the candidate until the table is filled in.
    row = WatchRun(**body.model_dump(exclude={"marks"}), recorder=actor,
                   marks=[CheckMark(**mark.model_dump()) for mark in body.marks])
    db.add(row)
    record(db, actor, "record_shadow_run", body.ref)
    db.commit()
    context, _ = series_context(db, body.series_id)
    return normalize_run(row, context, optional_measure_ids(db))
