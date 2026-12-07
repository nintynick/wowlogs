# wowlogs

Quick combat-log reports for **WoW Forever** raids, built for reading between pulls:
what killed people, what the boss is doing, who pulled threat, and how tanks, healers and
DPS can improve. Everything runs locally on your own combat log. The only network request
is a Wowhead lookup of item IDs for `wow gear`.

## Setup

1. Install **Python 3.8+** (macOS already has it; on Windows get it from python.org and tick
   "Add Python to PATH").
2. Download this repo (green **Code** button → *Download ZIP*, or `git clone`).
3. In game: **Options → Network → Advanced Combat Logging** ✔, then type `/combatlog`
   every session (it switches off when you log out).
4. Tell it who you are:
   ```
   ./wow setme YourCharacter        # macOS / Linux
   wow setme YourCharacter          # Windows (run inside the folder)
   ```
   If your game isn't in a standard place:
   `wow setdir "D:\Games\World of Warcraft\_forever_\Logs"`.

## Commands

| Command | What you get |
|---|---|
| `wow pulls` | Every pull in the current log (bosses + trash), with duration, kill/wipe and deaths |
| `wow death [name]` | The last 10 seconds before each death: every hit, heal and debuff with HP after it. Then the killing blow, defensives used, last heal, and damage taken by the group this pull |
| `wow boss` | Every boss/add ability: first use, interval, cast time, damage, players hit per cast (single, cleave, raid-wide), debuffs and stacks, boss HP at first use, inactive gaps (phases), adds |
| `wow boss --compare` | The same boss across your recent attempts: fixed timers vs random |
| `wow tanks` | Who each enemy was meleeing, every swap with the likely reason (taunt, tank died, debuff on tank, knockback, PULLED THREAT), estimated threat, tank stats |
| `wow me [name]` | Ability breakdown, failed casts, rage/energy use, buff uptimes, mitigation, threat lead, gear and missing enchants |
| `wow heal [name]` | Effective healing and overheal by spell and target, wasted heals, mana, dispels, reaction to big hits, heals on players who died |
| `wow dps [name]` | Damage, activity %, boss vs adds, deaths, aggro pulls, consumables. With a name: full breakdown |
| `wow gear [name]` | Gear, item stats, unenchanted slots |
| `wow clean [days]` | Saves each boss pull as a small `.gz` file in `archive/`, then deletes logs older than N days (default 3). Never touches the log being written. `--dry` to preview |

Choosing a pull: `-p 12` (number from `wow pulls`), `-p -2` (second to last), `-p boss`
(last boss), `-p Onyxia` (last pull with that name), or `--all` for the whole log.
Archived pulls: `wow boss --log archive/<file>.txt.gz`.

## Notes and limits

- **Threat** isn't in the combat log. `wow tanks` shows the enemy's *actual* melee target
  (exact) and a *rough* threat estimate using classic coefficients (no talents or gear).
  Trust the swaps more than the threat numbers.
- **The game writes the log in batches**, so the last few seconds of a pull in progress may be
  missing. Run the command again after a moment.
- **Range:** you only log what happens near you. On big fields, deaths across the room may
  have gaps.
- **Gear** is only written to the log when a boss pull starts.
- **Boss yells and emotes** aren't in the combat log. The Transcriptor addon records them if
  you need them.

## Using it with Claude Code (optional)

Copy `claude-skill/wow` to `~/.claude/skills/wow` and put this repo at `~/wowlogs`. Then
type `/wow death`, `/wow boss` and so on in Claude Code to get the report plus a plain-language
read of what to change next pull.
