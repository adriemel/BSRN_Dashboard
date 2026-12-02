# Plot recipes (plot_event.py)

Always: one story per figure; two-line title: `--title` = station and period (bold), `--finding` = phenomenon and magnitude (factual); station metadata is added as a third, small line automatically; UTC axis, local-time top axis when the audience is public (`--local-offset`, with the zone name in `--local-label`), view the PNG before presenting.

| Event | Panels | Options |
|---|---|---|
| Solar eclipse | `sw` (+ `lw` only if LW is part of the point) | `--ref --ref-vars DIR,SWD,DIF`, `--highlight C1|C4|eclipse`, annotate maximum with DIR/ref value, window ~2 h before C1 to 1 h after C4 |
| Dust / smoke episode (days) | `sw,lw` or `sw,ratio` | `--start/--end` spanning the episode plus clear days before; `--ref --ref-vars DIR`; `--size wide` |
| Single-day instrument artifact | `sw,ratio,met,qc` | highlight the affected period, annotate the step or cleaning minute |
| Station in cloud / fog / dew | `sw,lw,met` | include the preceding evening (`--start` the day before) |
| Tropical cyclone remnants | `sw,lw,met` | multi-day window, highlight passage |
| Albedo / snow | `sw,up,met` | |
| Tropical cyclone / front passage, SYNOP | `pres,wdir,wspd,synmet` (+ `sw,lw` if radiation exists) | `--synop auto` or DOI/CSV; 3 to 4 day window; highlight the pressure minimum; annotate tendencies on `pres`, rotation on `dd`; `--footer-extra` for the track source |

Sizes: `wide` 12x7 in (website, slides), `square` 8x8 (LinkedIn feed), `tall` 8x11 (report page), `slide` 16:9.
Annotation syntax: `--annotate "2026-09-28T08:29|SWD|dome cleaned"` (time|series|text; series sets the panel and arrow height; if the series value is missing a dashed vertical line is drawn instead).
Highlight syntax: `--highlight "2026-08-12T17:58|2026-08-12T19:30|eclipse"`.
Style: `STYLE` (palette: SWD #0E8A8A, DIR #D18F1D, DIF #CC5C9A (pink), SumSW #8E949B, highlight #C9C3DB), `LW_MAIN`/`LW_REF` (1.4/1.0 pt), `LEG` (legends upper left; met panel lower left in a reserved strip below the curves, `MET_LEGEND_PAD`) and `LAYOUT` (margins in inches: title gap, footer space, divider; footer font `FOOT_FS` 8 pt) at the top of plot_event.py.
Annotation offsets: `"time|PARAM|text|dx_hours|dy_frac"` moves the label box away from legends and curves; check every label against the legends. In a crowded met panel, drop a non-essential annotation and explain it in the text instead.
SYNOP: `--annotate` series names `pres`, `dd` (placed on the unwrapped direction axis), `ff`, `Tsyn`, `Td`; visibility cannot be annotated. Visibility is converted from the WMO VV code (table 4377) to km. The wind-direction axis puts the 360/0 cut in the emptiest sector of the window.
