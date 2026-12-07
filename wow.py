#!/usr/bin/env python3
"""wow — WoW Forever combat-log reports.

  wow pulls                     list pulls in the current log
  wow death [NAME] [-p PULL]    what killed people (+ damage taken that pull)
  wow boss  [-p PULL] [--compare]   what the boss/adds did, timings, targets
  wow tanks [-p PULL]           who tanked what, threat swaps and why, tank stats
  wow me    [NAME] [-p PULL|--all]  personal: damage, rage, threat, mitigation, gear
  wow heal  [NAME] [-p PULL|--all]  healer report
  wow dps   [NAME] [-p PULL|--all]  damage report
  wow gear  [NAME]              gear and enchants from the latest boss pull
  wow clean [DAYS] [--dry]      archive boss pulls, delete logs older than DAYS (default 3)
  wow setme NAME                set your character name (used by `me` and `gear`)
  wow setdir PATH               set your _forever_/Logs folder if it isn't found automatically

PULL: number from `wow pulls`, negative = from the end (-1 last), 'boss', or a name like 'Onyxia'.
--log FILE to read another log (also archived .gz pulls).
"""
import html, json, os, re, statistics, sys, time, glob, gzip, urllib.request
from collections import defaultdict, Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wowlog as W
import analysis as A
from wowlog import damage, miss, heal, adv, fl, num, short, mmss, clock

OUT = []


def out(s=""):
    print(s)


def k(n):
    n = float(n)
    if abs(n) >= 1e6:
        return "%.2fM" % (n / 1e6)
    if abs(n) >= 1e4:
        return "%.0fk" % (n / 1e3)
    if abs(n) >= 1e3:
        return "%.1fk" % (n / 1e3)
    return "%d" % n


def pct(a, b):
    return 100.0 * a / b if b else 0.0


# ---------------------------------------------------------------- args
def parse_args(argv):
    o = {"cmd": argv[0] if argv else "help", "name": None, "pull": None, "all": False,
         "compare": False, "dry": False, "log": None, "rest": []}
    i = 1
    while i < len(argv):
        a = argv[i]
        if a in ("-p", "--pull"):
            o["pull"] = argv[i + 1]; i += 2; continue
        if a == "--all":
            o["all"] = True
        elif a == "--compare":
            o["compare"] = True
        elif a == "--dry":
            o["dry"] = True
        elif a == "--log":
            o["log"] = argv[i + 1]; i += 1
        else:
            o["rest"].append(a)
        i += 1
    if o["rest"]:
        o["name"] = o["rest"][0]
    return o


def get_pull(o, prefer=None):
    path = W.resolve_log(o["log"])
    segs = W.index(path)
    if o["all"]:
        if not segs:
            raise SystemExit("No pulls in log.")
        seg = {"kind": "all", "name": "whole log", "start": segs[0]["start"],
               "end": segs[-1]["end"], "so": 0, "eo": os.path.getsize(path), "result": "",
               "deaths": sum(s["deaths"] for s in segs), "n": 0}
        P = W.Pull(path, seg)
        P.active_segs = segs
    else:
        seg = W.pick(segs, o["pull"], prefer)
        P = W.Pull(path, seg)
    return P


def header(P, title):
    s = P.seg
    if s["kind"] == "all":
        out("== %s — whole log (%s → %s)" % (title, clock(s["start"]), clock(s["end"])))
    else:
        out("== %s — %s" % (title, W.pull_label(s)))


def active_time(P, g):
    """Seconds the group was in combat (for --all), else pull duration."""
    if P.seg["kind"] != "all":
        return P.dur
    return sum(max(1, s["end"] - s["start"]) for s in P.active_segs)


# ---------------------------------------------------------------- pulls
def cmd_pulls(o):
    path = W.resolve_log(o["log"])
    segs = W.index(path)
    out("Log: %s  (%.1f MB)" % (os.path.basename(path), os.path.getsize(path) / 1e6))
    for s in segs[-40:]:
        out(W.pull_label(s))
    if len(segs) > 40:
        out("(%d earlier pulls not shown)" % (len(segs) - 40))


# ---------------------------------------------------------------- death
def cmd_death(o):
    P = get_pull(o, prefer="death")
    R = A.Roster(P)
    header(P, "Deaths")
    who = P.find_player(o["name"]) if o["name"] else None
    deaths = [(ts, f[5]) for ts, f in P.ev if f[0] == "UNIT_DIED" and f[5] in P.players
              and (who is None or f[5] == who)]
    if not deaths:
        out("No %sdeaths in this pull." % ((P.players.get(who, o["name"]) + " ") if o["name"] else ""))
    evs = P.ev
    for dts, victim in deaths[:8]:
        vn = P.players[victim]
        out("")
        out("☠ %s (%s) died at %s (%s into pull)" % (vn, R.label(victim).split("(")[1][:-1],
                                                    clock(dts), mmss(P.rel(dts))))
        window = [(ts, f) for ts, f in evs if dts - 10 <= ts <= dts + 0.01]
        lines, taken, healed, kb, casts, deb = [], Counter(), Counter(), None, [], []
        last_heal = None
        first_hp = None
        for i, (ts, f) in enumerate(window):
            ev = f[0]
            if len(f) < 9:
                continue
            if f[5] == victim:
                d = damage(ts, f)
                if d:
                    hp, mh = (d.hp, d.maxhp) if d.hpg == victim else (None, None)
                    if hp is None and ev == "SWING_DAMAGE":
                        for ts2, f2 in window[i + 1:i + 12]:
                            if f2[0] == "SWING_DAMAGE_LANDED" and f2[1] == f[1] and f2[5] == victim:
                                hp, mh = num(f2[11]), num(f2[12])
                                break
                    if hp is not None and first_hp is None:
                        first_hp = (hp + d.amt, mh)
                    src = P.name(d.src) if d.src != "0000000000000000" else "Environment"
                    flags = []
                    if d.crit: flags.append("crit")
                    if d.crush: flags.append("CRUSH")
                    if d.block: flags.append("blocked %d" % d.block)
                    if d.absorb: flags.append("absorbed %d" % d.absorb)
                    if d.resist: flags.append("resisted %d" % d.resist)
                    if d.over > 0: flags.append("overkill %d" % d.over)
                    lines.append((ts, "-%-6s %-28s %s" % (k(d.amt), (d.spell + " (" + src + ")")[:40],
                                                          " ".join(flags)), hp, mh))
                    taken[(d.spell, src)] += d.amt
                    kb = (d.spell, src, d.amt, d.over)
                    continue
                m = miss(f)
                if m and is_foe_src(f):
                    lines.append((ts, " %-6s %-28s" % (m[2].lower(), m[1] + " (" + P.name(f[1]) + ")"), None, None))
                    continue
                h = heal(f)
                if h:
                    eff = h[2] - h[3]
                    a = adv(f)
                    hp, mh = (a[1], a[2]) if a and a[0] == victim else (None, None)
                    lines.append((ts, "+%-6s %-28s %s" % (k(eff), (h[1] + " (" + P.name(f[1]) + ")")[:40],
                                                          ("overheal %d" % h[3]) if h[3] else ""), hp, mh))
                    healed[P.name(f[1])] += eff
                    last_heal = ts
                    continue
                if ev == "SPELL_AURA_APPLIED" and len(f) > 12 and f[12] == "DEBUFF":
                    lines.append((ts, " debuff %-28s" % (f[10] + " (" + P.name(f[1]) + ")"), None, None))
                    deb.append(f[10])
                    continue
                if ev == "SPELL_AURA_REMOVED" and len(f) > 12 and f[12] == "BUFF" and A.DEFENSIVES.search(f[10]):
                    lines.append((ts, " faded  %s" % f[10], None, None))
            if f[1] == victim and ev == "SPELL_CAST_SUCCESS":
                lines.append((ts, " CAST   %s" % f[10], None, None))
                casts.append(f[10])
        for ts, txt, hp, mh in lines[-32:]:
            hps = ("  HP %s/%s (%d%%)" % (k(hp), k(mh), pct(hp, mh))) if hp is not None and mh else ""
            out("  %6.1fs %s%s" % (ts - dts, txt, hps))
        tot = sum(taken.values())
        out("  ── Summary")
        if kb:
            out("  Killing blow: %s from %s, %s damage%s" % (kb[0], kb[1], k(kb[2]),
                                                            (" (%s overkill)" % k(kb[3])) if kb[3] > 0 else ""))
        if first_hp and first_hp[1]:
            out("  Took %s in the last 10s (%.0f%% of max HP); healed %s." %
                (k(tot), pct(tot, first_hp[1]), k(sum(healed.values()))))
        top = ", ".join("%s (%s) %s" % (sp, src, k(v)) for (sp, src), v in taken.most_common(4))
        out("  Damage by source: " + top)
        if healed:
            out("  Heals received: " + ", ".join("%s %s" % (n, k(v)) for n, v in healed.most_common()))
        out("  Last heal landed: %s" % (("%.1fs before death" % (dts - last_heal)) if last_heal else "none in last 10s"))
        defs = [c for c in casts if A.DEFENSIVES.search(c)]
        out("  Defensives used in last 10s: %s" % (", ".join(defs) if defs else "none"))
        # what were the healers doing
        busy = Counter()
        for ts, f in window:
            if ts >= dts - 3 and f[0].endswith("_HEAL") and f[1] in P.players and f[5] != victim:
                busy[P.name(f[1])] += 1
        if busy:
            out("  Healers in last 3s were healing others: " + ", ".join("%s ×%d" % x for x in busy.most_common(4)))
    if len(deaths) > 8:
        out("\n(+%d more deaths; filter with a name)" % (len(deaths) - 8))
    report_taken(P, R)


