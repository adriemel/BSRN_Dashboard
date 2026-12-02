# Signatures and discriminating tests

Read the relevant sections before concluding. Each entry: what it looks like, how to tell it apart, what to check in the data.

## Contents
1. Atmospheric: eclipse, dust, smoke, volcanic aerosol, clouds/cloud enhancement, station in cloud / fog, tropical cyclone
2. Instrument: dome contamination (dew, frost, rime, snow, rain/fog residue, dust, bird droppings), thermal offset, ventilation failure, tracker/shading problems, pyrheliometer window, sensor change, timestamp offset
3. Handling and site: cleaning/maintenance, shadows and horizon obstructions

## 1. Atmospheric

**Solar eclipse.** DIR, DIF and SWD all drop by roughly the same fraction (the solar disk shrinks; diffuse comes from that same reduced source), smooth and symmetric about maximum, no high-frequency noise, LWD unchanged. DIR/ref minimum approximates the unobscured fraction of the limb-darkened disk, so it is lower than 1 minus the geometric obscuration. Check against eclipse geometry for the station coordinates (C1-C4 times; does it end after sunset?). Air temperature may dip by tenths of a degree to a few degrees with lag. Closure stays near 1.

**Mineral dust (e.g. Saharan, "calima").** DIR strongly reduced and smooth (no cloud spikes), DIF increased, SWD mildly reduced, so diffuse fraction rises under a cloud-free sky. Onset and decay over hours to days. LWD slightly increased (dust is LW-active). AERONET: high AOD, Ångström <0.5. At mountain stations the layer can be above, at, or below the station: compare with the station's clear reference days, and with radiosonde/inversion height.

**Wildfire smoke.** Like dust in DIR/DIF, but Ångström high (>1.5), little LWD effect, often reddish sky reports. Long-range transport layers can be thin and elevated.

**Volcanic aerosol / ash.** Sudden DIR drop with plume arrival; sulphate aerosol persists for weeks to months as a DIR deficit across many stations.

**Clouds and cloud enhancement.** DIR toggles between ~0 and clear-sky values, SWD spikes above clear-sky (enhancement up to ~1.3-1.5x clear-sky GHI at broken cumulus edges), DIF very variable. QC comparison flags scatter during transients because pyranometers and pyrheliometers respond differently and the tracker integrates differently; this is expected and not a fault. LWD rises toward σT⁴ under low, warm cloud.

**Station in cloud / fog.** RH 95-100%, LWD close to σT2⁴ (effective emissivity 0.95-1.0), DIR ~0, DIF ≈ SWD, small diurnal T range. Consequences for following hours: wet or rimed domes, see section 2.

**Tropical cyclone (or remnants).** Hours to days of thick high and mid cloud ahead (DIR suppressed, DIF high), then rain bands; LWD elevated, pressure trend in P. Remote systems act mainly through moisture plumes and cirrus shields.

## 2. Instrument

**Dome contamination by water (dew, fog droplets, rain), frost, rime, snow.** Typically after a night in cloud, a clear radiative night, or precipitation. SWD (or DIF) is low relative to DIR·cosZ+DIF, and the deficit varies with sun angle (droplets act as lenses; the closure can even be >1 first, then <1). Ends either gradually (evaporation, ventilator heating) or abruptly (cleaning). Check RH and T2 the night before, and whether only one sensor is affected (each dome sees its own history). Frost or rime needs T2 near or below 0 °C.
Test: day-by-day closure baseline shows a one-off; SWU continuous through the recovery (SWU sensor looks down, rarely affected).

**Dome contamination by dust, salt, droppings.** Persistent negative SWD bias that accumulates over days and resets at cleaning. Look at the closure trend across days and steps at cleaning times.

**Pyrheliometer window wet or soiled.** DIR low against reference days while DIF and SWD/SumSW behave; recovers gradually as the window dries. Hard to separate from real aerosol with radiation data alone: AERONET or a sun photometer at the site decides.

