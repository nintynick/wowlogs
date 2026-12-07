---
name: wow
description: Analyze the user's WoW Forever combat log (deaths, boss abilities, tanks/threat, personal, healers, DPS, gear, cleanup). Use when the user types /wow or asks about their WoW pulls, deaths, boss mechanics, threat, healing or damage.
argument-hint: "pulls | death [name] | boss [--compare] | tanks | me | heal [name] | dps [name] | gear [name] | clean [days]  (add -p N / -p boss / -p Onyxia / --all)"
---

Run the user's combat-log tool and interpret the result:

```
~/wowlogs/wow $ARGUMENTS
```

If no arguments were given, run `~/wowlogs/wow pulls` and then `~/wowlogs/wow death` if the latest pull had deaths, otherwise `~/wowlogs/wow boss`.

How to answer:
- Lead with the 1–3 things that matter most for the next pull (what killed people, the mechanic to handle, the threat problem, the fix). Keep it short; the user is reading between pulls.
- The user's character is set in ~/wowlogs/config.json (`wow setme Name`); check it to know their class and role.
- `boss` output: explain unknown abilities from the evidence (timing/interval, cast time, who it targets — tank vs random vs raid-wide, debuffs and stacks, adds). Say how confident you are. Suggest a counter (spread, stack, interrupt, dispel, tank swap at N stacks, move out, resist gear, fear ward…).
- `tanks` output: threat estimates are rough (classic coefficients); trust the melee-target swaps more than the numbers.
- `-p` selects a pull: number, negative from end, `boss`, or a name substring. `--all` = whole log.
- The game writes the log in batches, so the last few seconds of a live pull may be missing; rerun if a pull looks cut off.
- Never delete logs unless the user ran `clean` (that command archives boss pulls before deleting).
- Code: ~/wowlogs (wowlog.py parser, analysis.py, wow.py reports).