def is_foe_src(f):
    return W.is_foe(fl(f[3]))


def report_taken(P, R):
    out("")
    out("── Damage taken this pull (group)")
    per, by_ab, ab_players, ab_hits = Counter(), defaultdict(Counter), defaultdict(set), Counter()
    biggest = {}
    for ts, f in P.ev:
        d = damage(ts, f)
        if not d or d.dst not in P.players or W.is_grp(d.sf):
            continue
        src = P.name(d.src) if d.src != "0000000000000000" else "Env"
        key = "%s (%s)" % (d.spell, src)
        per[d.dst] += d.amt
        by_ab[d.dst][key] += d.amt
        ab_players[key].add(d.dst)
        ab_hits[key] += d.amt
        if d.amt > biggest.get(d.dst, (0,))[0]:
            biggest[d.dst] = (d.amt, key, ts)
    for g, v in per.most_common():
        top = ", ".join("%s %s" % (a, k(x)) for a, x in by_ab[g].most_common(3))
        b = biggest[g]
        out("  %-12s %-7s %-9s biggest %s (%s @%s) | %s" % (P.players[g], k(v), R.role.get(g, ""),
                                                          k(b[0]), b[1][:30], mmss(P.rel(b[2])), top))
    n = max(1, len(P.players))
    out("  By ability (players hit):")
    for a, v in ab_hits.most_common(10):
        hit = len(ab_players[a])
        tag = "everyone" if hit >= max(2, 0.8 * n) else "%d/%d" % (hit, n)
        out("    %-40s %-7s %s" % (a[:40], k(v), tag))


