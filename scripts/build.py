"""Build the JSON corpus from cached HTML and official edition metadata."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re

from bs4 import BeautifulSoup
from bs4.element import NavigableString, Tag


ROOT = Path(__file__).resolve().parents[1]
SUPER_DIGITS = "⁰¹²³⁴⁵⁶⁷⁸⁹"
TO_SUPER = str.maketrans("0123456789-.", SUPER_DIGITS + "⁻·")
FROM_SUPER = str.maketrans(SUPER_DIGITS + "⁻·", "0123456789-.")
SUPER_NUMBER = re.compile(r"^(Статья\s+)?(\d+(?:[.\-]\d+)*)([" + SUPER_DIGITS + "][" + SUPER_DIGITS + "⁻·]*)", re.I)
ARTICLE = re.compile(r"^Статья\s+(\d+(?:[.\-]\d+)*)(?:\s*\.)?(?:\s+(.*))?$", re.I)
NUMBERED = re.compile(r"^(\d+(?:[.\-]\d+)*)([.)])(?:\s|$)")
LETTERED = re.compile(r"^([а-яё])\)(?:\s|$)", re.I)
HEADING = re.compile(r"^(?:раздел|подраздел|глава|подглава|часть|параграф)\s+(?:[IVXLCDM]+|\d|перв|втор|трет|четв)|^§\s*\d|^(?:ОБЩАЯ|ОСОБЕННАЯ) ЧАСТЬ$", re.I)
TITLES = {
    "civil": "Гражданский кодекс Российской Федерации",
    "tax": "Налоговый кодекс Российской Федерации",
}
EXPECTED_END = {
    "civil-1": "453", "civil-2": "1109", "civil-3": "1224", "civil-4": "1541",
    "tax-1": "142.", "tax-2": "432", "criminal": "361", "criminal-procedure": "475",
    "constitution": "137", "water": "69", "central-bank": "99",
    "administrative-offenses": "32.14", "administrative-procedure": "365",
    "air": "137", "arbitration-procedure": "332", "budget": "307",
    "civil-procedure": "446", "family": "170", "forest": "123", "housing": "202",
    "inland-water-transport": "167", "labor": "424", "land": "107",
    "merchant-shipping": "430", "penal-enforcement": "190",
}


def normalize(text):
    return re.sub(r"\s+", " ", text).strip()


def text_of(node):
    if isinstance(node, NavigableString):
        return str(node)
    if node.name == "br":
        return "\n"
    if node.name == "img":
        return node.get("alt", "") or ""
    text = "".join(text_of(child) for child in node.children)
    if node.name == "sup" or {"W9", "WB"}.intersection(node.get("class", [])):
        return text.translate(TO_SUPER)
    return text


def blocks(container):
    for node in container.children:
        if not isinstance(node, Tag):
            continue
        if node.name == "table":
            rows = []
            for row in node.find_all("tr"):
                if row.find_parent("table") is not node:
                    continue
                rows.append([
                    {
                        "text": "\n".join(filter(None, (normalize(text_of(p)) for p in cell.find_all("p")))) or normalize(text_of(cell)),
                        "colspan": int(cell.get("colspan", 1)),
                        "rowspan": int(cell.get("rowspan", 1)),
                    }
                    for cell in row.find_all(["td", "th"], recursive=False)
                ])
            yield {"kind": "table", "rows": rows}, set()
        elif node.name in {"p", "h1", "h2", "h3", "h4", "h5", "h6"}:
            text = normalize(text_of(node))
            if text:
                yield {"kind": "paragraph", "text": text}, set(node.get("class", []))
        elif node.name in {"div", "section", "main", "body", "html", "blockquote"}:
            yield from blocks(node)


def label_text(text):
    def replace(match):
        prefix, base, suffix = match.groups()
        return (prefix or "") + base + "." + suffix.translate(FROM_SUPER)

    return SUPER_NUMBER.sub(replace, text)


def subdivisions(content, *, point_numbers):
    result = {}
    current = None
    for index, block in enumerate(content):
        if block["kind"] != "paragraph":
            continue
        text = block["text"]
        number = NUMBERED.match(label_text(text))
        letter = LETTERED.match(text)
        if number and number[2] == ".":
            if current is not None:
                current["end"] = index
            key = number[1]
            if key in result:
                # A numbered list inside a provision can reuse its provision number.
                current = None
                continue
            current = result[key] = {"start": index, "end": len(content), "points": {}}
        elif current is not None and (letter or (number and number[2] == ")")):
            key = (letter or number)[1].lower()
            points = current["points"]
            if points:
                next(reversed(points.values()))["end"] = index
            points.setdefault(key, {"start": index, "end": len(content)})
    for span in result.values():
        if span["points"]:
            last = next(reversed(span["points"].values()))
            last["end"] = min(last["end"], span["end"])
    return ("points" if point_numbers else "parts"), result


def read_source(cache, slug):
    entry = cache / f"{slug}.source"
    if entry.exists():
        item = json.loads(entry.read_bytes())
        source = item["source"]
        source["effectiveFrom"] = datetime.strptime(source["effectiveFrom"], "%Y%m%d").date().isoformat()
        return item["html"], source
    local = {
        "constitution": ("102027595", "Конституция Российской Федерации"),
        "central-bank": ("102077052", "О Центральном банке Российской Федерации (Банке России)"),
        "banks": ("102010268", "О банках и банковской деятельности"),
        "payment-system": ("102148779", "О национальной платежной системе"),
    }
    nd, title = local[slug]
    html = (cache / f"{slug}.full").read_bytes().decode("cp1251")
    if "var textCompleted = 'True'" not in html:
        raise ValueError(f"{slug}: портал не подтвердил полноту HTML")
    return html, {
        "title": title,
        "url": f"http://pravo.gov.ru/proxy/ips/?doc_itself=&nd={nd}&fulltext=1",
        "retrievedOn": datetime.fromtimestamp((cache / f"{slug}.full").stat().st_mtime).date().isoformat(),
    }


def parse(cache, slug, document_index, *, point_numbers=False):
    html, source = read_source(cache, slug)
    source["htmlSha256"] = hashlib.sha256(html.encode("utf-8")).hexdigest()
    soup = BeautifulSoup(html, "html.parser")
    container = soup.select_one("#text_content") or soup.body
    for node in container.select(".comment, .fixedcomment, .ihintv, .ihint0, .ihint1"):
        if node.parent is not None:
            node.decompose()

    ordered = []
    articles = {}
    active = None
    for block, classes in blocks(container):
        text = block.get("text", "")
        match = ARTICLE.fullmatch(label_text(text))
        if match:
            number, title = match.groups()
            previous = articles.get(number)
            if previous is not None:
                if previous["title"] is not None or not title:
                    raise ValueError(f"{slug}: неоднозначный повтор статьи {number}")
                placeholder = next(
                    block for block in ordered
                    if block["kind"] == "article" and block["number"] == number
                )
                placeholder.update(kind="historicalArticle", article=previous)
            # Some acts print the first paragraph on the same line as the number.
            inline = slug in {"central-bank", "banks", "payment-system"} and not classes.intersection({"H", "T"})
            active = {"source": document_index, "title": None if inline else title, "content": []}
            if inline and title:
                active["content"].append({"kind": "paragraph", "text": title})
            articles[number] = active
            ordered.append({"kind": "article", "number": number})
        elif (HEADING.match(text) and classes.intersection({"C", "T", "H", "Z", "S"})) or "Y" in classes or (
            "I" in classes and text.startswith("Президент Российской Федерации")
        ):
            active = None
            ordered.append({"kind": "heading", "text": text})
        elif active is not None:
            active["content"].append(block)
        else:
            ordered.append(block)

    if not articles or (slug in EXPECTED_END and not any(n == EXPECTED_END[slug] or (EXPECTED_END[slug].endswith(".") and n.startswith(EXPECTED_END[slug])) for n in articles)):
        raise ValueError(f"{slug}: отсутствуют контрольные статьи")
    for article in articles.values():
        field, spans = subdivisions(article["content"], point_numbers=point_numbers)
        article[field] = spans
    return source, ordered, articles


def write_json(relative, data):
    path = ROOT / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    args = parser.parse_args()
    groups = {
        "civil": [f"civil-{part}" for part in range(1, 5)],
        "tax": ["tax-1", "tax-2"],
    }
    for path in sorted(args.cache.glob("*.source")):
        if path.stem not in {part for parts in groups.values() for part in parts}:
            groups[path.stem] = [path.stem]
    groups["constitution"] = ["constitution"]
    groups["central-bank"] = ["central-bank"]
    for slug in ("banks", "payment-system"):
        if (args.cache / f"{slug}.full").exists():
            groups[slug] = [slug]
    catalog = []
    banking = {}
    for slug, items in groups.items():
        document = {"schemaVersion": 1, "id": slug, "title": TITLES.get(slug), "sources": [], "documents": [], "articles": {}}
        for index, item in enumerate(items):
            source, ordered, articles = parse(args.cache, item, index, point_numbers=slug in {"civil", "tax", "family", "budget"})
            overlap = document["articles"].keys() & articles.keys()
            if overlap:
                raise ValueError(f"{slug}: повтор статей {sorted(overlap)}")
            document["sources"].append(source)
            document["documents"].append({"source": index, "blocks": ordered})
            document["articles"].update(articles)
        if document["title"] is None:
            document["title"] = document["sources"][0]["title"].split(" Федеральный закон от ")[0]
        if slug == "constitution":
            path = "constitution/constitution.json"
        elif slug in {"central-bank", "banks", "payment-system"}:
            banking[slug] = document
            continue
        else:
            path = f"codes/{slug}.json"
        write_json(path, document)
        catalog.append({"id": slug, "title": document["title"], "path": path, "articleCount": len(document["articles"])})
        print(path, len(document["articles"]), flush=True)
    path = "collections/banking.json"
    title = "Банк России и банковская деятельность"
    write_json(path, {"schemaVersion": 1, "id": "banking", "title": title, "acts": banking})
    catalog.append({"id": "banking", "title": title, "path": path, "acts": list(banking)})
    write_json("index.json", {"schemaVersion": 1, "entries": sorted(catalog, key=lambda item: item["id"])})


if __name__ == "__main__":
    main()
