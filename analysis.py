"""Shared analysis: classes/roles, aura intervals, melee targets, rough threat."""
import re
from collections import defaultdict, Counter
from wowlog import (damage, miss, heal, adv, fl, num, is_grp, is_grp_player, is_foe, short)

CLASS_SIGS = {
    "Warrior": ["Heroic Strike", "Sunder Armor", "Battle Shout", "Bloodthirst", "Mortal Strike",
                "Shield Slam", "Revenge", "Whirlwind", "Execute", "Cleave", "Thunder Clap",
                "Bloodrage", "Shield Block", "Overpower", "Slam", "Demoralizing Shout"],
    "Rogue": ["Sinister Strike", "Eviscerate", "Slice and Dice", "Backstab", "Kick", "Expose Armor",
              "Rupture", "Hemorrhage", "Mutilate", "Saber Slash"],
    "Mage": ["Fireball", "Arcane Missiles", "Arcane Intellect", "Blizzard", "Frost Nova",
             "Arcane Explosion", "Scorch", "Fire Blast", "Ice Barrier", "Living Bomb"],
    "Priest": ["Power Word: Shield", "Flash Heal", "Greater Heal", "Renew", "Mind Blast",
               "Prayer of Healing", "Power Word: Fortitude", "Shadow Word: Pain", "Mind Flay",
               "Penance"],
    "Warlock": ["Shadow Bolt", "Corruption", "Curse of Agony", "Bane of Agony", "Life Tap",
                "Immolate", "Searing Pain", "Drain Life", "Curse of the Elements",
                "Curse of Recklessness", "Hellfire", "Incinerate"],
    "Hunter": ["Auto Shot", "Aimed Shot", "Multi-Shot", "Arcane Shot", "Serpent Sting",
               "Steady Shot", "Hunter's Mark", "Raptor Strike", "Mongoose Bite"],
    "Druid": ["Moonfire", "Rejuvenation", "Regrowth", "Healing Touch", "Maul", "Swipe",
              "Bear Form", "Dire Bear Form", "Cat Form", "Shred", "Wrath", "Starfire",
              "Mark of the Wild", "Faerie Fire", "Faerie Fire (Feral)", "Ferocious Bite", "Claw"],
    "Paladin": ["Seal of Command", "Seal of Righteousness", "Holy Light", "Flash of Light",
                "Judgement", "Righteous Fury", "Holy Shield", "Crusader Strike", "Seal of Light",
                "Seal of Wisdom", "Blessing of Might", "Blessing of Kings", "Blessing of Wisdom",
                "Consecration", "Holy Shock", "Seal of the Crusader", "Divine Storm"],
    "Shaman": ["Lightning Bolt", "Chain Lightning", "Healing Wave", "Lesser Healing Wave",
               "Chain Heal", "Earth Shock", "Frost Shock", "Flame Shock", "Stormstrike",
               "Windfury Totem", "Strength of Earth Totem", "Lightning Shield", "Lava Lash",
               "Water Shield"],
}
_SIG = {sp: c for c, sps in CLASS_SIGS.items() for sp in sps}

TAUNTS = {"Taunt", "Growl", "Mocking Blow", "Challenging Shout", "Challenging Roar",
          "Hand of Reckoning", "Righteous Defense", "Distracting Shot"}
TANK_AURAS = {"Defensive Stance", "Bear Form", "Dire Bear Form", "Righteous Fury"}
TANK_SPELLS = {"Shield Slam", "Revenge", "Maul", "Swipe", "Holy Shield", "Taunt", "Growl",
               "Hand of Reckoning", "Sunder Armor"}
DEFENSIVES = re.compile(r"Shield Wall|Last Stand|Shield Block|Barkskin|Frenzied Regeneration|"
                        r"Divine Protection|Divine Shield|Lay on Hands|Blessing of Protection|"
                        r"Ice Block|Evasion|Cloak of Shadows|Vanish|Feign Death|Potion|"
                        r"Healthstone|Lifegiving|Gift of Life|Berserker Rage|Survival Instincts|"
                        r"Nature's Swiftness|Power Word: Shield|Fade|Soulstone|Ardent Defender|"
                        r"Enraged Regeneration|Bandage|Rage Potion|Free Action|Stoneform|"
                        r"Will of the Forsaken|Escape Artist|War Stomp|Perception")
CONSUMABLE = re.compile(r"Elixir|Flask|Potion|Juju|Mojo|Scroll|Well Fed|Food|Drink|"
                        r"Rumsey|Dragonbreath|Firewater|Gift of Arthas|Spirit of Zanza|"
                        r"Swiftness of Zanza|Greater Arcane|Greater Agility|Mongoose|Giants|"
                        r"Fortitude|Sharpening|Weightstone|Wizard Oil|Mana Oil|Blasted Lands|"
                        r"Infallible Mind|Rallying Cry|Songflower|Warchief|Fengus|Mol'dar|"
                        r"Slip'kik|Dire Maul|Sayge|Darkmoon|Spiritual Domination|Sheen|"
                        r"Power Infusion|Danonzo|Medivh|Arcane Elixir")