# ---------------------------------------------------------------- boss
def cmd_boss(o):
    if o["compare"]:
        return boss_compare(o)
    P = get_pull(o, prefer="boss")
    R = A.Roster(P)
    header(P, "Boss/enemy abilities")
    boss = A.primary_npc(P, R)
    n_grp = max(1, len(P.players))
    melee_tg = A.melee_targets(P)
    tank_now = {}     # npc guid -> current melee target (for "on tank?" checks)
    for npc, seq in melee_tg.items():
        tank_now[npc] = seq
    # collect per (npc name, spell)
    S = defaultdict(lambda: {"casts": [], "starts": [], "dmg": [], "miss": Counter(), "auras": [],
                             "targets": Counter(), "on_tank": 0, "int": 0, "summons": Counter(),
                             "hp": None, "self": 0, "heals": 0})
    hp_track = {}   # npc guid -> (ts, hp%)
    boss_hp = []
    first_seen, last_seen, died = {}, {}, {}
    starts = {}
    for ts, f in P.ev:
        ev = f[0]
        if len(f) < 9:
            continue
        a = adv(f)
        if a and a[0] and W.is_foe(fl(f[3]) if a[0] == f[1] else fl(f[7])) and a[2]:
            hp_track[a[0]] = (ts, pct(a[1], a[2]))
            if a[0] == boss:
                boss_hp.append((ts, pct(a[1], a[2])))
        for g, x in ((f[1], f[3]), (f[5], f[7])):
            if g.startswith("Creature") or g.startswith("Vehicle"):
                if W.is_foe(fl(x)):
                    first_seen.setdefault(g, ts)
                    last_seen[g] = ts
        if ev == "UNIT_DIED" and f[5] in first_seen:
            died[f[5]] = ts
        src_foe = W.is_foe(fl(f[3])) and not f[1].startswith("Player")
        if ev == "ENVIRONMENTAL_DAMAGE" and f[5] in P.players:
            d = damage(ts, f)
            s = S[("Environment", d.spell)]
            s["dmg"].append((ts, d.dst, d.amt, d.crit))
            continue
        if not src_foe:
            if ev == "SPELL_INTERRUPT" and len(f) > 13:
                S[(P.name(f[5]), f[13])]["int"] += 1
            continue
        nm = P.name(f[1])
        if ev == "SPELL_CAST_START":
            S[(nm, f[10])]["starts"].append((ts, f[1]))
            starts[(f[1], f[10])] = ts
        elif ev == "SPELL_CAST_SUCCESS":
            s = S[(nm, f[10])]
            st = starts.pop((f[1], f[10]), None)
            s["casts"].append((ts, f[5], (ts - st) if st else 0, f[1]))
            if f[5] in P.players:
                s["targets"][f[5]] += 1
                seq = melee_tg.get(f[1], [])
                cur = [x for x in seq if x[0] <= ts]
                if cur and cur[-1][1] == f[5]:
                    s["on_tank"] += 1
            if s["hp"] is None and f[1] in hp_track:
                s["hp"] = hp_track[f[1]][1]
        elif ev.endswith("_DAMAGE") or ev == "DAMAGE_SHIELD":
            d = damage(ts, f)
            if d and d.dst in P.players and d.sid != "melee":
                S[(nm, d.spell)]["dmg"].append((ts, d.dst, d.amt, d.crit))
        elif ev.endswith("_MISSED") and f[5] in P.players and not ev.startswith("SWING"):
            m = miss(f)
            S[(nm, m[1])]["miss"][m[2]] += 1
        elif ev in ("SPELL_AURA_APPLIED", "SPELL_AURA_APPLIED_DOSE") and len(f) > 12:
            if f[5] in P.players:
                S[(nm, f[10])]["auras"].append((ts, f[5], f[12], num(f[13]) if len(f) > 13 else 1))
            elif f[5] == f[1] or W.is_foe(fl(f[7])):
                S[(nm, f[10])]["self"] += 1
        elif ev == "SPELL_SUMMON":
            S[(nm, f[10])]["summons"][P.name(f[5])] += 1
        elif ev.endswith("_HEAL"):
            S[(nm, f[10])]["heals"] += 1

    bn = P.name(boss) if boss else "?"
    out("Main target: %s%s" % (bn, ("  (died %s)" % mmss(P.rel(died[boss]))) if boss in died else ""))
    if boss_hp:
        marks = []
        step = 10 if P.dur < 150 else 30
        for t in list(range(0, int(P.dur) + 1, step)) + [int(P.dur)]:
            v = [h for ts, h in boss_hp if P.rel(ts) <= t]
            if v:
                marks.append("%s %d%%" % (mmss(t), v[-1]))
        out("Boss HP: " + " · ".join(marks))
        # inactivity gaps (air phase, untargetable, etc.)
        acts = sorted([ts for ts, f in P.ev if len(f) > 8 and (f[1] == boss or f[5] == boss)])
        gaps = [(a, b) for a, b in zip(acts, acts[1:]) if b - a > 8]
        for a, b in gaps:
            out("  ! %s not involved in any event %s–%s (%.0fs): phase change / untargetable / out of range?"
                % (bn, mmss(P.rel(a)), mmss(P.rel(b)), b - a))
    # adds overview
    names = Counter(P.name(g) for g in first_seen)
    adds = [(n, c) for n, c in names.items() if n != bn]
    if adds:
        out("Other enemies: " + ", ".join("%s ×%d" % (n, c) for n, c in sorted(adds, key=lambda x: -x[1])[:10]))
        for n, c in sorted(adds, key=lambda x: -x[1])[:6]:
            gs = [g for g in first_seen if P.name(g) == n]
            fs = min(first_seen[g] for g in gs)
            lives = [died[g] - first_seen[g] for g in gs if g in died]
            out("  %-26s first %s, %d/%d died%s" % (n[:26], mmss(P.rel(fs)), len(lives), len(gs),
                                                    (", avg life %.0fs" % statistics.mean(lives)) if lives else ""))
    out("")
    out("Abilities (time from pull start; 'go' = one cast/pulse, hits grouped within 1s):")
    rows = []
    for (nm, sp), s in S.items():
        times = sorted(set([round(t, 1) for t, *_ in s["casts"]] or []))
        dts = sorted(t for t, *_ in s["dmg"])
        if not times:
            # derive "goes" from damage / aura clusters
            pts = sorted(dts + [t for t, *_ in s["auras"]])
            for t in pts:
                if not times or t - times[-1] > 1.0:
                    times.append(t)
        if not times and not s["starts"] and not s["summons"] and not s["self"]:
            continue
        first = min(times) if times else (s["starts"][0][0] if s["starts"] else P.t0)
        rows.append((first, nm, sp, s, times))
    rows.sort()
    for first, nm, sp, s, times in rows:
        line = "%s  %-22s %-24s" % (mmss(P.rel(first)), nm[:22], sp[:24])
        bits = []
        if len(times) > 1:
            iv = [b - a for a, b in zip(times, times[1:])]
            bits.append("×%d, every %.0fs (%.0f–%.0f)" % (len(times), statistics.median(iv), min(iv), max(iv)))
        else:
            bits.append("×%d" % max(1, len(times)))
        cts = [c for _, _, c, _ in s["casts"] if c]
        if cts:
            bits.append("cast %.1fs" % statistics.median(cts))
        if s["starts"] and len(s["starts"]) > len(s["casts"]) and not s["casts"]:
            bits.append("%d cast starts, 0 finished" % len(s["starts"]))
        if s["int"]:
            bits.append("INTERRUPTED %d" % s["int"])
        if s["dmg"]:
            amts = [a for _, _, a, _ in s["dmg"]]
            who = Counter(g for _, g, _, _ in s["dmg"])
            # hits per go
            goes, cur = [], None
            for t, g, a, c in sorted(s["dmg"]):
                if cur is None or t - cur[0] > 1.0:
                    cur = [t, set()]
                    goes.append(cur)
                cur[1].add(g)
            per_go = statistics.mean(len(x[1]) for x in goes)
            tag = ("RAID-WIDE" if per_go >= 0.7 * n_grp and n_grp > 2 else
                   "%.1f players/go" % per_go)
            bits.append("dmg %s total, avg %s, max %s, %s" % (k(sum(amts)), k(statistics.mean(amts)),
                                                            k(max(amts)), tag))
            if len(who) <= 3:
                bits.append("hit: " + ", ".join(P.players.get(g, "?") for g in who))
        if s["targets"]:
            tot = sum(s["targets"].values())
            bits.append("targets: on-tank %d/%d" % (s["on_tank"], tot) +
                        ("" if s["on_tank"] == tot else " (others: %s)" % ", ".join(
                            "%s" % P.players.get(g, "?") for g in s["targets"] if True)[:60]))
        if s["auras"]:
            who = Counter(g for _, g, _, _ in s["auras"])
            mx = max(st for *_, st in s["auras"])
            kind = s["auras"][0][2].lower()
            bits.append("%s on %d players%s" % (kind, len(who), (", stacks to %d" % mx) if mx > 1 else ""))
        if s["self"]:
            bits.append("self/ally buff ×%d" % s["self"])
        if s["summons"]:
            bits.append("summons " + ", ".join("%s ×%d" % x for x in s["summons"].items()))
        if s["miss"]:
            bits.append("avoided: " + ", ".join("%s %d" % x for x in s["miss"].items()))
        if s["heals"]:
            bits.append("heals ×%d" % s["heals"])
        if s["hp"] is not None and nm == bn:
            bits.append("first at %d%% boss HP" % s["hp"])
        out(line + " " + "; ".join(bits))
        if len(times) > 1:
            out("        at " + " ".join(mmss(P.rel(t)) for t in times[:14]) + (" …" if len(times) > 14 else ""))
    deaths = [(ts, f[5]) for ts, f in P.ev if f[0] == "UNIT_DIED" and f[5] in P.players]
    if deaths:
        out("")
        out("Player deaths: " + ", ".join("%s %s" % (P.players[g], mmss(P.rel(t))) for t, g in deaths)
            + "   → `wow death` for details")


