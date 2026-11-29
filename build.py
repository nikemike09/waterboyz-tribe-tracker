"""Waterboyz Tribe Tracker: read the ARK save and write site/data.json.

Usage:
  python build.py --save path/to/save.ark          (use a file already on disk)
  python build.py --ftp                             (download the newest save first)
FTP settings come from the environment: FTP_HOST, FTP_PORT, FTP_USER, FTP_PASS, FTP_DIR (optional).
"""
import argparse, collections, datetime, ftplib, json, os, re, sys, tempfile

TRIBE_NAME = os.environ.get("TRIBE_NAME", "Tribe of Huffy")
NAMES = {
    "Lystro_Character_BP_C": "Lystrosaurus", "Para_Character_BP_C": "Parasaur", "Dilo_Character_BP_C": "Dilophosaur",
    "Pachyrhino_Character_BP_C": "Pachyrhinosaurus", "Moschops_Character_BP_C": "Moschops", "Cat_Character_BP_C": "Cat",
    "Pegomastax_Character_BP_C": "Pegomastax", "Turtle_Character_BP_C": "Carbonemys", "Argent_Character_BP_C": "Argentavis",
    "BionicPara_Character_BP_C": "Tek Parasaur", "Compy_Character_BP_C": "Compy",
}
STAT = ["health", "stamina", "oxygen", "food", "water", "weight", "melee", "speed", "craft"]


def nice(cls):
    if cls in NAMES:
        return NAMES[cls]
    s = re.sub(r"_Character_BP.*$|_BP_C$|_C$", "", cls or "")
    return re.sub(r"(?<=[a-z])(?=[A-Z])|_", " ", s).strip() or "Unknown"


class TlsFtp(ftplib.FTP_TLS):
    """FTP over TLS that reuses the control connection's TLS session for file transfers (many servers require it)."""

    def ntransfercmd(self, cmd, rest=None):
        conn, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        if self._prot_p:
            conn = self.context.wrap_socket(conn, server_hostname=self.host, session=self.sock.session)
        return conn, size


def ftp_connect(host, port, user, password):
    """The server insists on TLS. Check its certificate if we can; if it cannot be checked
    (self-signed, or we connect by IP address), still encrypt but say so in the log."""
    import ssl
    last = None
    for verify in (True, False):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        if not verify:
            ctx.verify_mode = ssl.CERT_NONE
        try:
            ftp = TlsFtp(context=ctx); ftp.connect(host, port, timeout=60)
            ftp.auth(); ftp.login(user, password); ftp.prot_p(); ftp.set_pasv(True)
            print("FTP: connected over TLS,", "certificate checked" if verify else "certificate NOT checked (encrypted only)")
            return ftp
        except ssl.SSLCertVerificationError as e:
            last = e
            print("FTP: could not check the server's certificate:", getattr(e, "verify_message", e))
            continue
    raise last


def ftp_fetch(dest):
    # Values pasted into settings often carry a stray space or line break; drop it.
    host = os.environ["FTP_HOST"].strip(); port = int((os.environ.get("FTP_PORT") or "21").strip())
    ftp = ftp_connect(host, port, os.environ["FTP_USER"].strip(), os.environ["FTP_PASS"].strip())
    want = os.environ.get("FTP_DIR", "")
    candidates = [want] if want else []
    candidates += ["ShooterGame/Saved", "/ShooterGame/Saved"]
    saves = None
    for base in candidates:
        try:
            ftp.cwd("/"); ftp.cwd(base)
        except ftplib.all_errors:
            continue
        if want and base == want:
            saves = ftp.pwd(); break
        for d in ftp.nlst():
            if "SavedArk" in d:
                ftp.cwd(d)
                maps = [m for m in ftp.nlst() if m.endswith("_WP")]
                if maps:
                    ftp.cwd(maps[0]); saves = ftp.pwd(); break
        if saves:
            break
    if not saves:
        raise SystemExit("Could not find the save folder over FTP. Set FTP_DIR to its path.")
    names = ftp.nlst()
    arks = [n for n in names if re.fullmatch(r"[A-Za-z0-9]+_WP\.ark", os.path.basename(n))]
    if not arks:
        raise SystemExit("No world save (.ark) found in " + saves)
    name = arks[0]
    stamp = None
    try:
        r = ftp.sendcmd("MDTM " + name)
        stamp = datetime.datetime.strptime(r.split()[1][:14], "%Y%m%d%H%M%S").replace(tzinfo=datetime.timezone.utc)
    except ftplib.all_errors:
        pass
    ftp.voidcmd("TYPE I")
    with open(dest, "wb") as f:
        ftp.retrbinary("RETR " + name, f.write, blocksize=1 << 20)
    ftp.quit()
    return stamp


