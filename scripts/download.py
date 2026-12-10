"""Re-download the editions recorded in the checked-in JSON catalogue."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
from urllib.parse import urlencode


ROOT = Path(__file__).resolve().parents[1]
EDITION_API = "http://actual.pravo.gov.ru:8000/api/ebpi/redtext"


def get(url):
    return subprocess.check_output(["curl", "-4fsSL", "--retry", "2", "--max-time", "50", url])


def sources():
    index = json.loads((ROOT / "index.json").read_bytes())
    for entry in index["entries"]:
        data = json.loads((ROOT / entry["path"]).read_bytes())
        for act in data.get("acts", {data["id"]: data}).values():
            metadata = act["sources"]
            for number, source in enumerate(metadata, start=1):
                slug = act["id"] if len(metadata) == 1 else f"{act['id']}-{number}"
                yield slug, source


def download(cache, item):
    slug, metadata = item
    if "revisionId" in metadata:
        query = urlencode({"bpa": "ebpi", "t": metadata["revisionId"], "ttl": 1})
        html = json.loads(get(f"{EDITION_API}?{query}"))["redtext"]
        raw = html.encode("utf-8")
        source = dict(metadata, effectiveFrom=metadata["effectiveFrom"].replace("-", ""))
        path = cache / f"{slug}.source"
        output = json.dumps({"source": source, "html": html}, ensure_ascii=False).encode("utf-8")
    else:
        output = get(metadata["url"])
        raw = output.decode("cp1251").encode("utf-8")
        path = cache / f"{slug}.full"
    if hashlib.sha256(raw).hexdigest() != metadata["htmlSha256"]:
        raise ValueError(f"{slug}: HTML на портале отличается от сохранённой редакции")
    path.write_bytes(output)
    if "revisionId" not in metadata:
        timestamp = datetime.fromisoformat(metadata["retrievedOn"]).timestamp()
        os.utime(path, (timestamp, timestamp))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(lambda item: download(args.cache, item), sources()))


if __name__ == "__main__":
    main()