class Roster:
    """Group players with class and role guesses for one pull."""

    def __init__(self, P):
        self.P = P
        sig = defaultdict(Counter)
        tank_hint = Counter()
        dmg_done, heal_done = Counter(), Counter()
        npc_swings = Counter()            # group player -> NPC melee attempts received
        total_npc_swings = 0
        for ts, f in P.ev:
            ev = f[0]
            if len(f) < 9:
                continue
            src, dst = f[1], f[5]
            if ev in ("SPELL_CAST_SUCCESS", "SPELL_AURA_APPLIED") and src in P.players:
                sp = f[10]
                if sp in _SIG:
                    sig[src][_SIG[sp]] += 1
                if (ev == "SPELL_AURA_APPLIED" and sp in TANK_AURAS and dst == src) or \
                        (ev == "SPELL_CAST_SUCCESS" and sp in TANK_SPELLS):
                    tank_hint[src] += 1
            if ev in ("SWING_DAMAGE", "SWING_MISSED") and is_foe(fl(f[3])) and dst in P.players:
                npc_swings[dst] += 1
                total_npc_swings += 1
            d = damage(ts, f)
            if d and is_foe(d.df):
                c = P.credit(d.src)
                if c in P.players:
                    dmg_done[c] += d.amt
            h = heal(f)
            if h and src in P.players and dst in P.players:
                heal_done[src] += h[2] - h[3]
        self.cls = {g: (sig[g].most_common(1)[0][0] if sig[g] else "?") for g in P.players}
        self.dmg, self.heal, self.swings = dmg_done, heal_done, npc_swings
        self.role = {}
        for g in P.players:
            share = npc_swings[g] / total_npc_swings if total_npc_swings else 0
            if tank_hint[g] >= 2 or share >= 0.30:
                self.role[g] = "tank"
            elif heal_done[g] > max(dmg_done[g], 1) and heal_done[g] > 1000:
                self.role[g] = "healer"
            else:
                self.role[g] = "dps"
        if not any(r == "tank" for r in self.role.values()) and npc_swings:
            self.role[npc_swings.most_common(1)[0][0]] = "tank"

    def of(self, role):
        return [g for g, r in self.role.items() if r == role]

    def label(self, g):
        return "%s (%s %s)" % (self.P.players.get(g, "?"), self.cls.get(g, "?"),
                               self.role.get(g, "?"))


def aura_intervals(P, dst=None, src_filter=None):
    """{(dst, spellname): [(start, end, maxstacks, srcguid)]} within the pull."""
    open_, out = {}, defaultdict(list)
    for ts, f in P.ev:
        ev = f[0]
        if not ev.startswith("SPELL_AURA") or len(f) < 12:
            continue
        if dst and f[5] != dst:
            continue
        if src_filter and not src_filter(f):
            continue
        k = (f[5], f[10])
        if ev == "SPELL_AURA_APPLIED":
            if k not in open_:
                open_[k] = [ts, 1, f[1]]
        elif ev == "SPELL_AURA_APPLIED_DOSE":
            o = open_.setdefault(k, [ts, 1, f[1]])
            o[1] = max(o[1], num(f[13]) if len(f) > 13 else o[1] + 1)
        elif ev == "SPELL_AURA_REFRESH":
            open_.setdefault(k, [ts, 1, f[1]])
        elif ev in ("SPELL_AURA_REMOVED",):
            o = open_.pop(k, None)
            if o:
                out[k].append((o[0], ts, o[1], o[2]))
            else:
                out[k].append((P.t0, ts, 1, f[1]))   # was up before the pull started
    for k, o in open_.items():
        out[k].append((o[0], P.t1, o[1], o[2]))
    return out


def uptime(intervals, t0, t1):
    tot = 0.0
    for a, b, *_ in intervals:
        a, b = max(a, t0), min(b, t1)
        if b > a:
            tot += b - a
    return tot / max(1e-9, t1 - t0)


def melee_targets(P):
    """{npc_guid: [(ts, target_guid, outcome)]} for NPC melee on group players."""
    out = defaultdict(list)
    for ts, f in P.ev:
        if f[0] == "SWING_DAMAGE" and is_foe(fl(f[3])) and f[5] in P.players:
            out[f[1]].append((ts, f[5], "hit"))
        elif f[0] == "SWING_MISSED" and is_foe(fl(f[3])) and f[5] in P.players:
            out[f[1]].append((ts, f[5], f[9].lower() if len(f) > 9 else "miss"))
    return out


