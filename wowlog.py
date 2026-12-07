"""Core combat-log parsing for WoW Forever (COMBAT_LOG_VERSION 22, advanced logging on).

Two passes:
  1. index(): fast scan of the whole file -> list of pulls (boss encounters + trash pulls),
     cached and extended incrementally, so it stays fast while the game is still writing.
  2. load(): full parse of just one pull's byte range.
"""
import csv, datetime, glob, gzip, json, os, re, shutil
from collections import defaultdict, Counter

HOME = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HOME, "cache")
ARCHIVE = os.path.join(HOME, "archive")
CONFIG = os.path.join(HOME, "config.json")
LOGDIR_CANDIDATES = [
    "/Applications/World of Warcraft/_forever_/Logs",
    r"C:\Program Files (x86)\World of Warcraft\_forever_\Logs",
    r"C:\Program Files\World of Warcraft\_forever_\Logs",
    r"D:\World of Warcraft\_forever_\Logs",
    os.path.expanduser("~/Games/World of Warcraft/_forever_/Logs"),
]
TRASH_GAP = 6.0          # seconds without group-vs-enemy combat that ends a trash pull
INDEX_VERSION = 2

os.makedirs(CACHE, exist_ok=True)


def config():
    try:
        with open(CONFIG) as fh:
            return json.load(fh)
    except Exception:
        return {}


def save_config(**kw):
    c = config()
    c.update(kw)
    with open(CONFIG, "w") as fh:
        json.dump(c, fh, indent=2)


def _logdir():
    d = config().get("logdir") or os.environ.get("WOW_LOGDIR")
    if d:
        return d
    for d in LOGDIR_CANDIDATES:
        if os.path.isdir(d):
            return d
    return LOGDIR_CANDIDATES[0]


LOGDIR = _logdir()


# ---------------------------------------------------------------- unit flags
AFF_GROUP = 0x7          # mine | party | raid
T_PLAYER, T_NPC, T_PET, T_GUARDIAN = 0x400, 0x800, 0x1000, 0x2000


def fl(x):
    try:
        return int(x, 16)
    except Exception:
        return 0


def is_grp(f):        # group member or group pet/guardian
    return bool(f & AFF_GROUP) and bool(f & (T_PLAYER | T_PET | T_GUARDIAN))


def is_grp_player(f):
    return bool(f & AFF_GROUP) and bool(f & T_PLAYER)


def is_foe(f):        # hostile/neutral and not in our group
    return bool(f & 0x60) and not (f & AFF_GROUP)


def short(name):
    if not name or name == "nil":
        return "?"
    return name.split("-")[0]


# ---------------------------------------------------------------- time
_dcache = {}


def parse_ts(s):
    """'12/6/2026 22:45:13.084-6' -> seconds (absolute, tz ignored)."""
    d, t = s.split(" ", 1)
    o = _dcache.get(d)
    if o is None:
        m, dd, y = (int(x) for x in d.split("/"))
        o = datetime.date(y, m, dd).toordinal() * 86400
        _dcache[d] = o
    k = max(t.rfind("-"), t.rfind("+"))
    if k > 0:
        t = t[:k]
    h, mi, se = t.split(":")
    return o + int(h) * 3600 + int(mi) * 60 + float(se)


