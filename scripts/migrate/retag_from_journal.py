"""One-off (2026-10-16): rebuild tags after a data reset, from the extdisk import journal.

The journal records src (old folder path) -> dst (file in ~/Storage) for every copied file,
so the old folder structure becomes direct-named manual tags:
  SCNU/**, OS_Images/**, Social_Media/**, Design/**, Subway  -> mirrored tag paths
  Pictures/Videos sub-folders -> 永雏塔菲/表情包, 永雏塔菲/短视频, ...
  Music -> 歌单/* and 歌手/* from Music/INDEX/*.md, 音效
  ~/Agents/collect -> Collect + scripts/migrate/collect-tags.json (dimension prefix dropped)

usage: python scripts/migrate/retag_from_journal.py JOURNAL [--apply]
"""
import collections, json, os, re, sys, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
from filedex import config, db, tags  # noqa: E402

OLD = "/mnt/extdisk/Storage/"
COLLECT = os.path.expanduser("~/Agents/collect/")
INDEX = OLD + "Music/INDEX"
MIRROR = {"SCNU", "OS_Images", "Social_Media", "Design", "Subway"}
SEG = {"windows": "Windows", "xp": "XP", "xp64": "XP64", "vista": "Vista", "me": "Me",
       "Dos+3.1": "DOS+3.1", "公众号文章": None}
OS_FLAT = {"Windows": "Windows", "Linux": "Linux", "早期": "早期系统", "精简版": "精简版",
           "测试版&奇怪系统": "测试版"}
SUB = {  # Pictures / Videos / Music sub-folder -> tags
    "Pictures/永雏塔菲表情包": ["永雏塔菲/表情包"],
    "Pictures/永雏塔菲": ["永雏塔菲/图片"],
    "Pictures/晴小姐和池池": ["晴小姐和池池"],
    "Pictures/证件照": ["证件照"],
    "Pictures/图片素材": ["素材"],
    "Pictures/收藏": ["收藏"],
    "Pictures/iCloud": ["iCloud相册"],
    "Videos/塔菲短视频": ["永雏塔菲/短视频"],
    "Videos/塔菲唱歌喵": ["永雏塔菲/唱歌"],
    "Music/音效": ["音效"],
    "Books": ["电子书"],
}
PLAYLISTS = {"史诗.md": "歌单/史诗", "纯音乐.md": "歌单/纯音乐", "Soviet.md": "歌单/Soviet",
             "广州地铁&佛山地铁&深圳地铁.md": "歌单/地铁", "周杰伦.md": "歌手/周杰伦",
             "陈奕迅.md": "歌手/陈奕迅", "永雏塔菲.md": "永雏塔菲/歌曲"}
EXTRA = {"高等数学(第二版)(上) (黄立宏).pdf": ["课本", "电子书"]}
LINK = re.compile(r"\]\(\.\./ALL/([^)]+)\)")


def mirror(parts):
    out = []
    for p in parts:
        p = SEG.get(p, p)
        if p:
            out.append(p)
    return "/".join(out)


def tags_for(src):
    name = os.path.basename(src)
    out = list(EXTRA.get(name, []))
    if src.startswith(COLLECT):
        return out + ["Collect"]
    rel = src[len(OLD):]
    parts = rel.split("/")[:-1]
    top = parts[0]
    if top in MIRROR:
        out.append(mirror(parts))
        if top == "OS_Images":
            out += [OS_FLAT[SEG.get(p, p)] for p in parts[1:] if SEG.get(p, p) in OS_FLAT]
        return out
    for k in sorted(SUB, key=len, reverse=True):
        if rel.startswith(k + "/"):
            return out + SUB[k]
    return out


def collect_tags():
    data = json.load(open(os.path.join(HERE, "collect-tags.json"), encoding="utf-8"))["files"]
    # "人物/永雏塔菲" -> "永雏塔菲", "主题/地铁/广州地铁" -> "地铁/广州地铁"
    return {n: [t.split("/", 1)[1] if "/" in t else t for t in ts] for n, ts in data.items()}


def main(journal, apply):
    cfg = config.load()
    con = db.connect(cfg["db_path"])
    ids = dict(con.execute("SELECT path, id FROM files"))
    want = collections.defaultdict(set)  # tag -> file ids
    by_name, missing = {}, []
    ctags = collect_tags()
    for line in open(journal, encoding="utf-8"):
        o = json.loads(line)
        if o["op"] == "tree":
            continue
        fid = ids.get(o["dst"])
        if fid is None:
            missing.append(o["dst"])
            continue
        if o["src"].startswith(OLD + "Music/ALL/"):
            by_name[os.path.basename(o["src"])] = fid
        for t in tags_for(o["src"]) + ctags.get(os.path.basename(o["src"]), []):
            want[t].add(fid)
    for md, tag in PLAYLISTS.items():
        text = open(os.path.join(INDEX, md), encoding="utf-8").read()
        names = dict.fromkeys(urllib.parse.unquote(m) for m in LINK.findall(text))
        lost = [n for n in names if n not in by_name]
        want[tag].update(by_name[n] for n in names if n in by_name)
        if lost:
            print(f"  {tag}: {len(lost)} not found, e.g. {lost[:2]}")
    tagged = set().union(*want.values())
    for t in sorted(want):
        print(f"{len(want[t]):5d}  {t}")
    print(f"{len(want)} tags, {len(tagged)} files tagged, {len(ids) - len(tagged)} untagged, "
          f"{len(missing)} journal dst missing")
    if apply:
        n = sum(tags.add(con, sorted(f), [t], "manual") for t, f in want.items())
        con.commit()
        print(f"applied {n} links")


if __name__ == "__main__":
    main(sys.argv[1], "--apply" in sys.argv)
