import logging

from fastapi import HTTPException
from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy import select

from .audit import record
from .catalog import require_series
from .catalog_models import Measure
from .constants import PanelState
from .panel_models import Panel
from .range_logic import BASE_RANGE, BASE_RANGE_LABEL, ConversionRule, RangeContext, RangePoint
from .range_models import RangeRule, RangeSwitch, RangeTable
from .run_models import WatchRun
from .settings import QUEUE_KEY, REDIS_URL

logger = logging.getLogger("ropeway.ranges")


def base_context() -> RangeContext:
    return RangeContext(labels={BASE_RANGE: BASE_RANGE_LABEL})


def context_for_table(table: RangeTable | None) -> RangeContext:
    """Freeze one table version into an immutable context.

    Callers build this once at the start of a fit; later table switches cannot
    change what an already-running fit reads.
    """
    if table is None:
        return base_context()
    points = tuple(RangePoint(switch.starts_on, switch.starts_shift, str(switch.id))
                   for switch in table.switches)
    rules = {str(switch.id): {rule.measure_id: ConversionRule(rule.factor, rule.offset)
                              for rule in switch.rules}
             for switch in table.switches}
    labels = {BASE_RANGE: BASE_RANGE_LABEL}
    labels.update({str(switch.id): switch.label for switch in table.switches})
    return RangeContext(points=points, rules=rules, labels=labels)


def table_label(table: RangeTable | None) -> str:
    if table is None:
        return BASE_RANGE_LABEL
    return f"{table.version} · {table.label}"


def active_table(db, series_id, *, lock=False):
    query = (select(RangeTable)
             .where(RangeTable.series_id == series_id, RangeTable.active.is_(True))
             .order_by(RangeTable.id))
    row = db.scalar(query.with_for_update() if lock else query)
    return row


def table_by_id(db, table_id, *, lock=False):
    query = select(RangeTable).where(RangeTable.id == table_id)
    row = db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise HTTPException(404, "找不到换算表。")
    return row


def series_context(db, series_id) -> tuple[RangeContext, RangeTable | None]:
    table = active_table(db, series_id)
    return context_for_table(table), table


def contexts_by_series(db, series_ids) -> dict[int, RangeContext]:
    wanted = {int(item) for item in series_ids}
    contexts = {series_id: base_context() for series_id in wanted}
    if not wanted:
        return contexts
    tables = db.scalars(select(RangeTable)
                        .where(RangeTable.series_id.in_(wanted), RangeTable.active.is_(True))
                        .order_by(RangeTable.id))
    for table in tables:
        contexts[table.series_id] = context_for_table(table)
    return contexts


def normalize_table(row: RangeTable):
    return {
        "id": row.id, "series_id": row.series_id, "label": row.label,
        "version": row.version, "active": row.active, "created_by": row.created_by,
        "switches": [{
            "id": switch.id, "label": switch.label, "starts_on": switch.starts_on.isoformat(),
            "starts_shift": switch.starts_shift,
            "rules": [{"id": rule.id, "measure_id": rule.measure_id, "factor": rule.factor,
                       "offset": rule.offset} for rule in sorted(switch.rules, key=lambda r: r.measure_id)],
        } for switch in sorted(row.switches, key=lambda s: (s.starts_on, s.starts_shift == "dusk"))],
    }


def runs_for_cutoff(db, series_id, cutoff_day):
    return list(db.scalars(select(WatchRun).where(
        WatchRun.series_id == series_id, WatchRun.day <= cutoff_day,
    ).order_by(WatchRun.day, WatchRun.id)))


def optional_measures(db):
    return list(db.scalars(select(Measure).where(Measure.locked.is_(False)).order_by(Measure.id)))


def describe_stuck(run: WatchRun, measure: Measure, conversion):
    return {"run_ref": run.ref, "day": run.day.isoformat(), "shift": run.shift,
            "measure_id": measure.id, "measure_code": measure.code,
            "measure_label": measure.label, "unit": measure.unit,
            "range_code": conversion.range_code, "range_label": conversion.range_label,
            "raw": conversion.raw}


def prepare_samples(runs, measures, context: RangeContext):
    """Convert complete sample runs to the base unit.

    Returns ``(samples, stuck)``.  A run is only a sample when it carries every
    requested measure.  Readings that fall into a switched range without a
    rule keep their raw value in the sample but are reported as stuck, which
    holds the candidate instead of silently mixing units.
    """
    from .rfe_ranker import Sample  # keep the math module free of ORM imports

    requested = [item.id for item in measures]
    wanted = set(requested)
    samples, stuck = [], []
    for run in runs:
        by_id = {mark.measure_id: mark.value for mark in run.marks}
        if not wanted.issubset(by_id):
            continue
        values = []
        for measure in measures:
            conversion = context.convert(measure, run.day, run.shift, by_id[measure.id])
            if not conversion.converted:
                stuck.append(describe_stuck(run, measure, conversion))
            values.append(conversion.value)
        samples.append(Sample(day=run.day, shift=run.shift,
                              label=int(run.camera_review), values=tuple(values)))
    return samples, stuck


