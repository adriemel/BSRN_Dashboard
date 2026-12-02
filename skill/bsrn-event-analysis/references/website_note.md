# BSRN website note (bsrn.awi.de, "Surface radiation measurements" accordion)

Every event log ends with a section `### BSRN website note` containing the exact text to paste into the accordion on https://bsrn.awi.de/surface-radiation-measurements/. Write it only when the figure is worth publishing; otherwise write "not suitable for the website: <reason>".

## Audience and register
Interested public, students, users new to BSRN. Plain language, no QC jargon (no "closure", "flag", "eps_eff", "SZA", "reference days"). Explain a technical term the first time in a few words or with an analogy ("like a blanket"). Keep the curator findings (instrument and handling issues, flag recommendations) out of the note unless the artifact itself is the story.

## Structure (four parts, in this order)
1. **Heading** (accordion title, `###`): `<Phenomenon> at BSRN station <Station name> (<CODE>)` plus the date, e.g. "Solar eclipse on 12 August 2026 at BSRN station Izaña (IZA)". Sentence case, no colon-subtitle.
2. **Paragraph**, one block of prose, 90 to 160 words:
   - where the station is (place, country, altitude only if it matters) and what happened, with one sentence of physical or regional context when it helps the reader;
   - what the station's 1-minute data show: two to four numbers with units, times in local time (add UTC only for exact instants), comparisons to a clear day or a normal night ("29 % of a clear reference day", "about 45 W/m² more than on clear nights");
   - optionally one concrete impact or record from a cited source (gusts, rainfall) and, if the station kept or lost measurements, say so.
   Parameter abbreviations in parentheses after the plain name the first time: "direct sunlight (DIR)". Units as W/m², hPa, °C, %. Dates as "12 August 2026". No em dashes, no hype, no closing sentence that sums up.
3. **Download line**, last sentence of the paragraph, verbatim pattern:
   `Download the data here: [https://doi.org/10.1594/PANGAEA.xxxxxx](https://doi.org/10.1594/PANGAEA.xxxxxx)` (SYNOP or radiation DOI, whichever the figure uses; both separated by " and " if the figure uses both).
4. **Image alt text** (one sentence, 35 to 60 words): "<N>-panel chart of <variables> at BSRN station <Name>, <dates>: <the key change with its number>." Describe what a blind reader needs to understand the finding, not the styling.
   **Image title** (tooltip, under 8 words): e.g. "Solar eclipse on 2026-08-12".

## Published examples (style reference, keep in sync with the site)
- IZA eclipse: "On 12 August 2026 at Izaña (Tenerife, 2,373 m a.s.l.), the partial eclipse cut the direct (DIR) sunlight to 29 % of a clear reference day, shortly before sunset. In the station's 1-minute data, direct irradiance fell to 207 W m⁻² at 18:54 UTC, recovered briefly as the Moon moved off, then dropped to zero with the setting Sun."
- ISH typhoon: pressure 1004 -> 959 hPa, wind turning NE -> N -> W -> SW explained as "the station lay on the western side of the storm rather than in its eye", visibility ~1 km, radiation lost 9 to 13 July.
- GOB fog: context sentence on Benguela upwelling, temperature 25 -> 12 °C and humidity 30 -> 84 % within two hours, cloud "like a blanket" raising LWD by about 45 W/m², DIR blocked until about 10:15 local time, seven fog mornings in the month.

## Section heading on the page
The accordion group is titled "What do natural events look like in BSRN data?" (or the curator's current title; check the page). The note itself does not repeat it.
