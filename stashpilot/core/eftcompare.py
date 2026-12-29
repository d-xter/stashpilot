"""How the view through a sight looks: pictures of eftcompare.com, a site that /user/Drumsmasher17/ on Reddit made to compare them.

Nothing of it is in StashPilot. A picture is only downloaded when somebody looks at that sight.
"""
import urllib.parse

from . import prices

SITE = "https://eftcompare.com"
MAKER = "https://www.reddit.com/user/Drumsmasher17/"
KEEP = 80                   # pictures kept on disk, the oldest go first
SCOPE_PLACES = {"25 m": "optics/Interchange_25m", "80 m": "optics/Customs_80m", "375 m": "optics/Lighthouse_375m",
                "Night vision": "optics/Interchange_NVGs"}
DOT_PLACES = {"Dorms": "holos/Holos_Dorms", "The Lab": "holos/Holos_Labs"}
# start of the name of the item -> its name on the site
FIXED = {"BelOMO PSO-1M2 4x24": "PSO1", "Kiba Arms Short Prism 2.5x": "PRISM", "Monstrum Tactical Compact Prism": "COMPACT",
         "NPZ 1P78-1": "1P78", "NPZ USP-1 Tyulpan": "TYULPAN", "PU 3.5x": "PU35", "SIG Sauer BRAVO4": "BRAVO",
         "SwampFox Trihawk": "TRIHAWK", "Trijicon ACOG TA01NSN": "ACOG01", "Trijicon ACOG TA11D": "ACOG11",
         "VOMZ Pilad 4x32": "PILAD"}
ZOOM = {"Burris FullField TAC30": "TAC30", "ELCAN SpecterDR": "ELCAN", "EOTech HHS-1": "HHS1", "EOTech Vudu 1-6x24": "VUDU",
        "Hensoldt FF 4-16x56": "FF416", "KMZ 1P59": "1P59", "KMZ 1P69": "1P69", "Leupold Mark 4 LR": "LPMK4",
        "March Tactical 3-24x42": "MARCH", "NcSTAR ADO P4": "ADO", "Nightforce ATACR": "ATACR",
        "Schmidt & Bender PM II 1-8x24": "PMII8", "Schmidt & Bender PM II 3-20x50": "PMII20",
        "Schmidt & Bender PM II 5-25x56": "PMII25", "SIG Sauer TANGO6T": "TANGO", "Valday PS-320": "VALDAY",
        "Vortex Razor HD Gen.2": "RAZOR"}
DOTS = {"EOTech 553": "553", "Aimpoint ACRO": "ACRO", "Wilcox BOSS": "BOSS", "Aimpoint CompM4": "COMP4", "Leupold DeltaPoint": "DP",
        "Axion Kobra EKP-8-02": "EKP02", "Axion Kobra EKP-1S-03": "EKP03", "Axion Kobra EKP-8-18": "EKP18", "EOTech EXPS3": "EXPS3",
        "Burris FastFire 3": "FF3", "Aimpoint Micro H-2": "H2", "ELCAN Specter HCO": "HCO", "Holosun HS401G5": "HS401",
        "Valday Krechet": "KRECHET", "Walther MRS": "MRS", "NPZ PK1 Obzor": "OBZOR", "OKP-7 reflex sight (Dovetail)": "OKP7DT",
        "OKP-7 reflex sight": "OKP7", "VOMZ Pilad P1x42": "P142", "BelOMO PK-06": "PK06", "Valday PK-120": "PK120",
        "BelOMO PK-AA": "PKAA", "Aimpoint PRO": "PRO", "Trijicon RMR": "RMR", "SIG Sauer ROMEO4": "ROMEO4",
        "SIG Sauer ROMEO7": "ROMEO7", "SIG Sauer ROMEO8T": "ROMEO8", "Trijicon SRS-02": "SRS", "Aimpoint Micro T-1": "T1",
        "Torrey Pines Logic T12W": "T12", "Vortex Razor AMG UH-1": "UH1", "Leapers UTG": "UTG", "EOTech XPS3-0": "XPS30",
        "EOTech XPS3-2": "XPS32"}
MARKS = {"BOSS": 4, "EKP02": 4, "EKP03": 4, "EKP18": 4, "MRS": 4, "P142": 3, "PK06": 3, "UTG": 2}      # with more than one reticle
ONLY = {"1P59": ("80 m",)}


def views(name):
    """The pictures there are for the sight with this name. -> {place: {what: path}}, empty when the site does not have it"""
    key = lambda table: next((k for start, k in table.items() if name.startswith(start)), None)
    if k := key(DOTS):
        some = range(MARKS.get(k, 1))
        return {place: {f"Reticle {n + 1}" if len(some) > 1 else "": f"{path}____{k}____{n}" for n in some}
                for place, path in DOT_PLACES.items()}
    zoom, k = (True, key(ZOOM)) if key(ZOOM) else (False, key(FIXED))
    return {place: {"Zoomed out": f"{path}____{k}____min", "Zoomed in": f"{path}____{k}____zoomed"} if zoom
            else {"": f"{path}____{k}____min"} for place, path in SCOPE_PLACES.items() if place in ONLY.get(k, SCOPE_PLACES)} if k else {}


def picture(path):
    """The bytes of a picture, from disk when you looked at it before"""
    folder = prices.CACHE / "sights"
    f = folder / (path.replace("/", "_") + ".webp")
    if f.exists():
        return f.read_bytes()
    raw = prices.fetch(f"{SITE}/images/{urllib.parse.quote(path)}.webp", timeout=20)
    if raw[8:12] != b"WEBP":            # the site answers with its own page when it does not have something
        raise ValueError("eftcompare.com does not have this picture")
    prices.save_atomic(f, raw)
    for old in sorted(folder.glob("*.webp"), key=lambda p: p.stat().st_mtime)[:-KEEP]:
        old.unlink(missing_ok=True)
    return raw