def boss_compare(o):
    path = W.resolve_log(o["log"])
    segs = W.index(path)
    cur = W.pick(segs, o["pull"], prefer="boss")
    same = [s for s in segs if s["kind"] == cur["kind"] and s["name"] == cur["name"]][-6:]
    out("== Compare %d pulls of %s" % (len(same), cur["name"]))
    table = defaultdict(dict)
    for s in same:
        P = W.Pull(path, s)
        seen = defaultdict(list)
        for ts, f in P.ev:
            if f[0] in ("SPELL_CAST_SUCCESS", "SPELL_CAST_START") and len(f) > 10 and W.is_foe(fl(f[3])) \
                    and not f[1].startswith("Player"):
                key = (P.name(f[1]), f[10])
                if not seen[key] or ts - seen[key][-1] > 1.5:
                    seen[key].append(ts)
        for key, ts in seen.items():
            rel = [t - P.t0 for t in ts]
            iv = [b - a for a, b in zip(rel, rel[1:])]
            table[key][s["n"]] = "%s/%s×%d" % (mmss(rel[0]), ("%.0fs" % statistics.median(iv)) if iv else "-", len(rel))
    out("%-40s " % "Ability (first / interval × count)" + " ".join("#%-14d" % s["n"] for s in same))
    out("%-40s " % "" + " ".join("%-15s" % ("%s %s" % (s["result"] or "?", mmss(s["end"] - s["start"]))) for s in same))
    for key in sorted(table, key=lambda k_: min(v for v in table[k_].values())):
        out("%-40s " % ("%s: %s" % key)[:40] + " ".join("%-15s" % table[key].get(s["n"], "—") for s in same))


# ---------------------------------------------------------------- tanks
def cmd_tanks(o):
    P = get_pull(o)
    R = A.Roster(P)
    header(P, "Tanks & threat")
    tanks = R.of("tank")
    out("Tanks detected: " + (", ".join(R.label(g) for g in tanks) or "none"))
    mt = A.melee_targets(P)
    threat, snap = A.threat_model(P, R)
    boss = A.primary_npc(P, R)
    # taunts
    taunts = []
    taunt_res = Counter()
    for ts, f in P.ev:
        if len(f) > 10 and f[1] in P.players and f[10] in A.TAUNTS:
            if f[0] == "SPELL_CAST_SUCCESS":
                taunts.append((ts, f[1], f[5]))
            elif f[0] == "SPELL_MISSED":
                taunt_res[f[1]] += 1
    deaths = {f[5]: ts for ts, f in P.ev if f[0] == "UNIT_DIED"}
    out("")
    out("── Who each enemy was hitting (melee) and swaps")
    order = sorted(mt, key=lambda g: (g != boss, -len(mt[g])))
    shown = 0
    for npc in order:
        seq = mt[npc]
        rs = A.runs(seq)
        loose = [r for r in rs if R.role.get(r[2]) != "tank"]
        if npc != boss and not loose and shown >= 6:
            continue
        shown += 1
        nid = A.npc_ids(npc)[1]
        holder = Counter()
        for r in rs:
            holder[r[2]] += r[3]
        main = holder.most_common(1)[0][0]
        out("%s [%s]: %d swings, %s had it %d%%%s" % (
            P.name(npc), nid, len(seq), P.players.get(main, "?"),
            pct(holder[main], len(seq)),
            ("; LOOSE on " + ", ".join("%s ×%d" % (P.players.get(g, "?"), c)
                                       for g, c in holder.items() if R.role.get(g) != "tank")) if loose else ""))
        if npc != boss and len(rs) > 8:
            rs_show = [r for r in rs if R.role.get(r[2]) != "tank"][:6]
        else:
            rs_show = rs[1:]
        for r in rs_show[:14]:
            i = rs.index(r)
            if i == 0:
                continue
            prev = rs[i - 1]
            t = r[0]
            new, old = r[2], prev[2]
            why = swap_reason(P, R, npc, t, old, new, taunts, deaths)
            top = snap(npc, t)
            est = ", ".join("%s %s" % (P.players.get(g, "?"), k(v)) for g, v in
                            sorted(top.items(), key=lambda x: -x[1])[:3])
            out("   %s  %s → %s  (%d swings)  %s   est. threat: %s" % (
                mmss(P.rel(t)), P.players.get(old, "?"), P.players.get(new, "?"), r[3], why, est))
    out("")
    out("── Tank stats")
    for g in tanks:
        tank_stats(P, R, g, boss, taunts, taunt_res)
    if boss and boss in threat:
        out("")
        out("── Estimated threat on %s (rough: classic coefficients, no talents/gear mods)" % P.name(boss))
        tt = threat[boss]
        top = max(tt.values() or [1])
        for g, v in sorted(tt.items(), key=lambda x: -x[1])[:8]:
            out("  %-12s %-7s %3.0f%%  %s" % (P.players.get(g, "?"), k(v), pct(v, top), R.role.get(g, "")))


def swap_reason(P, R, npc, t, old, new, taunts, deaths):
    for ts, g, tg in taunts:
        if g == new and (tg == npc or not tg or tg == "0000000000000000") and t - 5 <= ts <= t + 0.2:
            return "taunt by %s" % P.players.get(g)
    if old in deaths and t - 6 <= deaths[old] <= t + 0.5:
        return "%s died" % P.players.get(old)
    cc = []
    nspell = None
    for ts, f in P.ev:
        if ts < t - 4:
            continue
        if ts > t + 0.2:
            break
        if len(f) < 12:
            continue
        if f[0] == "SPELL_AURA_APPLIED" and f[5] == old and len(f) > 12 and f[12] == "DEBUFF" \
                and W.is_foe(fl(f[3])):
            cc.append(f[10])
        if f[1] == npc and f[0] in ("SPELL_CAST_SUCCESS", "SPELL_DAMAGE", "SPELL_MISSED") and f[5] == old:
            nspell = f[10]
    if cc:
        return "%s had debuff: %s" % (P.players.get(old), ", ".join(sorted(set(cc)))[:40])
    if nspell:
        return "right after %s on %s (knockback/threat drop?)" % (nspell, P.players.get(old))
    if R.role.get(new) != "tank":
        return "%s PULLED THREAT" % P.players.get(new)
    return "swap without taunt"