def optional_measure_ids(db) -> set[int]:
    return set(db.scalars(select(Measure.id).where(Measure.locked.is_(False))))


def annotate_run(run: WatchRun, context: RangeContext, optional_ids=frozenset()):
    code = context.range_at(run.day, run.shift)
    missing = 0
    if code != BASE_RANGE:
        rules = context.rules.get(code, {})
        missing = sum(1 for mark in run.marks
                      if mark.measure_id in optional_ids and mark.measure_id not in rules)
    return {"range_code": code, "range_label": context.label(code), "range_missing": missing}


def notify(panel_ids):
    if not panel_ids:
        return
    try:
        queue = Redis.from_url(REDIS_URL, socket_timeout=3, socket_connect_timeout=2)
        for panel_id in panel_ids:
            queue.lpush(QUEUE_KEY, panel_id)
    except RedisError:
        logger.warning("Redis delayed; resumable candidates remain in DB")


def sync_held_panels(db, series_id) -> list[int]:
    """Re-evaluate held candidates against the current active table.

    Candidates that no longer have stuck readings go back to the queue; the
    worker restarts their fit automatically.  Candidates still missing rules
    keep their held details refreshed against the new table version.
    """
    table = active_table(db, series_id)
    context = context_for_table(table)
    label = table_label(table)
    table_id = table.id if table is not None else None
    measures = optional_measures(db)
    resumed = []
    held = list(db.scalars(select(Panel).where(
        Panel.series_id == series_id, Panel.state == PanelState.HELD,
    ).with_for_update()))
    for panel in held:
        runs = runs_for_cutoff(db, panel.series_id, panel.cutoff_day)
        _, stuck = prepare_samples(runs, measures, context)
        panel.range_table_id, panel.range_version = table_id, label
        if stuck:
            panel.held = stuck
            panel.explanation = f"仍有 {len(stuck)} 笔读数缺少换算规则，继续挂起。"
        else:
            panel.state, panel.held = PanelState.QUEUED, None
            panel.explanation = "换算表已补齐，已自动重新排队拟合。"
            resumed.append(panel.id)
    return resumed


def activate_table(db, table_id, actor):
    """Bulk-enable one conversion table for its series.

    The whole swap is one transaction.  If anything fails the old version stays
    active; only after a successful commit are held candidates resumed.
    """
    table = table_by_id(db, table_id, lock=True)
    series = require_series(db, table.series_id, lock=True)
    db.refresh(table)
    if not table.switches:
        raise HTTPException(409, "换算表没有生效拍摄班次，不能整批启用，旧版继续有效。")
    previous = active_table(db, table.series_id, lock=True)
    if previous is not None and previous.id == table.id:
        return table, []
    try:
        if previous is not None:
            previous.active = False
            db.flush()
        table.active = True
        db.flush()
        resumed = sync_held_panels(db, table.series_id)
        record(db, actor, "activate_range_table", f"{series.code}/{table.version}")
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        logger.exception("Range table switch failed; previous version retained")
        raise HTTPException(409, "换算表切换失败，旧版继续有效，请稍后重试。") from exc
    notify(resumed)
    return table, resumed


def upsert_rule(db, table_id, switch_id, measure_id, factor, offset, actor):
    table = table_by_id(db, table_id, lock=True)
    switch = db.scalar(select(RangeSwitch).where(
        RangeSwitch.id == switch_id, RangeSwitch.table_id == table.id,
    ).with_for_update())
    if switch is None:
        raise HTTPException(404, "找不到该换算表的生效班次。")
    measure = db.get(Measure, measure_id)
    if measure is None or measure.locked:
        raise HTTPException(422, "只能为自选观察项目配置换算规则。")
    rule = db.scalar(select(RangeRule).where(
        RangeRule.switch_id == switch.id, RangeRule.measure_id == measure.id,
    ).with_for_update())
    if rule is None:
        rule = RangeRule(measure_id=measure.id)
        # Append through the relationship so an already-loaded switch reflects
        # the new rule when held candidates are re-checked below.
        switch.rules.append(rule)
    rule.factor, rule.offset = factor, offset
    db.flush()
    resumed = sync_held_panels(db, table.series_id) if table.active else []
    record(db, actor, "fill_range_rule", f"{table.version}/{switch.label}/{measure.code}")
    db.commit()
    notify(resumed)
    return rule, resumed
