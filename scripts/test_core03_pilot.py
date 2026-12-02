"""Check the additive pilot's complete evidence and relationship identity."""
from html import unescape
import gzip
from io import BytesIO
import json
from pathlib import Path
import re
import tempfile
import unittest
from urllib.parse import parse_qs, unquote, urlsplit
from zipfile import ZipFile

from build_bundle import ROOT, digest
from build_core03_pilot import (
    PUBLICATION_DIRECTORY, PUBLICATION_ROUTE, PUBLICATION_SCHEMA, RETAINED_PDF, SOURCE_PDF_PATH, project,
)


class Core03PilotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.candidate = project()
        cls.reader = json.loads(cls.candidate["okf-explorer.json"])
        cls.frozen = json.loads((ROOT / "bundle/okf-bundle.json").read_bytes())
        cls.manifest = json.loads(cls.candidate["manifest.json"])

    def test_all_records_preserve_evidence_metadata(self) -> None:
        expected_routes = {f"records/{route}.md" for route in self.frozen["nodes"]}
        self.assertEqual(set(self.reader["nodes"]), expected_routes)
        self.assertEqual(self.reader["okf_version"], "0.3")
        self.assertEqual(self.frozen["okf_version"], "0.2")
        for source_route, frozen in self.frozen["nodes"].items():
            expected = {name: value for name, value in frozen.items() if name != "body"}
            if expected["status"] == "experimental":
                expected.update(status="draft", **{"x-okf-dwp-status": "experimental"})
            actual = self.reader["nodes"][f"records/{source_route}.md"]["frontmatter"]
            self.assertEqual(actual, expected, source_route)
        self.assertEqual(self.manifest["legacy_status_mappings"],
                         ["records/journey/chapter-navigation.md"])

    def test_typed_assertions_and_markdown_navigation_are_complete(self) -> None:
        expected = [
            {**row, "source": f"records/{row['source']}.md", "target": f"records/{row['target']}.md"}
            for row in self.frozen["relationships"]
        ]
        self.assertEqual(self.reader["relationships"][:len(expected)], expected)
        pairs = {(row["source"], row["target"]) for row in self.reader["edges"]}
        mapped = {(path, target) for path, row in self.reader["nodes"].items()
                  for target in row["markdown_links"].values()}
        self.assertEqual(pairs, mapped)
        self.assertEqual(len(pairs), 971)
        relationships = {(row["source"], row["target"]) for row in self.reader["relationships"]}
        self.assertTrue(pairs <= relationships)

    def test_walkthrough_evidence_and_output_manifest(self) -> None:
        packet = json.loads(self.candidate["evidence.json"])
        page = self.reader["nodes"][packet["source_record"]]
        self.assertEqual(packet["source_excerpt"], page["body"])
        self.assertEqual(packet["source_pdf_sha256"], page["source_sha256"])
        self.assertTrue(packet["source_url"].endswith("#page=35"))
        self.assertIn(packet["assertion"], self.reader["relationships"])
        names = set(self.candidate) - {"manifest.json"}
        self.assertEqual({entry["path"] for entry in self.manifest["files"]}, names)
        for entry in self.manifest["files"]:
            data = self.candidate[entry["path"]]
            self.assertEqual((len(data), digest(data)), (entry["bytes"], entry["sha256"]))

    def test_retained_package_matches_candidate(self) -> None:
        root = ROOT / PUBLICATION_DIRECTORY
        names = {path.name for path in root.iterdir()}
        self.assertEqual(names, {"manifest.json", "okf-explorer.json.gz", "source.zip",
                                 "evidence.json", "walkthrough.html", RETAINED_PDF})
        approval = json.loads((root / "manifest.json").read_bytes())
        self.assertEqual(approval["schema"], PUBLICATION_SCHEMA)
        self.assertEqual(approval["source_commit"], self.manifest["source_commit"])
        self.assertEqual(approval["core_version"], "0.3")
        self.assertEqual(approval["uncompressed_reader_sha256"], digest(self.candidate["okf-explorer.json"]))
        self.assertEqual([row["path"] for row in approval["files"]], sorted(names - {"manifest.json"}))
        for entry in approval["files"]:
            data = (root / entry["path"]).read_bytes()
            self.assertLessEqual(len(data), 4 * 1024 * 1024)
            self.assertEqual((len(data), digest(data)), (entry["bytes"], entry["sha256"]))
        self.assertEqual(gzip.decompress((root / "okf-explorer.json.gz").read_bytes()),
                         self.candidate["okf-explorer.json"])
        with ZipFile(BytesIO((root / "source.zip").read_bytes())) as archive:
            expected = {path.removeprefix("source/"): raw for path, raw in self.candidate.items()
                        if path.startswith("source/")}
            self.assertEqual(archive.namelist(), sorted(expected))
            self.assertEqual({name: archive.read(name) for name in archive.namelist()}, expected)

        packet_raw = (root / "evidence.json").read_bytes()
        packet = json.loads(packet_raw)
        frozen_packet = json.loads(self.candidate["evidence.json"])
        self.assertEqual({key: packet[key] for key in frozen_packet}, frozen_packet)
        self.assertEqual(packet["retained_pdf"], f"{RETAINED_PDF}#page=35")
        self.assertIn("may redirect", packet["publisher_link_note"])
        self.assertEqual((root / RETAINED_PDF).read_bytes(), (ROOT / SOURCE_PDF_PATH).read_bytes())
        self.assertEqual(digest((root / RETAINED_PDF).read_bytes()), packet["source_pdf_sha256"])
        html = unescape((root / "walkthrough.html").read_text())
        links = [urlsplit(href) for href in re.findall(r'href="([^"]+)"', html)]
        reader = [link for link in links if link.path == "/okf-explorer/explore/"]
        self.assertEqual([unquote(link.fragment) for link in reader],
                         [packet["question_record"], packet["source_record"]])
        for link in reader:
            self.assertEqual(parse_qs(link.query),
                             {"bundle": [f"/okf-dwp/{PUBLICATION_ROUTE}/okf-explorer.json.gz"],
                              "view": ["reader"]})
        self.assertIn(packet["source_url"], html)
        self.assertIn(f'href="{packet["retained_pdf"]}"', html)
        self.assertIn('/okf-dwp/NOTICE.html', html)

    def test_unrecognised_frozen_source_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "bundle").mkdir()
            (root / "bundle/checksums.json").write_text("{}\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Frozen pilot checksum catalogue changed"):
                project(root)


if __name__ == "__main__":
    unittest.main()
