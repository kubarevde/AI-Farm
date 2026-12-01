from io import BytesIO
from unittest import TestCase
from zipfile import ZipFile

from academy.management import Problem
from academy.stream_documents import inventory
from dynamic_load import benchmark


class StreamsTests(TestCase):
    def test_inventory_180_files_and_large_docx_worker(self):
        data=benchmark()
        self.assertEqual(data["members"],180)
        self.assertGreater(data["docx_bytes"],2*1024**2)
        self.assertGreater(data["zip_bytes"],3*1024**2)

    def test_inventory_rejects_bad_member_and_oversize_directory(self):
        for names in (["../escape"],[f"f{i}" for i in range(257)]):
            buf=BytesIO()
            with ZipFile(buf,"w") as archive:
                for name in names:
                    archive.writestr(name,b"data")
            with self.assertRaises(Problem):
                inventory(buf,len(buf.getvalue()))