def tank_stats(P, R, g, boss, taunts, taunt_res):
    n = P.players[g]
    sw = Counter()
    taken, melee, spells, blocked, crush, crits = 0, 0, 0, 0, 0, 0
    series = []
    lowest = (101, 0)
    healed = 0
    for ts, f in P.ev:
        if len(f) < 9 or f[5] != g:
            continue
        d = damage(ts, f)
        if d and not W.is_grp(d.sf):
            taken += d.amt
            series.append((ts, d.amt))
            if d.sid == "melee":
                melee += d.amt
                sw["hit"] += 1
                crush += d.crush
                crits += d.crit
                if d.block:
                    sw["block"] += 1; blocked += d.block
            else:
                spells += d.amt
            continue
        if f[0] == "SWING_DAMAGE_LANDED":
            hp, mh = num(f[11]), num(f[12])
            if mh and f[9] == g and pct(hp, mh) < lowest[0]:
                lowest = (pct(hp, mh), ts)
        if f[0] == "SWING_MISSED" and W.is_foe(fl(f[3])):
            m = f[9] if len(f) > 9 else "MISS"
            sw[m.lower()] += 1
            if m == "BLOCK":
                blocked += num(f[11]) if len(f) > 11 else 0
        h = heal(f)
        if h:
            healed += h[2] - h[3]
    tot_sw = sum(sw.values())
    # spikes
    spike2 = spike5 = (0, 0)
    j = 0
    s2 = s5 = 0
    for i, (ts, a) in enumerate(series):
        win2 = sum(x for t, x in series[max(0, i - 40):i + 1] if ts - t <= 2)
        win5 = sum(x for t, x in series[max(0, i - 80):i + 1] if ts - t <= 5)
        if win2 > spike2[0]: spike2 = (win2, ts)
        if win5 > spike5[0]: spike5 = (win5, ts)
    mh = P.maxhp.get(g, 0)
    out("%s (%s): took %s (%s DTPS) — melee %s, spells %s; healed %s" % (
        n, R.cls.get(g), k(taken), k(taken / P.dur), k(melee), k(spells), k(healed)))
    if tot_sw:
        out("  Swings at you: %d — hit %.0f%%, crit %d, CRUSHING %d, dodge %.0f%%, parry %.0f%%, block %.0f%%, miss %.0f%%" % (
            tot_sw, pct(sw["hit"] - sw["block"], tot_sw), crits, crush, pct(sw["dodge"], tot_sw),
            pct(sw["parry"], tot_sw), pct(sw["block"], tot_sw), pct(sw["miss"], tot_sw)))
    out("  Biggest spikes: %s in 2s at %s%s; %s in 5s at %s" % (
        k(spike2[0]), mmss(P.rel(spike2[1])), (" (%.0f%% of max HP)" % pct(spike2[0], mh)) if mh else "",
        k(spike5[0]), mmss(P.rel(spike5[1]))))
    if lowest[0] <= 100:
        out("  Lowest HP: %.0f%% at %s" % (lowest[0], mmss(P.rel(lowest[1]))))
    cds = [(ts, f[10]) for ts, f in P.ev if f[0] == "SPELL_CAST_SUCCESS" and f[1] == g
           and A.DEFENSIVES.search(f[10])]
    if cds:
        c = Counter(sp for _, sp in cds)
        out("  Defensives: " + ", ".join("%s ×%d" % x for x in c.most_common()))
    else:
        out("  Defensives: none used")
    my_t = [x for x in taunts if x[1] == g]
    if my_t or taunt_res[g]:
        out("  Taunts: %d cast, %d resisted" % (len(my_t), taunt_res[g]))
    # debuffs from enemies on this tank
    au = A.aura_intervals(P, dst=g, src_filter=lambda f: W.is_foe(fl(f[3])) and len(f) > 12 and f[12] == "DEBUFF")
    if au:
        lst = sorted(au.items(), key=lambda kv: -sum(b - a for a, b, *_ in kv[1]))[:5]
        out("  Enemy debuffs on you: " + "; ".join("%s (up %.0f%%, max %d stacks)" % (
            key[1], 100 * A.uptime(v, P.t0, P.t1), max(x[2] for x in v)) for key, v in lst))
    if boss:
        au = A.aura_intervals(P, dst=boss)
        bits = []
        for nm in ("Sunder Armor", "Demoralizing Shout", "Demoralizing Roar", "Thunder Clap",
                   "Expose Armor", "Faerie Fire", "Curse of Recklessness"):
            v = au.get((boss, nm))
            if v:
                first5 = None
                bits.append("%s %.0f%%" % (nm, 100 * A.uptime(v, P.t0, P.t1)))
        if bits:
            out("  Debuff uptime on %s: %s" % (P.name(boss), ", ".join(bits)))
        sund = [ts for ts, f in P.ev if f[0] == "SPELL_AURA_APPLIED_DOSE" and f[5] == boss and
                len(f) > 13 and f[10] == "Sunder Armor" and num(f[13]) >= 5]
        if sund:
            out("  Sunder Armor reached 5 stacks at %s" % mmss(P.rel(sund[0])))


# ---------------------------------------------------------------- dps / me
def ability_table(P, g, limit=14):
    ab = defaultdict(lambda: {"dmg": 0, "hits": 0, "crit": 0, "miss": Counter(), "max": 0})
    total = 0
    for ts, f in P.ev:
        if len(f) < 9:
            continue
        d = damage(ts, f)
        if d and P.credit(d.src) == g and W.is_foe(d.df):
            name = d.spell + (" (pet)" if d.src != g else "")
            a = ab[name]
            a["dmg"] += d.amt; a["hits"] += 1; a["crit"] += d.crit
            a["max"] = max(a["max"], d.amt)
            total += d.amt
            continue
        m = miss(f)
        if m and P.credit(f[1]) == g and W.is_foe(fl(f[7])):
            ab[m[1] + (" (pet)" if f[1] != g else "")]["miss"][m[2].lower()] += 1
    out("  %-26s %8s %5s %6s %5s %7s  %s" % ("Ability", "Damage", "Share", "Hits", "Crit", "Avg", "Missed/avoided"))
    for name, a in sorted(ab.items(), key=lambda x: -x[1]["dmg"])[:limit]:
        if not a["hits"] and not a["miss"]:
            continue
        att = a["hits"] + sum(a["miss"].values())
        out("  %-26s %8s %4.0f%% %6d %4.0f%% %7s  %s" % (
            name[:26], k(a["dmg"]), pct(a["dmg"], total), a["hits"], pct(a["crit"], a["hits"]),
            k(a["dmg"] / a["hits"]) if a["hits"] else "-",
            ", ".join("%s %d" % x for x in a["miss"].most_common()) +
            ((" (%.0f%%)" % pct(sum(a["miss"].values()), att)) if a["miss"] else "")))
    return total, ab


ACT_EVENTS = {"SPELL_CAST_SUCCESS", "SPELL_CAST_START", "SWING_DAMAGE", "SWING_MISSED", "RANGE_DAMAGE",
              "RANGE_MISSED", "SPELL_DAMAGE", "SPELL_MISSED", "SPELL_HEAL"}
GRACE = 3.6   # a gap longer than this between actions counts as downtime (covers slow 2H swings)