def build(save_path, saved_at):
    from arkparser import WorldSave, export_tamed, get_map_config
    s = WorldSave.load(save_path)
    mapname = os.environ.get("MAP_FILE", "Astraeos_WP.ark")
    mc = get_map_config(mapname)

    def pv(o, k):
        try:
            return o.get_property_value(k) if o.has_property(k) else None
        except Exception:
            return None

    def ll(l):
        return round(l.y / mc.lat_div + mc.lat_shift, 1), round(l.x / mc.lon_div + mc.lon_shift, 1)

    def status(o):
        try:
            c = o.components; c = list(c.values()) if isinstance(c, dict) else list(c or [])
        except Exception:
            c = []
        for x in c:
            if "Status" in str(getattr(x, "class_name", "")):
                return x
        return None

    survivors = []; tribe_id = None
    for p in s.get_player_pawns():
        if not p.location:
            continue
        st = status(p)
        lvl = ((pv(st, "BaseCharacterLevel") or 1) + (pv(st, "ExtraCharacterLevel") or 0)) if st else None
        la, lo = ll(p.location)
        if pv(p, "TribeName") == TRIBE_NAME:
            tribe_id = pv(p, "TargetingTeam")
            survivors.append(dict(name=pv(p, "PlayerName") or "Survivor", lat=la, lon=lo, level=lvl))

    rows = []; cryo_loc = {}
    for t in export_tamed(s, mc):
        if t.get("tribe") != TRIBE_NAME:
            continue
        if tribe_id is None:
            tribe_id = t.get("tribeid")
        if t.get("cryo"):
            cryo_loc[(t.get("name"), t.get("lvl"))] = (t.get("lat"), t.get("lon"))
            continue
        by = t.get("imprinter") or (t.get("tamer") if t.get("tamer") != t.get("tribe") else "")
        mat = int(float(t.get("maturation") or 100))
        rows.append(dict(kind="tame", species=nice(t["creature"]), name=t.get("name") or "", sex=t.get("sex") or "",
                         level=t["lvl"], lat=round(t["lat"], 1), lon=round(t["lon"], 1),
                         health=t["hp-w"] + t["hp-t"], melee=t["melee-w"] + t["melee-t"], weight=t["weight-w"] + t["weight-t"],
                         imprint=round((t.get("imprint") or 0) * 100), by=by or "", baby=mat < 100))

    for o in s.get_creatures():
        if not o.location or tribe_id is None:
            continue
        if pv(o, "TamingTeamID") == tribe_id and pv(o, "TargetingTeam") != tribe_id:
            st = status(o); la, lo = ll(o.location)
            rows.append(dict(kind="taming", species=nice(str(o.class_name)), name="", sex="Female" if pv(o, "bIsFemale") else "Male",
                             level=(pv(st, "BaseCharacterLevel") if st else None), lat=la, lon=lo))

    for item, _ in s.iter_cryopod_creatures():
        rec = {}
        for e in item.get_property_value("CustomItemDatas") or []:
            if not isinstance(e, dict):
                continue
            if e.get("CustomDataName") == "Dino":
                st = e.get("CustomDataStrings") or []
                m = re.match(r"(.*) - Lvl (\d+) \((.*)\)", st[1]) if len(st) > 1 else None
                if m:
                    rec.update(name=m.group(1), level=int(m.group(2)))
                rec["sex"] = st[3].title() if len(st) > 3 else ""
                rec["tribe"] = st[5] if len(st) > 5 else ""
                rec["by"] = st[10] if len(st) > 10 else ""
                rec["cls"] = (e.get("CustomDataClasses") or [""])[0]
            elif e.get("CustomDataName") == "DinoPoints":
                pts = e.get("CustomDataStrings") or []
                rec["points"] = {STAT[i]: [int(x or 0) for x in p.split("/")] for i, p in enumerate(pts) if i < len(STAT)}
        if rec.get("tribe") != TRIBE_NAME or "level" not in rec:
            continue
        la, lo = cryo_loc.get((rec["name"], rec["level"]), (None, None))
        if la is None:
            continue
        sp = nice(rec["cls"]); p = rec.get("points", {})
        g = lambda k: sum(p.get(k, [0, 0])[:2]) if p else None
        rows.append(dict(kind="stored", species=sp, name=rec["name"] if rec["name"] != sp else "", sex=rec["sex"], level=rec["level"],
                         lat=round(la, 1), lon=round(lo, 1), health=g("health"), melee=g("melee"), weight=g("weight"), by=rec["by"]))

    for o in s.objects:
        if str(o.class_name) == "Raft_BP_C" and o.has_location and tribe_id is not None and pv(o, "TargetingTeam") == tribe_id:
            la, lo = ll(o.location)
            rows.append(dict(kind="raft", species="Raft", name="", sex="", level=None, lat=la, lon=lo))

    # bases: groups of the tribe's structures
    pts = []
    try:
        for o in s.get_structures():
            if o.has_location and tribe_id is not None and pv(o, "TargetingTeam") == tribe_id and str(o.class_name) != "Raft_BP_C":
                l = o.location
                pts.append((l.y / mc.lat_div + mc.lat_shift, l.x / mc.lon_div + mc.lon_shift))
    except Exception as e:
        print("bases skipped:", e)
    groups = []
    for la, lo in pts:
        for g in groups:
            if abs(g[0] / g[2] - la) < 2.0 and abs(g[1] / g[2] - lo) < 2.0:
                g[0] += la; g[1] += lo; g[2] += 1; break
        else:
            groups.append([la, lo, 1])
    bases = sorted((dict(lat=round(g[0] / g[2], 1), lon=round(g[1] / g[2], 1), structures=g[2]) for g in groups if g[2] >= 15),
                   key=lambda b: -b["structures"])

    return dict(server="Waterboyz", map="Astraeos", tribe=TRIBE_NAME, bases=bases,
                saved=(saved_at or datetime.datetime.now(datetime.timezone.utc)).isoformat(timespec="seconds"),
                built=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                rows=rows, survivors=survivors)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--save"); ap.add_argument("--ftp", action="store_true"); ap.add_argument("--out", default="site/data.json")
    a = ap.parse_args()
    stamp = None
    if a.ftp:
        path = os.path.join(tempfile.mkdtemp(), "save.ark"); stamp = ftp_fetch(path)
    elif a.save:
        path = a.save; stamp = datetime.datetime.fromtimestamp(os.path.getmtime(path), datetime.timezone.utc)
    else:
        ap.error("give --save or --ftp")
    data = build(path, stamp)
    if not data["rows"] and not data["survivors"]:
        raise SystemExit("Parsed the save but found nothing for " + TRIBE_NAME + "; leaving the old data in place.")
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    json.dump(data, open(a.out, "w"))
    kinds = collections.Counter(r["kind"] for r in data["rows"])
    print("wrote", a.out, dict(kinds), "survivors", len(data["survivors"]), "saved", data["saved"])


if __name__ == "__main__":
    main()
