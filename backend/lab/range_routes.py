from datetime import date

from fastapi import APIRouter
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select

from .audit import record
from .auth import CanCapture, Current, Db, Supervisor, Technician
from .catalog import require_series
from .constants import Shift
from .range_models import RangeSwitch, RangeTable
from .range_service import activate_table, normalize_table, table_by_id, upsert_rule

router = APIRouter(prefix="/ranges", tags=["量程换算"])


class SwitchForm(BaseModel):
    label: str = Field(min_length=2, max_length=48)
    starts_on: date
    starts_shift: Shift


class TableForm(BaseModel):
    series_id: int = Field(gt=0)
    label: str = Field(min_length=2, max_length=64)
    switches: list[SwitchForm] = Field(min_length=1, max_length=12)

    @field_validator("switches")
    @classmethod
    def reject_duplicate_switch_points(cls, switches):
        points = [(item.starts_on, item.starts_shift) for item in switches]
        if len(points) != len(set(points)):
            raise ValueError("同一拍摄班次只能有一个量程切换。")
        return switches


class RuleForm(BaseModel):
    switch_id: int = Field(gt=0)
    measure_id: int = Field(gt=0)
    factor: float = Field(gt=0, allow_inf_nan=False)
    offset: float = Field(default=0.0, allow_inf_nan=False)


@router.get("")
def tables(db: Db, _operator: Current, series_id: int | None = None):
    query = select(RangeTable).order_by(RangeTable.series_id, RangeTable.id.desc())
    if series_id:
        query = query.where(RangeTable.series_id == series_id)
    return [normalize_table(row) for row in db.scalars(query.limit(60))]


@router.post("", status_code=201)
def create_table(form: TableForm, db: Db, operator: Technician):
    # A new table always starts inactive; the supervisor enables it in bulk.
    require_series(db, form.series_id)
    sequence = db.scalar(select(func.count()).select_from(RangeTable)
                         .where(RangeTable.series_id == form.series_id)) or 0
    version = f"V{sequence + 1}"
    table = RangeTable(series_id=form.series_id, label=form.label, version=version,
                       active=False, created_by=operator.username,
                       switches=[RangeSwitch(label=item.label, starts_on=item.starts_on,
                                             starts_shift=item.starts_shift)
                                 for item in form.switches])
    db.add(table)
    record(db, operator.username, "draft_range_table", f"{form.series_id}/{version}")
    db.commit()
    return normalize_table(table)


@router.post("/{table_id}/activate")
def activate(table_id: int, db: Db, operator: Supervisor):
    table, resumed = activate_table(db, table_id, operator.username)
    return {"table": normalize_table(table), "resumed_panel_ids": resumed}


@router.post("/{table_id}/rules")
def fill_rule(table_id: int, form: RuleForm, db: Db, operator: CanCapture):
    table = table_by_id(db, table_id)
    rule, resumed = upsert_rule(db, table.id, form.switch_id, form.measure_id,
                                form.factor, form.offset, operator.username)
    return {"rule": {"id": rule.id, "switch_id": rule.switch_id, "measure_id": rule.measure_id,
                     "factor": rule.factor, "offset": rule.offset},
            "resumed_panel_ids": resumed}