def activity(P, g):
    """% of in-combat time (while alive) without an idle gap > GRACE seconds."""
    acts, death = [], None
    for ts, f in P.ev:
        if len(f) < 9:
            continue
        if f[1] == g and f[0] in ACT_EVENTS:
            acts.append(ts)
        elif f[0] == "UNIT_DIED" and f[5] == g and death is None:
            death = ts
    wins = ([(s["start"], s["end"]) for s in P.active_segs] if P.seg["kind"] == "all"
            else [(P.t0, P.t1)])
    span = idle = 0.0
    for a, b in wins:
        if death and a <= death <= b:
            b = death
        if b <= a:
            continue
        span += b - a
        pts = [a] + [t for t in acts if a <= t <= b] + [b]
        idle += sum(max(0.0, y - x - GRACE) for x, y in zip(pts, pts[1:]))
    return (100.0 * (1 - idle / span) if span else 0.0), death


def buffs_on(P, g):
    au = A.aura_intervals(P, dst=g)
    t1 = P.t1
    res = []
    for (dst, sp), v in au.items():
        res.append((sp, A.uptime(v, P.t0, t1)))
    return sorted(res, key=lambda x: -x[1])


def cmd_dps(o):
    P = get_pull(o)
    R = A.Roster(P)
    header(P, "Damage")
    dur = active_time(P, None)
    if o["name"]:
        g = P.find_player(o["name"])
        if not g:
            raise SystemExit("No player '%s' in this pull. Players: %s" % (o["name"], ", ".join(P.players.values())))
        return dps_detail(P, R, g, dur)
    boss = A.primary_npc(P, R) if P.seg["kind"] == "boss" else None
    dmg, on_boss = Counter(), Counter()
    for ts, f in P.ev:
        d = damage(ts, f)
        if d and W.is_foe(d.df):
            c = P.credit(d.src)
            if c in P.players:
                dmg[c] += d.amt
                if boss and d.dst == boss:
                    on_boss[c] += d.amt
    mt = A.melee_targets(P)
    aggro = Counter()
    for npc, seq in mt.items():
        for ts, tg, _ in seq:
            if R.role.get(tg) != "tank":
                aggro[tg] += 1
    tot = sum(dmg.values())
    out("Group: %s damage, %s DPS over %s%s" % (k(tot), k(tot / dur), mmss(dur),
                                               (" (%s on %s)" % (k(sum(on_boss.values())), P.name(boss))) if boss else ""))
    out("  %-12s %-16s %7s %6s %5s %6s %s" % ("Player", "Class/role", "Damage", "DPS", "Share", "Active", "Notes"))
    for g in sorted(P.players, key=lambda x: -dmg[x]):
        act, death = activity(P, g)
        if not dmg[g] and act < 1:
            continue
        notes = []
        if boss:
            notes.append("boss %.0f%%" % pct(on_boss[g], dmg[g]) if dmg[g] else "")
        if death:
            notes.append("died %s" % (clock(death) if P.seg["kind"] == "all" else mmss(P.rel(death))))
        if aggro[g]:
            notes.append("hit by enemy melee ×%d" % aggro[g])
        out("  %-12s %-16s %7s %6s %4.0f%% %5.0f%% %s" % (
            P.players[g], "%s %s" % (R.cls.get(g, "?"), R.role.get(g, "")), k(dmg[g]), k(dmg[g] / dur),
            pct(dmg[g], tot), act, "; ".join(x for x in notes if x)))
    out("")
    out("Active = % of fight time not spent idle (>3.6s with no cast/swing). Under ~90% for a DPS usually means downtime: moving, dead, OOM, late start.")
    cons = defaultdict(set)
    for ts, f in P.ev:
        if f[0] in ("SPELL_AURA_APPLIED", "SPELL_AURA_REFRESH", "SPELL_AURA_REMOVED") and len(f) > 10 \
                and f[5] in P.players and A.CONSUMABLE.search(f[10]):
            cons[f[5]].add(f[10])
    if cons:
        out("Consumables/world buffs seen:")
        for g in sorted(P.players, key=lambda x: -dmg[x]):
            out("  %-12s %s" % (P.players[g], ", ".join(sorted(cons[g])) or "—"))


def dps_detail(P, R, g, dur):
    out("%s — %s" % (P.players[g], R.label(g)))
    total, ab = ability_table(P, g)
    act, death = activity(P, g)
    out("Total %s, %s DPS over %s; active %.0f%%%s" % (k(total), k(total / dur), mmss(dur), act,
                                                       ("; died at %s" % mmss(P.rel(death))) if death else ""))
    casts, fails = Counter(), defaultdict(Counter)
    for ts, f in P.ev:
        if f[1] != g or len(f) < 11:
            continue
        if f[0] == "SPELL_CAST_SUCCESS":
            casts[f[10]] += 1
        elif f[0] == "SPELL_CAST_FAILED" and len(f) > 12:
            fails[f[12]][f[10]] += 1
    out("Casts: " + ", ".join("%s %d" % x for x in casts.most_common(18)))
    if fails:
        out("Failed casts:")
        for reason, c in sorted(fails.items(), key=lambda x: -sum(x[1].values()))[:6]:
            out("  %-28s %s" % (reason[:28], ", ".join("%s %d" % x for x in c.most_common(5))))
    resource_report(P, R, g, casts)
    b = [x for x in buffs_on(P, g) if x[1] > 0.02]
    if b:
        out("Buff/debuff uptime on you: " + ", ".join("%s %.0f%%" % (sp, 100 * u) for sp, u in b[:22]))
    return total, ab


def resource_report(P, R, g, casts):
    pw = []
    for ts, f in P.ev:
        if f[0] in ("SWING_DAMAGE", "SWING_MISSED") and f[1] == g and f[0] == "SWING_DAMAGE":
            a = adv(f)
            if a and a[0] == g:
                pw.append(a)
    if not pw:
        return
    ptype = Counter(x[3] for x in pw).most_common(1)[0][0]
    vals = [x[4] for x in pw if x[3] == ptype]
    mx = max(x[5] for x in pw if x[3] == ptype) or 1
    if ptype == 1:  # rage (x10)
        r = [v / 10 for v in vals]
        hi = sum(1 for v in r if v >= 80)
        lo = sum(1 for v in r if v < 15)
        out("Rage at your melee swings: median %.0f; ≥80 rage on %.0f%% of swings, <15 on %.0f%%." % (
            statistics.median(r), pct(hi, len(r)), pct(lo, len(r))))
        hs = casts.get("Heroic Strike", 0) + casts.get("Cleave", 0)
        if pct(hi, len(r)) > 25:
            out("  → Rage capping: queue Heroic Strike (1 target) / Cleave (2+) whenever rage > ~50. "
                "You used HS %d, Cleave %d." % (casts.get("Heroic Strike", 0), casts.get("Cleave", 0)))
        elif pct(lo, len(r)) > 30:
            out("  → Rage starved: fewer Heroic Strikes, use Bloodrage on cooldown, prioritise Shield Slam/Revenge/Sunder.")
    elif ptype == 3:
        e = vals
        out("Energy at swings: median %d; capped (≥90) on %.0f%% of swings." % (statistics.median(e),
                                                                             pct(sum(1 for v in e if v >= 90), len(e))))
    elif ptype == 0:
        out("Mana at swings: median %.0f%%." % pct(statistics.median(vals), mx))


