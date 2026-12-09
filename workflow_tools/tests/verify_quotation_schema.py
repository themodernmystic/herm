"""Validate a generated quotation against the unmodified OASIS UBL 2.1 runtime schemas."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from lxml import etree

BASE = "https://docs.oasis-open.org/ubl/os-UBL-2.1/xsdrt/"
ROOT = Path(__file__).resolve().parents[2]
HASHES = json.loads(Path(__file__).with_name("ubl21-schema-hashes.json").read_text())
NS = {"cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
      "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"}


def schemas(root, fetch):
    def check(item):
        name, digest = item
        path = root / name
        if fetch:
            with urlopen(BASE + name, timeout=30) as response:
                data = response.read()
        else:
            data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("Unexpected schema digest for " + name)
        if fetch:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(check, HASHES.items()))
    parser = etree.XMLParser(no_network=True, resolve_entities=False)
    return etree.XMLSchema(etree.parse(str(root / "maindoc/UBL-Quotation-2.1.xsd"), parser))


def verify(schema, xml):
    tree = etree.parse(str(xml), etree.XMLParser(no_network=True, resolve_entities=False))
    schema.assertValid(tree)
    total = tree.find("cac:QuotedMonetaryTotal", NS)
    amount = lambda name: Decimal(total.findtext("cbc:" + name, namespaces=NS))
    lines = tree.findall("cac:QuotationLine/cac:LineItem/cbc:LineExtensionAmount", NS)
    assert sum(Decimal(line.text) for line in lines) == amount("TaxExclusiveAmount")
    tax = Decimal(tree.findtext("cac:TaxTotal/cbc:TaxAmount", namespaces=NS))
    assert amount("PayableAmount") == amount("TaxExclusiveAmount") + tax
    tree.getroot().remove(total)
    assert not schema.validate(tree), "The validator accepted a quotation without its required monetary total."


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--schema-dir", type=Path, help="Use these previously downloaded, digest-checked schemas offline.")
    parser.add_argument("--xml", type=Path, help="Validate an existing quotation instead of generating the example.")
    args = parser.parse_args()
    with TemporaryDirectory() as folder:
        work = Path(folder)
        schema = schemas(args.schema_dir or work/"schemas", args.schema_dir is None)
        if args.xml:
            document = args.xml
        else:
            result = json.loads(subprocess.check_output(["node","agent.mjs","--quote","pilot.example.json","--out",str(work/"out")],cwd=ROOT))
            document = Path(result["files"]["customer"])/"quotation.xml"
        verify(schema, document)
    print("Verified the quotation against 14 upstream OASIS schemas, independently reconciled its totals and rejected an incomplete document.")
