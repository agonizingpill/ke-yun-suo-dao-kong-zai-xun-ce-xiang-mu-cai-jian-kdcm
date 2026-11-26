from datetime import date, timedelta
from random import Random

from lab.constants import Shift
from lab.range_logic import ConversionRule, RangeContext, RangePoint

CREW = (("duan", "段舟 · 空载记录", "technician"),
        ("ning", "宁芩 · 复核班长", "supervisor"),
        ("qin", "秦山 · 台账查阅", "viewer"))

# The locked set is a synthetic corpus fixture, not a checklist for actual equipment.
MEASURES = (
    ("K-11", "演示巡检凭证确认", "回执码", "训练目录 · K-11", True),
    ("K-12", "演示作业边界见证", "回执码", "训练目录 · K-12", True),
    ("K-13", "演示值守到位确认", "回执码", "训练目录 · K-13", True),
    ("O-21", "回看区间亮暗差", "相对值", "媒体工作站 · 灰度", False),
    ("O-22", "镜头门框偏心", "px", "媒体工作站 · 框差", False),
    ("O-23", "梭形标记点抖动", "px", "媒体工作站 · 跟踪", False),
    ("O-24", "记录板画面裁边", "px", "媒体工作站 · 裁边", False),
    ("O-25", "镜头片段反光段数", "段", "媒体工作站 · 对照", False),
    ("O-26", "时间牌偏移量", "帧", "媒体工作站 · 时间牌", False),
)

CUTOFF = date(2026, 11, 18)

# Each series switches its video-workstation range on its own capture shift.
# ``rules`` maps a measure code to (factor, offset); a missing code means the
# table has no conversion rule for that measure in that range yet.
Y7_SWITCHES = (
    ("量程 B · 增距", date(2026, 11, 6), "dawn",
     {"O-21": (2.0, 0.0), "O-22": (2.0, 0.0), "O-23": (2.0, 0.0),
      "O-24": (2.0, 0.0), "O-25": (2.0, 0.0), "O-26": (2.0, 0.0)}),
    ("量程 C · 缩距", date(2026, 11, 13), "dawn",
     {"O-21": (0.5, 0.0), "O-22": (0.5, 0.0), "O-23": (0.5, 0.0),
      "O-24": (0.5, 0.0), "O-25": (0.5, 0.0), "O-26": (0.5, 0.0)}),
)

# A draft next version of Y7's table whose range C has no time-plate (O-26)
# rule yet; enabling it visibly holds candidates that reach O-26 readings.
Y7_DRAFT_SWITCHES = (
    Y7_SWITCHES[0],
    ("量程 C · 缩距", date(2026, 11, 13), "dawn",
     {"O-21": (0.5, 0.0), "O-22": (0.5, 0.0), "O-23": (0.5, 0.0),
      "O-24": (0.5, 0.0), "O-25": (0.5, 0.0)}),
)

# The second series deliberately switches on a dusk shift, not dawn.
X3_SWITCHES = (
    ("量程 D · 换帧率", date(2026, 11, 9), "dusk",
     {"O-21": (1.25, 0.0), "O-22": (1.25, 0.0), "O-23": (1.25, 0.0),
      "O-24": (1.25, 0.0), "O-25": (1.25, 0.0), "O-26": (1.25, 0.0)}),
)


def _context(switches):
    """Build an immutable context from fixture switches."""
    points, rules, labels = [], {}, {}
    for label, starts_on, starts_shift, entries in switches:
        code = f"{starts_on.isoformat()}/{starts_shift}"
        points.append(RangePoint(starts_on, starts_shift, code))
        labels[code] = label
        rules[code] = {code_name: ConversionRule(factor, offset)
                       for code_name, (factor, offset) in entries.items()}
    return RangeContext(points=tuple(points), rules=rules, labels=labels)


# Historical demo readings were shot on Y7's active table.  X3 has no history.
Y7_ACTIVE_CONTEXT = _context(Y7_SWITCHES)


def marks(label, rng):
    return [1, 1, 1, 15 + 40 * label + rng.uniform(-5, 5),
            24 + 28 * label + rng.uniform(-4, 4), rng.uniform(12, 21),
            rng.uniform(6, 18), rng.randint(0, 7), rng.randint(0, 34)]


def raw_values(context, measure_codes, day, shift, base_values):
    """Store raw workstation readings that convert back to the base values."""
    code = context.range_at(day, shift)
    rules = context.rules.get(code, {})
    converted = []
    for measure, base in zip(measure_codes, base_values, strict=True):
        rule = rules.get(measure)
        converted.append(round((base - rule.offset) / rule.factor, 4) if rule else base)
    return converted


def historical_runs():
    codes = [row[0] for row in MEASURES]
    rng = Random(1080)
    for day in range(1, 19):
        for shift_index, shift in enumerate(Shift):
            label = (day + shift_index) % 2
            day_value = date(2026, 11, day)
            yield {"day": day_value, "ref": f"Y7-{day:02d}-{'A' if shift_index == 0 else 'P'}",
                   "shift": shift, "camera_review": bool(label)}, \
                raw_values(Y7_ACTIVE_CONTEXT, codes, day_value, shift, marks(label, rng))
    for offset, shift in enumerate(Shift, 1):
        day_value = CUTOFF + timedelta(days=offset)
        yield {"day": day_value, "ref": f"Y7-TRIAL-{offset}",
               "shift": shift, "camera_review": False}, \
            raw_values(Y7_ACTIVE_CONTEXT, codes, day_value, shift, marks(0, rng))
