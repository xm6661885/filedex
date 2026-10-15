"""One-off: turn the hand-maintained Music/INDEX/*.md playlists into filedex tags.

Artist lists (周杰伦, 陈奕迅, 永雏塔菲) become rules (kept in sync automatically);
curated lists (史诗, 纯音乐, Soviet, 地铁) become manual 歌单/<name> tags on the copied files.
Matching is by file name inside library/Music (the md links point at ../ALL/<name>).

usage: python scripts/migrate/music_index_tags.py /mnt/extdisk/Storage/Music/INDEX [--apply]
"""
import os, re, sys, urllib.parse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from filedex import config, db, tags  # noqa: E402

RULES = [  # artist lists: the INDEX script matched name or any tag value
    {"name": "歌手 周杰伦", "query": "周杰伦", "tags": ["歌手/周杰伦"]},
    {"name": "歌手 陈奕迅", "query": "陈奕迅", "tags": ["歌手/陈奕迅"]},
    {"name": "音乐 永雏塔菲", "query": "永雏塔菲|taffy", "tags": ["人物/永雏塔菲"]},
]
CURATED = {"史诗.md": "歌单/史诗", "纯音乐.md": "歌单/纯音乐", "Soviet.md": "歌单/Soviet",
           "广州地铁&佛山地铁&深圳地铁.md": "歌单/地铁"}
LINK = re.compile(r"\]\(\.\./ALL/([^)]+)\)")


def main(index_dir, apply):
    cfg = config.load()
    music = os.path.join(cfg["library"]["root"], "Music")
    con = db.connect(cfg["db_path"])
    for md, tag in CURATED.items():
        names = [urllib.parse.unquote(m) for m in LINK.findall(open(os.path.join(index_dir, md), encoding="utf-8").read())]
        ids, missing = [], []
        for n in dict.fromkeys(names):
            r = con.execute("SELECT id FROM files WHERE path=?", (os.path.join(music, n),)).fetchone()
            (ids.append(r[0]) if r else missing.append(n))
        print(f"{tag}: {len(ids)} files, {len(missing)} missing {missing[:3]}")
        if apply and ids:
            tags.add(con, ids, [tag], "manual")
    for r in RULES:
        rule = {**r, "filters": {"under": [music], "ext": ["m4a", "mp3", "flac"]}}
        prev = tags.preview_rule(con, rule)
        print(f"rule {r['name']}: {prev['count']} files")
        if apply:
            existing = {x["name"]: x["id"] for x in tags.rules_list(con)}
            tags.save_rule(con, {**rule, "id": existing.get(r["name"])})
    if apply:
        con.commit()
        print(tags.run_rules(con))
    con.close()


if __name__ == "__main__":
    main(sys.argv[1], "--apply" in sys.argv)