def cmd_me(o):
    cfg = W.config()
    o["name"] = o["name"] or cfg.get("me")
    if not o["name"]:
        raise SystemExit("Tell me who you are first: wow setme <YourCharacterName>")
    P = get_pull(o)
    R = A.Roster(P)
    g = P.find_player(o["name"])
    if not g:
        raise SystemExit("%s not in this pull. Players: %s" % (o["name"], ", ".join(P.players.values())))
    header(P, "Me: %s" % P.players[g])
    dur = active_time(P, g)
    dps_detail(P, R, g, dur)
    if R.role.get(g) == "tank" or o.get("tank"):
        out("")
        boss = A.primary_npc(P, R)
        taunts, taunt_res = [], Counter()
        for ts, f in P.ev:
            if len(f) > 10 and f[1] in P.players and f[10] in A.TAUNTS:
                if f[0] == "SPELL_CAST_SUCCESS":
                    taunts.append((ts, f[1], f[5]))
                elif f[0] == "SPELL_MISSED":
                    taunt_res[f[1]] += 1
        tank_stats(P, R, g, boss, taunts, taunt_res)
        threat, _ = A.threat_model(P, R)
        if boss in threat:
            tt = threat[boss]
            mine = tt.get(g, 0)
            others = sorted(((v, x) for x, v in tt.items() if x != g), reverse=True)
            if others:
                out("  Est. threat on %s: you %s (%s TPS); next %s %s (%.0f%% of yours)" % (
                    P.name(boss), k(mine), k(mine / dur), P.players.get(others[0][1]), k(others[0][0]),
                    pct(others[0][0], mine)))
    out("")
    gear_report(P.path, g, P.players[g])


# ---------------------------------------------------------------- gear
def item_info(iid):
    cfile = os.path.join(W.CACHE, "items.json")
    try:
        with open(cfile) as fh:
            db = json.load(fh)
    except Exception:
        db = {}
    key = str(iid)
    if key in db:
        return db[key]
    info = None
    try:
        req = urllib.request.Request("https://nether.wowhead.com/tooltip/item/%d?dataEnv=4" % iid,
                                     headers={"User-Agent": "wowlog-reader"})
        with urllib.request.urlopen(req, timeout=6) as r:
            j = json.load(r)
        if "name" in j:
            txt = re.sub(r"<br\s*/?>|</tr>|</div>|</td>", "\n", j.get("tooltip", ""))
            txt = html.unescape(re.sub(r"<[^>]+>", "", txt))
            lines = []
            for x in txt.split("\n"):
                x = x.strip()
                if re.search(r"\(\d+/\d+\)", x):
                    break                      # item-set section: stop
                if x:
                    lines.append(x)
            keep = [x for x in lines if not re.match(r"(Binds|Unique|Durability|Requires|Sell Price|Item Level|"
                                                    r"Classes|Dropped|Max Stack|<)", x) and x != j["name"]]
            info = {"name": j["name"], "q": j.get("quality"), "stats": keep[:12]}
    except Exception:
        pass
    if info is None:
        info = {"name": "item %d (not on Wowhead classic)" % iid, "stats": []}
    db[key] = info
    with open(cfile, "w") as fh:
        json.dump(db, fh)
    return info


def gear_report(path, g, name):
    ci = W.latest_combatant_info(path, g)
    if not ci:
        out("Gear: no COMBATANT_INFO for %s in this log (it's written at boss pulls)." % name)
        return
    out("── Gear (from latest boss pull) — Str %d Agi %d Sta %d Int %d Spi %d Armor %d" % (
        ci["str"], ci["agi"], ci["sta"], ci["int"], ci["spi"], ci["armor"]))
    missing = []
    for slot, iid, ilvl, ench in ci["items"]:
        if not iid:
            continue
        inf = item_info(iid)
        st = "; ".join(inf["stats"][:7])
        out("  %-10s %-34s ilvl %-3d %s  %s" % (slot, inf["name"][:34], ilvl,
                                                ("[ench %s]" % ench) if ench else ("[NO ENCHANT]" if slot in W.ENCHANTABLE else ""),
                                                st[:150]))
        if slot in W.ENCHANTABLE and not ench:
            missing.append(slot)
    if missing:
        out("  Unenchanted enchantable slots: " + ", ".join(missing))


def cmd_gear(o):
    path = W.resolve_log(o["log"])
    cfg = W.config()
    segs = W.index(path)
    nm = o["name"] or cfg.get("me")
    if not nm:
        raise SystemExit("Give a name (wow gear <Name>) or set yours: wow setme <YourCharacterName>")
    seg = W.pick(segs, o["pull"])
    P = W.Pull(path, seg)
    g = P.find_player(nm)
    if not g:
        # search whole-file names
        raise SystemExit("%s not in the selected pull; try -p with a pull they were in." % nm)
    gear_report(path, g, P.players[g])


# ---------------------------------------------------------------- heal
def cmd_heal(o):
    P = get_pull(o)
    R = A.Roster(P)
    header(P, "Healing")
    dur = active_time(P, None)
    eff, over, raw = Counter(), Counter(), Counter()
    for ts, f in P.ev:
        h = heal(f)
        if h and f[1] in P.players and f[5] in P.players:
            eff[f[1]] += h[2] - h[3]; over[f[1]] += h[3]; raw[f[1]] += h[2]
    healers = [g for g in P.players if R.role.get(g) == "healer"]
    if o["name"]:
        g = P.find_player(o["name"])
        if not g:
            raise SystemExit("No player '%s'." % o["name"])
        healers = [g]
    tot = sum(eff.values())
    taken = sum(d.amt for d in (damage(ts, f) for ts, f in P.ev) if d and d.dst in P.players and not W.is_grp(d.sf))
    out("Group: %s effective healing (%s HPS), overheal %.0f%%; group took %s damage" % (
        k(tot), k(tot / dur), pct(sum(over.values()), sum(raw.values())), k(taken)))
    out("  " + ", ".join("%s %s (%.0f%%, OH %.0f%%)" % (P.players[g], k(eff[g]), pct(eff[g], tot), pct(over[g], raw[g]))
                         for g, _ in eff.most_common(8)))
    # spikes on players: lost >=35% max hp within 3s
    spikes = find_spikes(P)
    for g in healers:
        out("")
        heal_detail(P, R, g, dur, spikes)


def find_spikes(P):
    hist = defaultdict(list)
    spikes = []
    for ts, f in P.ev:
        d = damage(ts, f)
        if d and d.dst in P.players and not W.is_grp(d.sf):
            mh = P.maxhp.get(d.dst, 0)
            if not mh:
                continue
            h = hist[d.dst]
            h.append((ts, d.amt))
            while h and ts - h[0][0] > 3:
                h.pop(0)
            s = sum(a for _, a in h)
            if s >= 0.35 * mh and (not spikes or spikes[-1][1] != d.dst or ts - spikes[-1][0] > 5):
                spikes.append((ts, d.dst, s))
    return spikes