**Tracker or shading-ball problems.** Two cases, and they look different in the closure:
- *Shading ball alone off* (separate shading device, pyrheliometer still on the sun): DIF jumps toward SWD while DIR stays, so DIR·cosZ + DIF exceeds SWD and the closure SWD/SumSW drops well below 1.
- *Whole tracker off the sun* (pyrheliometer and shading ball on one tracker, the usual BSRN setup): DIR falls to near 0 and DIF rises to SWD **at the same time**, so SWD = DIR·cosZ + DIF still closes and the BSRN comparison tests do not flag it. Detect it with off-sun proof minutes instead: DIF/SWD ≥ 0.9, DIR < 0.35 of clear-sky DIR, and evidence that the sun reached the pyranometers (SWD ≥ 0.5·DIRcs·cosZ + 1.5·DIFcs, or SWD_max above 0.8·DIRcs·cosZ + 1.5·DIFcs), at SZA < 80°. Overcast cannot give that SWD with DIF = SWD. Under overcast the tracker state cannot be proven; it carries over from the last proven state.
- The end of an episode is a **capture step**: within 1-3 min DIR jumps to its clear-sky value, DIF drops to clear-sky diffuse, SWD is continuous; DIR/DIF often drop out for 1-2 min during the slew.
- DIR at 2-7 % of clear-sky while off-sun means the pyrheliometer sees the solar aureole: the tracker follows the sun with an offset of a few degrees (more than ~3°, otherwise the ball would partly shade DIF). Near 0 means parked or far off.
- If capture happens at a **constant solar elevation** over weeks (not a constant clock time), the cause is geometric: open-loop pointing offset (clock, coordinates, levelling, north alignment) that the sun sensor only corrects once the offset is inside its capture range, or an obstruction of the sun sensor. Separate them with the season in which the morning sun crosses the same azimuth/elevation band: obstruction recurs then, a configuration change does not. Case SEL 2026: capture at 31° elevation every clear morning 23 Jul-14 Sep; April (same band) clean, so configuration.
- A sub-degree offset does not remove DIR but shows as a closure step when it is fixed: DIR a few % low and DIF 20-30 W/m² high with SWD unchanged (ball partly off). Window soiling lowers DIR without raising DIF.
- After a power cut or maintenance the tracker may not find the sun for a day or two (SEL 7-8 Apr 2026). Also check the same time on neighbouring days for a recurring pattern.
- Low-sun false positives: at SZA > 80° a fully shaded SWD can still reach 60 % of a clear-sky SWD that is diffuse-dominated. Do not use a clearness threshold there; require beam evidence.
- Day grouping: use local solar days (UTC + lon/15 h). At western stations the local evening runs past 00 UTC and a UTC day splits one local day.

**Non-physical SWD after an outage.** When other channels drop out and SWD keeps reporting, check SWD against the clear-sky envelope: smooth SWD (SWD_sd ≈ 1 W/m²) more than ~15 % above clear-sky SWD for ≥ 30 min, a flat plateau across a large SZA range, 1-min minima of ~1 W/m² at SZA < 70°, or ~0 W/m² in daylight. Case SEL 5 Apr 2026: SWD jumped 280 → 560 W/m² at the outage minute, held 944-972 W/m² for SZA 18-39°, then read 1 W/m² from SZA 62°. Contrast with a real thunderstorm: daylight SWD of 1-5 W/m² that falls gradually, with a T2 drop, RH rise and LWD ≈ σT⁴ (SEL 1 Apr 2026, keep).

**Recurring gaps at a fixed clock time** on most days (e.g. DIF around sunrise and sunset) are station-side filters, not events. Report them once as station practice.

**Thermal offset.** Negative night-time SWD/DIF (to around -5 W/m² or lower), worse under clear, dry skies; also a daytime underestimate in DIF. Not an event; mention only if it matters for the question.

**Ventilation failure / heater issues.** Night-time offset changes, dew or frost where previously absent.

**Sensor change or calibration change.** Step in a parameter at a specific timestamp, closure baseline shifts permanently. Check the PANGAEA parameter comments ("Changed to WRMC No. ... at <time>"): `meta.json` lists the instruments.

**Timestamp offset.** Diurnal curves shifted against solar geometry: sunrise/sunset in DIR offset by a fixed number of minutes on all days; SWD peak not symmetric about solar noon on clear days. Compare DIR rise times with SZA=90° across clear days.

## 3. Handling and site

**Cleaning / maintenance.** The 1-min minimum collapses (hand or cloth over the dome: min near 0) and the sd spikes for 1-3 minutes, the mean jumps to a new level, the beam is steady (DIR_min ≥ 0.95 DIR). Often several instruments in sequence over 5-15 minutes, at local working hours. Data gaps of 1-2 minutes in between are typical. Confirm via the station logbook (ask the station scientist).
Most 1-min minimum collapses are cloud transients: SWD_min and DIR_min collapse together. Handling shows as one channel collapsing while its partner stays steady (DIR_min collapse with SWD_min steady; DIF_min collapse with DIR_min steady), as DIF unshaded in clear sky while DIR is missing, or as an LWD spike of > 20 W/m² that reverts within minutes (warm hand or body near the dome).

**Shadows and horizon obstructions.** Recurring at the same solar azimuth/elevation on every clear day, drifting slowly with season; DIR affected if the obstruction blocks the beam, SWD and DIF if the shadow falls on the pyranometer. Check the horizon dataset if the station table lists one (PANGAEA horizon DOI) and test recurrence on clear days. A sunrise blip with DIR dropping back to 0 that does not recur is cloud, not horizon.

**Ground disturbances (SWU, LWU).** People, vehicles, snow clearing under the downward-looking sensors: SWU minimum collapses under a steady beam. Usually irrelevant unless the question is about albedo.
