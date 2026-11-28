"""Deterministic February sampling sheets for the Xiguan conservation workshop."""
from datetime import date

from domain.contracts import ArcadeSpan, RainTrial, TileProfile

TILES = (
    TileProfile(code="WK-21", revision=1, lip_style="hook", width_mm=156, supplier="西关旧瓦合作社"),
    TileProfile(code="WK-25", revision=2, lip_style="channel", width_mm=142, supplier="海珠小瓦坊"),
)

SPANS = (
    ArcadeSpan(
        span_code="ENNING-27A", site_name="恩宁路 27 号骑楼东跨",
        lip_projection_mm=480, pedestrian_line_mm=1120, clearance_mm=90,
    ),
    ArcadeSpan(
        span_code="ENNING-29B", site_name="恩宁路 29 号骑楼南跨",
        lip_projection_mm=565, pedestrian_line_mm=1055, clearance_mm=125,
    ),
)


def rain_sheets(tile_index):
    elevations = [
        (10, 30, -2), (10, 90, 2), (26, 30, 2), (26, 90, -2), (16, 52, 0), (20, 74, 1),
    ]
    for day in range(1, 6):
        for index, (slope, rain, wind) in enumerate(elevations, start=1):
            bias = (day * 19 + index * 13 + tile_index * 7) % 15 - 7
            landing = 125 - 18 * tile_index + 4.4 * slope + 1.8 * rain + 0.09 * slope * rain + 13 * wind + bias
            yield RainTrial(
                rig_session=f"FEB{day:02d}", tray_file=f"wk-{tile_index + 1}-tray-feb{day:02d}.csv",
                reading_no=index, measured_on=date(2026, 2, day),
                slope_deg=slope, rain_mm_h=rain, crosswind_m_s=wind, landing_mm=round(landing, 1),
            )