def heal_detail(P, R, g, dur, spikes):
    sp = defaultdict(lambda: {"eff": 0, "over": 0, "n": 0, "crit": 0, "full": 0})
    tg = Counter()
    mana = []
    dispels = Counter()
    fails = Counter()
    casts = Counter()
    heals_t = []
    for ts, f in P.ev:
        if len(f) < 11:
            continue
        a = adv(f)
        if a and a[0] == g and a[3] == 0 and a[5]:
            mana.append((ts, pct(a[4], a[5])))
        if f[1] != g:
            continue
        h = heal(f)
        if h and f[5] in P.players:
            s = sp[h[1]]
            e = h[2] - h[3]
            s["eff"] += e; s["over"] += h[3]; s["n"] += 1; s["crit"] += h[4]
            s["full"] += (e == 0)
            tg[f[5]] += e
            if e > 0:
                heals_t.append((ts, f[5]))
        elif f[0] == "SPELL_DISPEL" and len(f) > 13:
            dispels[f[13]] += 1
        elif f[0] == "SPELL_CAST_FAILED" and len(f) > 12:
            fails[f[12]] += 1
        elif f[0] == "SPELL_CAST_SUCCESS":
            casts[f[10]] += 1
    tot = sum(s["eff"] for s in sp.values())
    raw = tot + sum(s["over"] for s in sp.values())
    act, death = activity(P, g)
    out("%s — %s: %s effective (%s HPS), overheal %.0f%%, active %.0f%%%s" % (
        P.players[g], R.label(g), k(tot), k(tot / dur), pct(raw - tot, raw), act,
        ("; died %s" % mmss(P.rel(death))) if death else ""))
    out("  %-24s %8s %5s %6s %5s %5s %s" % ("Spell", "Eff", "Share", "Heals", "OH%", "Crit", "Wasted(0 eff)"))
    for name, s in sorted(sp.items(), key=lambda x: -x[1]["eff"])[:10]:
        out("  %-24s %8s %4.0f%% %6d %4.0f%% %4.0f%% %d" % (
            name[:24], k(s["eff"]), pct(s["eff"], tot), s["n"], pct(s["over"], s["eff"] + s["over"]),
            pct(s["crit"], s["n"]), s["full"]))
    out("  Targets: " + ", ".join("%s %.0f%%" % (P.players.get(t, "?"), pct(v, tot)) for t, v in tg.most_common(8)))
    if mana:
        vals = [m for _, m in mana]
        low = sum(1 for m in vals if m < 20)
        oom = next((t for t, m in mana if m < 10), None)
        out("  Mana: start %.0f%%, end %.0f%%, lowest %.0f%%%s" % (vals[0], vals[-1], min(vals),
                                                                ("; under 10%% at %s" % mmss(P.rel(oom))) if oom else ""))
    if dispels:
        out("  Dispelled: " + ", ".join("%s ×%d" % x for x in dispels.most_common(6)))
    if fails:
        out("  Failed casts: " + ", ".join("%s %d" % x for x in fails.most_common(5)))
    # reaction to spikes
    react = []
    for ts, victim, amt in spikes:
        nxt = next((t for t, v in heals_t if v == victim and ts < t <= ts + 6), None)
        react.append(nxt - ts if nxt else None)
    if spikes:
        got = [r for r in react if r is not None]
        out("  Big hits on group (≥35%% HP in 3s): %d — you healed that player within 6s on %d (median %.1fs)" % (
            len(spikes), len(got), statistics.median(got) if got else 0))
    deaths = [(ts, f[5]) for ts, f in P.ev if f[0] == "UNIT_DIED" and f[5] in P.players]
    for ts, v in deaths:
        last = [t for t, x in heals_t if x == v and ts - 6 <= t <= ts]
        out("  %s died at %s — your heals on them in last 6s: %d" % (P.players[v], mmss(P.rel(ts)), len(last)))


# ---------------------------------------------------------------- clean
def cmd_clean(o):
    days = float(o["name"]) if o["name"] else 3.0
    files = sorted(glob.glob(os.path.join(W.LOGDIR, "WoWCombatLog-*.txt")), key=os.path.getmtime)
    now = time.time()
    os.makedirs(W.ARCHIVE, exist_ok=True)
    freed = 0
    for p in files:
        age = (now - os.path.getmtime(p)) / 86400
        mb = os.path.getsize(p) / 1e6
        if now - os.path.getmtime(p) < 600:
            out("keep  %s (%.1f MB) — being written now" % (os.path.basename(p), mb)); continue
        if age < days:
            out("keep  %s (%.1f MB, %.1f days old)" % (os.path.basename(p), mb, age)); continue
        segs = W.index(p)
        bosses = [s for s in segs if s["kind"] == "boss"]
        if o["dry"]:
            out("would delete %s (%.1f MB), archiving %d boss pulls" % (os.path.basename(p), mb, len(bosses)))
            continue
        base = os.path.basename(p)[:-4]
        with open(p, "rb") as fh:
            for s in bosses:
                fh.seek(s["so"])
                data = fh.read(s["eo"] - s["so"])
                nm = re.sub(r"[^A-Za-z0-9]+", "_", s["name"])
                with gzip.open(os.path.join(W.ARCHIVE, "%s_%02d_%s_%s.txt.gz" % (base, s["n"], nm, s["result"] or "x")), "wb") as g:
                    g.write(data)
        os.remove(p)
        try:
            os.remove(os.path.join(W.CACHE, "index-" + os.path.basename(p) + ".json"))
        except OSError:
            pass
        freed += mb
        out("deleted %s (%.1f MB), archived %d boss pulls" % (os.path.basename(p), mb, len(bosses)))
    arch = sum(os.path.getsize(x) for x in glob.glob(os.path.join(W.ARCHIVE, "*")))
    out("Freed %.1f MB. Archive: %s (%.1f MB). Read an archived pull with: wow boss --log <file.gz>" % (
        freed, W.ARCHIVE, arch / 1e6))


def cmd_setme(o):
    if not o["name"]:
        raise SystemExit("Usage: wow setme <YourCharacterName>")
    W.save_config(me=o["name"])
    out("Saved: you are %s" % o["name"])


def cmd_setdir(o):
    if not o["name"] or not os.path.isdir(o["name"]):
        raise SystemExit("Usage: wow setdir \"<path to World of Warcraft/_forever_/Logs>\" (folder must exist)")
    W.save_config(logdir=o["name"])
    out("Saved log folder: %s" % o["name"])


# ---------------------------------------------------------------- main
CMDS = {"pulls": cmd_pulls, "death": cmd_death, "deaths": cmd_death, "boss": cmd_boss,
        "tanks": cmd_tanks, "tank": cmd_tanks, "me": cmd_me, "dps": cmd_dps, "heal": cmd_heal,
        "heals": cmd_heal, "gear": cmd_gear, "clean": cmd_clean, "setme": cmd_setme,
        "setdir": cmd_setdir}


def main():
    o = parse_args(sys.argv[1:])
    if o["cmd"] not in CMDS:
        print(__doc__)
        return
    CMDS[o["cmd"]](o)


if __name__ == "__main__":
    main()
