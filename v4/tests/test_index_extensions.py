import shutil
import tempfile
from pathlib import Path
import unittest

from test_workspace import runtime


class SearchExtensions(unittest.TestCase):
    def test_regex_scope(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            (root/"Notes").mkdir()
            (root/"Notes"/"One.md").write_text("Invoice 1234")
            (root/"Other.md").write_text("Invoice 1235")
            index=runtime.NoteSearch(root)
            rows=index.search(r"regex:invoice [0-9]{4}",folder="Notes")
            self.assertEqual([row["title"] for row in rows],["One"])
            with self.assertRaises(ValueError):
                index.search("regex:(")

    @unittest.skipUnless(shutil.which("pdftotext") and __import__("importlib.util").util.find_spec("PIL"),"PDF utilities")
    def test_pdf_filename_fallback(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            assets=root/"_assets"
            assets.mkdir()
            Image.new("RGB",(16,16)).save(assets/"picture.pdf")
            rows=runtime.NoteSearch(root).search("picture",file_type="pdf")
            self.assertEqual(rows[0]["attachment"],"picture.pdf")
