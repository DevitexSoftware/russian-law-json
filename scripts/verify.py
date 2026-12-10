"""Verify the checked-in JSON files and their lookup indexes."""
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load(path):
    return json.loads((ROOT / path).read_bytes())


def verify_act(act):
    refs = [
        block["number"]
        for document in act["documents"]
        for block in document["blocks"]
        if block["kind"] == "article"
    ]
    assert len(refs) == len(act["articles"]) and set(refs) == act["articles"].keys(), act["id"]
    for number, article in act["articles"].items():
        context = (act["id"], number)
        assert 0 <= article["source"] < len(act["sources"]), context
        for ranges in (article.get("parts", {}), article.get("points", {})):
            for span in ranges.values():
                assert 0 <= span["start"] < span["end"] <= len(article["content"]), context
                for point in span["points"].values():
                    assert span["start"] <= point["start"] < point["end"] <= span["end"], context


def main():
    entries = load("index.json")["entries"]
    files = {entry["path"] for entry in entries}
    assert len(files) == len(entries)
    assert sum(path.startswith("codes/") for path in files) == 20
    for entry in entries:
        data = load(entry["path"])
        assert data["id"] == entry["id"]
        if "acts" in data:
            assert list(data["acts"]) == entry["acts"]
            for act in data["acts"].values():
                verify_act(act)
        else:
            assert len(data["articles"]) == entry["articleCount"]
            verify_act(data)

    criminal = load("codes/criminal.json")["articles"]
    assert {"1", "104.1", "105", "222", "361"} <= criminal.keys()
    assert "2" in criminal["105"]["parts"]
    assert len(load("codes/civil.json")["sources"]) == 4
    tax = load("codes/tax.json")
    assert len(tax["sources"]) == 2
    assert {"105.16-1", "333.32.3", "432"} <= tax["articles"].keys()
    assert len(load("constitution/constitution.json")["articles"]) == 142
    print(f"Проверено файлов: {len(entries)}")


if __name__ == "__main__":
    main()