def clock(ts):
    s = int(ts) % 86400
    return "%02d:%02d:%02d" % (s // 3600, s % 3600 // 60, s % 60)


def mmss(sec):
    sec = max(0, sec)
    return "%d:%02d" % (int(sec) // 60, int(sec) % 60)


# ---------------------------------------------------------------- log files
def newest_log():
    files = glob.glob(os.path.join(LOGDIR, "WoWCombatLog-*.txt"))
    if not files:
        raise SystemExit("No combat logs in %s. Type /combatlog in game first, or point the tool at "
                         "your Logs folder: wow setdir \"<path to _forever_/Logs>\"" % LOGDIR)
    return max(files, key=os.path.getmtime)


def resolve_log(path=None):
    if not path:
        return newest_log()
    if path.endswith(".gz"):
        out = os.path.join(CACHE, os.path.basename(path)[:-3])
        if not os.path.exists(out):
            with gzip.open(path, "rb") as src, open(out, "wb") as dst:
                shutil.copyfileobj(src, dst)
        return out
    return path


# ---------------------------------------------------------------- pass 1: index
def _is_combat(ev):
    return (ev.endswith("_DAMAGE") or ev.endswith("_MISSED")
            or ev in ("DAMAGE_SHIELD", "DAMAGE_SPLIT"))


def _new_seg(kind, name, ts, off):
    return {"kind": kind, "name": name, "start": ts, "end": ts, "last": ts,
            "so": off, "eo": off, "result": "", "deaths": 0, "foes": {}, "open": True}


def _close(seg):
    seg["open"] = False
    if seg["kind"] == "trash":
        top = sorted(seg["foes"].items(), key=lambda kv: -kv[1])
        seg["name"] = ", ".join(n for n, _ in top[:2]) or "?"
    seg["foes"] = {}
    return seg


def _scan(path, start_off):
    segs = []
    boss = cur = None
    pos = start_off
    with open(path, "rb") as fh:
        fh.seek(start_off)
        for raw in fh:
            if not raw.endswith(b"\n"):
                break                      # partial line still being written
            lpos = pos
            pos += len(raw)
            line = raw.decode("utf-8", "replace")
            try:
                tss, rest = line.rstrip("\r\n").split("  ", 1)
                ts = parse_ts(tss)
            except Exception:
                continue
            c = rest.find(",")
            ev = rest[:c] if c >= 0 else rest
            if ev == "ENCOUNTER_START":
                if cur:
                    segs.append(_close(cur)); cur = None
                if boss:
                    segs.append(_close(boss))
                p = next(csv.reader([rest]))
                boss = _new_seg("boss", p[2], ts, lpos)
                boss["eid"] = p[1]
                continue
            if ev == "ENCOUNTER_END":
                if boss:
                    p = next(csv.reader([rest]))
                    boss["result"] = "kill" if p[5] == "1" else "wipe"
                    boss["end"] = ts
                    boss["eo"] = pos
                    segs.append(_close(boss)); boss = None
                continue
            if boss:
                boss["eo"] = pos
                boss["last"] = boss["end"] = ts
                if ev == "UNIT_DIED":
                    p = rest.split(",", 9)
                    if len(p) > 7 and is_grp_player(fl(p[7])):
                        boss["deaths"] += 1
                continue
            if _is_combat(ev):
                p = rest.split(",", 9)
                if len(p) < 8:
                    continue
                sf, df = fl(p[3]), fl(p[7])
                foe = None
                if is_grp(sf) and is_foe(df):
                    foe = p[6]
                elif is_grp(df) and is_foe(sf):
                    foe = p[2]
                if foe is None:
                    continue
                if cur and ts - cur["last"] > TRASH_GAP:
                    segs.append(_close(cur)); cur = None
                if not cur:
                    cur = _new_seg("trash", "", ts, lpos)
                cur["last"] = cur["end"] = ts
                cur["eo"] = pos
                n = foe.strip('"')
                cur["foes"][n] = cur["foes"].get(n, 0) + 1
                continue
            if cur:
                if ts - cur["last"] <= 2.5:
                    cur["eo"] = pos
                    if ev == "UNIT_DIED":
                        p = rest.split(",", 9)
                        if len(p) > 7 and is_grp_player(fl(p[7])):
                            cur["deaths"] += 1
                elif ts - cur["last"] > TRASH_GAP:
                    segs.append(_close(cur)); cur = None
    for s in (cur, boss):
        if s:
            s["open"] = True
            if s["kind"] == "trash":
                top = sorted(s["foes"].items(), key=lambda kv: -kv[1])
                s["name"] = ", ".join(n for n, _ in top[:2]) or "?"
            segs.append(s)
    segs.sort(key=lambda s: s["so"])
    return segs, pos


def index(path):
    """Return list of pulls for a log file. Cached and extended incrementally."""
    size = os.path.getsize(path)
    cfile = os.path.join(CACHE, "index-" + os.path.basename(path) + ".json")
    segs, start = [], 0
    try:
        with open(cfile) as fh:
            c = json.load(fh)
        if c.get("v") == INDEX_VERSION and c["size"] <= size:
            segs, start = c["segs"], c["resume"]
    except Exception:
        pass
    if start < size:
        # drop segments starting at/after the resume point; they get rebuilt
        segs = [s for s in segs if s["so"] < start]
        new, scanned = _scan(path, start)
        segs += new
        # resume next time from the start of the last (possibly unfinished) pull
        resume = segs[-1]["so"] if segs else scanned
        if segs and not segs[-1].get("open") and scanned - segs[-1]["eo"] > 0:
            # last pull is closed: still allow a trash pull to be extended if combat resumes
            resume = segs[-1]["so"]
        keep = [s for s in segs if s["so"] < resume]
        with open(cfile, "w") as fh:
            json.dump({"v": INDEX_VERSION, "size": scanned, "resume": resume, "segs": keep}, fh)
    for i, s in enumerate(segs, 1):
        s["n"] = i
    return segs


def pull_label(s):
    dur = s["end"] - s["start"]
    res = s["result"] or ("in progress" if s.get("open") else "")
    tag = "BOSS " if s["kind"] == "boss" else ""
    d = ("  %d died" % s["deaths"]) if s["deaths"] else ""
    return "#%d  %s  %s%s  %s %s%s" % (s["n"], clock(s["start"]), tag, s["name"], mmss(dur),
                                       res, d)


def pick(segs, sel=None, prefer=None):
    """sel: None | int (1-based, negative from end) | name substring | 'boss'."""
    if not segs:
        raise SystemExit("No pulls found in this log yet.")
    if sel is None or sel == "":
        if prefer == "boss":
            b = [s for s in segs if s["kind"] == "boss"]
            if b:
                return b[-1]
        if prefer == "death":
            d = [s for s in segs if s["deaths"]]
            if d:
                return d[-1]
        return segs[-1]
    try:
        i = int(sel)
        return segs[i - 1] if i > 0 else segs[i]
    except ValueError:
        pass
    if sel == "boss":
        b = [s for s in segs if s["kind"] == "boss"]
        if b:
            return b[-1]
        raise SystemExit("No boss pulls in this log.")
    m = [s for s in segs if sel.lower() in s["name"].lower()]
    if any(s["kind"] == "boss" for s in m):
        m = [s for s in m if s["kind"] == "boss"]
    if not m:
        raise SystemExit("No pull matches '%s'. Try: wow pulls" % sel)
    return m[-1]


# ---------------------------------------------------------------- pass 2: full parse
def load(path, so, eo):
    with open(path, "rb") as fh:
        fh.seek(so)
        data = fh.read(eo - so)
    tss, rests, special = [], [], {}
    for line in data.decode("utf-8", "replace").splitlines():
        try:
            a, b = line.split("  ", 1)
            t = parse_ts(a)
        except Exception:
            continue
        if b.startswith("COMBATANT_INFO"):
            special[len(rests)] = b
        tss.append(t)
        rests.append(b)
    rows = list(csv.reader(rests))
    for i, raw in special.items():
        rows[i] = ["COMBATANT_INFO", raw]
    return list(zip(tss, rows))


class Pull:
    """One parsed pull with helpers."""

    def __init__(self, path, seg):
        self.path, self.seg = path, seg
        self.ev = load(path, seg["so"], seg["eo"])
        self.t0 = seg["start"]
        self.t1 = self.ev[-1][0] if self.ev else seg["end"]
        self.dur = max(1.0, self.t1 - self.t0)
        self.names = {}        # guid -> short name
        self.players = {}      # guid -> short name (group players)
        self.owner = {}        # pet guid -> owner guid
        self.maxhp = {}        # guid -> max hp seen
        for ts, f in self.ev:
            if len(f) < 9:
                continue
            for g, n, x in ((f[1], f[2], f[3]), (f[5], f[6], f[7])):
                if g and g != "0000000000000000" and n and n != "nil":
                    self.names.setdefault(g, short(n) if g.startswith("Player") else n)
                    if is_grp_player(fl(x)):
                        self.players[g] = short(n)
            if f[0] == "SPELL_SUMMON":
                self.owner[f[5]] = f[1]
            b = adv_base(f)
            if b is not None and len(f) > b + 18:
                g = f[b]
                if f[b + 1] not in ("0000000000000000", "0"):
                    self.owner.setdefault(g, f[b + 1])
                mh = num(f[b + 3])
                if mh > self.maxhp.get(g, 0):
                    self.maxhp[g] = mh

    def rel(self, ts):
        return ts - self.t0

    def name(self, g):
        return self.names.get(g, "?")

    def credit(self, g):
        """Owner of a pet/guardian, else itself."""
        o = self.owner.get(g)
        return o if o in self.players else g

    def find_player(self, q):
        if not q:
            return None
        q = q.lower()
        for g, n in self.players.items():
            if n.lower() == q:
                return g
        for g, n in self.players.items():
            if n.lower().startswith(q):
                return g
        return None


# ---------------------------------------------------------------- event decoding
def num(x):
    try:
        return int(x)
    except Exception:
        try:
            return int(float(x))
        except Exception:
            return 0


def adv_base(f):
    """Index of the advanced-info block for events that carry it, else None."""
    ev = f[0]
    if ev.startswith("SWING_DAMAGE") or ev == "ENVIRONMENTAL_DAMAGE":
        return 9
    if (ev.endswith("_DAMAGE") or ev.endswith("_HEAL") or ev.endswith("_ENERGIZE")
            or ev.endswith("_DRAIN") or ev.endswith("_LEECH") or ev == "SPELL_CAST_SUCCESS"
            or ev in ("DAMAGE_SHIELD", "DAMAGE_SPLIT") or ev.endswith("_DAMAGE_LANDED")):
        return 12
    return None


def adv(f):
    """(guid, hp, maxhp, powertype, power, maxpower) from the advanced block."""
    b = adv_base(f)
    if b is None or len(f) <= b + 12:
        return None
    pt, pw, pm = f[b + 10], f[b + 11], f[b + 12]
    if "|" in pt:
        pt, pw, pm = pt.split("|")[0], pw.split("|")[0], pm.split("|")[0]
    return f[b], num(f[b + 2]), num(f[b + 3]), num(pt), num(pw), num(pm)


class D:
    """Decoded damage event."""
    __slots__ = ("ts", "ev", "src", "dst", "sf", "df", "sid", "spell", "school", "amt",
                 "over", "resist", "block", "absorb", "crit", "glance", "crush", "hpg",
                 "hp", "maxhp", "periodic")


def damage(ts, f, landed=False):
    ev = f[0]
    if ev.endswith("_DAMAGE_LANDED"):
        if not landed:
            return None
    elif not (ev.endswith("_DAMAGE") or ev in ("DAMAGE_SHIELD", "DAMAGE_SPLIT")):
        return None
    d = D()
    d.ts, d.ev = ts, ev
    d.src, d.dst, d.sf, d.df = f[1], f[5], fl(f[3]), fl(f[7])
    d.periodic = "PERIODIC" in ev
    if ev.startswith("SWING"):
        d.sid, d.spell, a, b = "melee", "Melee", 28, 9
    elif ev == "ENVIRONMENTAL_DAMAGE":
        d.sid, d.spell, a, b = "env", (f[28].title() if len(f) > 28 else "Env"), 29, 9
    else:
        d.sid, d.spell, a, b = f[9], f[10], 31, 12
    if len(f) <= a + 6:
        return None
    d.amt, d.over, d.school = num(f[a]), num(f[a + 2]), num(f[a + 3])
    d.resist, d.block, d.absorb = num(f[a + 4]), num(f[a + 5]), num(f[a + 6])
    d.crit = len(f) > a + 7 and f[a + 7] == "1"
    d.glance = len(f) > a + 8 and f[a + 8] == "1"
    d.crush = len(f) > a + 9 and f[a + 9] == "1"
    d.hpg, d.hp, d.maxhp = f[b], num(f[b + 2]), num(f[b + 3])
    return d


def miss(f):
    """(spellid, spellname, misstype, amount) for *_MISSED events."""
    ev = f[0]
    if not ev.endswith("_MISSED"):
        return None
    if ev.startswith("SWING"):
        return "melee", "Melee", f[9] if len(f) > 9 else "?", num(f[11]) if len(f) > 11 else 0
    return f[9], f[10], f[12] if len(f) > 12 else "?", num(f[14]) if len(f) > 14 else 0


def heal(f):
    """(spellid, spellname, amount, overheal, crit) for *_HEAL events."""
    if not f[0].endswith("_HEAL") or len(f) < 34:
        return None
    return f[9], f[10], num(f[31]), num(f[33]), len(f) > 35 and f[35] == "1"


SLOTS = ["Head", "Neck", "Shoulder", "Shirt", "Chest", "Waist", "Legs", "Feet", "Wrist", "Hands",
         "Ring 1", "Ring 2", "Trinket 1", "Trinket 2", "Back", "Main hand", "Off hand", "Ranged",
         "Tabard"]
ENCHANTABLE = {"Head", "Shoulder", "Chest", "Legs", "Feet", "Wrist", "Hands", "Back",
               "Main hand", "Off hand"}


def combatant_info(raw):
    """Parse a COMBATANT_INFO line -> dict(guid, stats, items[(slot, id, ilvl, enchant)])."""
    head = raw.split(",[", 1)[0].split(",")
    out = {"guid": head[1], "str": num(head[3]), "agi": num(head[4]), "sta": num(head[5]),
           "int": num(head[6]), "spi": num(head[7]), "armor": num(head[24]) if len(head) > 24 else 0}
    m = re.search(r"\],\([^)]*\),\[(.*)\]", raw)
    items = []
    if m:
        for i, it in enumerate(re.findall(r"\((\d+),(\d+),\(([^)]*)\),\([^)]*\),\([^)]*\)\)",
                                          m.group(1))):
            iid, ilvl, ench = it
            e = [x for x in ench.split(",") if x and x != "0"]
            slot = SLOTS[i] if i < len(SLOTS) else "Slot %d" % i
            items.append((slot, int(iid), int(ilvl), e[0] if e else ""))
    out["items"] = items
    return out


def latest_combatant_info(path, guid):
    """Most recent COMBATANT_INFO for guid anywhere in the file (bytes scan)."""
    key = ("COMBATANT_INFO," + guid).encode()
    best = None
    with open(path, "rb") as fh:
        for raw in fh:
            if key in raw:
                best = raw
    if not best:
        return None
    return combatant_info(best.decode("utf-8", "replace").split("  ", 1)[1].strip())