def runs(seq):
    """Collapse [(ts, target, ...)] into [(start, end, target, count)]."""
    out = []
    for x in seq:
        ts, tg = x[0], x[1]
        if out and out[-1][2] == tg:
            out[-1][1] = ts
            out[-1][3] += 1
        else:
            out.append([ts, ts, tg, 1])
    return out


def npc_ids(g):
    """Creature-0-6808-429-155733-11444-000016337D -> ('11444', '337D')."""
    p = g.split("-")
    return (p[5], p[6][-4:]) if len(p) > 6 else (g, "")


def primary_npc(P, R=None):
    """Boss guid for boss pulls (name match), else most-damaged foe."""
    dmg = Counter()
    for ts, f in P.ev:
        d = damage(ts, f)
        if d and is_foe(d.df) and P.credit(d.src) in P.players:
            dmg[d.dst] += d.amt
    if P.seg["kind"] == "boss":
        for g in dmg:
            if P.name(g) == P.seg["name"]:
                return g
        if dmg:
            return max(dmg, key=lambda g: P.maxhp.get(g, 0))
    return dmg.most_common(1)[0][0] if dmg else None


# ---------------------------------------------------------------- rough threat
# Classic-era coefficients; WoW Forever may differ. Used to compare players, not as exact numbers.
FLAT = {"Sunder Armor": 261, "Revenge": 355, "Heroic Strike": 173, "Shield Slam": 254,
        "Shield Bash": 180, "Cleave": 100, "Maul": 0, "Hamstring": 145, "Mocking Blow": 290,
        "Faerie Fire (Feral)": 108, "Demoralizing Shout": 43, "Demoralizing Roar": 39}
MULT_SPELL = {"Thunder Clap": 1.75, "Maul": 1.75, "Swipe": 1.75, "Holy Shield": 1.2}
DROP = {"Feign Death", "Vanish", "Soulshatter"}


def threat_model(P, R):
    """Returns dict npc_guid -> {player_guid: est_threat}, and a timeline function snapshot(ts)."""
    mod = {}
    for g in P.players:
        c, r = R.cls.get(g), R.role.get(g)
        if c == "Warrior":
            mod[g] = 1.3 * 1.15 if r == "tank" else 0.8
        elif c == "Druid":
            mod[g] = 1.3 * 1.15 if r == "tank" else 0.71
        elif c == "Rogue":
            mod[g] = 0.71
        else:
            mod[g] = 1.0
    rf = {g for g in P.players if R.cls.get(g) == "Paladin" and R.role.get(g) == "tank"}
    threat = defaultdict(lambda: defaultdict(float))
    engaged = {}                       # npc -> last ts in combat with group
    snaps = []                         # (ts, npc, copy-on-demand) kept light: store per-event deltas
    log = []

    def add(npc, g, v, ts):
        threat[npc][g] += v
        log.append((ts, npc, g, v, None))

    for ts, f in P.ev:
        ev = f[0]
        if len(f) < 9:
            continue
        d = damage(ts, f)
        if d:
            if is_foe(d.df):
                engaged[d.dst] = ts
                c = P.credit(d.src)
                if c in P.players:
                    m = mod.get(c, 1.0)
                    if c in rf and d.school & 0x2:
                        m *= 1.9
                    sp = d.spell
                    v = d.amt * MULT_SPELL.get(sp, 1.0) * m
                    if sp in FLAT and not d.periodic:
                        v += FLAT[sp] * m
                    add(d.dst, c, v, ts)
            elif is_foe(d.sf):
                engaged[d.src] = ts
            continue
        if ev == "SPELL_CAST_SUCCESS" and f[1] in P.players:
            sp = f[10]
            if sp == "Sunder Armor" and f[5]:
                add(f[5], f[1], FLAT[sp] * mod.get(f[1], 1), ts)
            elif sp in TAUNTS and f[5] in threat:
                top = max(threat[f[5]].values() or [0])
                cur = threat[f[5]][f[1]]
                if top > cur:
                    add(f[5], f[1], top - cur, ts)
            elif sp in DROP:
                for npc in list(threat):
                    v = threat[npc].get(f[1], 0)
                    if v:
                        add(npc, f[1], -v, ts)
            continue
        h = heal(f)
        if h and f[1] in P.players:
            eff = h[2] - h[3]
            if eff > 0:
                act = [n for n, t in engaged.items() if ts - t < 6]
                for n in act:
                    add(n, f[1], 0.5 * eff / len(act), ts)
            continue
        if ev == "UNIT_DIED":
            threat.pop(f[5], None)

    def snapshot(npc, ts):
        s = defaultdict(float)
        for t, n, g, v, _ in log:
            if t > ts:
                break
            if n == npc:
                s[g] += v
        return s

    return threat, snapshot
