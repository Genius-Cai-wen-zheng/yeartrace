"""Real file parsing, with only synthetic source files built using the standard library."""

from __future__ import annotations

import importlib.util
import inspect
import json
import os
import subprocess
import sys
import tempfile
import tracemalloc
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest.mock import patch

from yeartrace import db, files


def pdf(*, pages=1, blank=False):
    stream = b"" if blank else b"BT /F1 12 Tf 10 120 Td (AB) Tj ET"
    cmap = b"""begincmap
/CMapName /YearTrace def
/CMapType 2 def
1 begincodespacerange
<00> <FF>
endcodespacerange
2 beginbfchar
<41> <5E74>
<42> <8FF9>
endbfchar
endcmap"""

    def block(content):
        return b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content)

    refs = b" ".join(b"%d 0 R" % (i + 6) for i in range(pages))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [%s] /Count %d >>" % (refs, pages),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /ToUnicode 5 0 R >>",
        block(stream),
        block(cmap),
    ] + [
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R "
            b"/Resources << /Font << /F1 3 0 R >> >> >>"
        )
    ] * pages
    output = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, item in enumerate(objects, 1):
        offsets.append(len(output))
        output.extend(b"%d 0 obj\n%s\nendobj\n" % (i, item))
    offset = len(output)
    output.extend(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for n in offsets:
        output.extend(b"%010d 00000 n \n" % n)
    output.extend(
        b"trailer\n<< /Root 1 0 R /Size %d >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, offset)
    )
    return bytes(output)


def _quota_probe():
    """Run in a throwaway process because pdf_worker lowers process limits."""
    import ctypes as ct
    import json
    import os
    import sys
    from pathlib import Path
    from unittest.mock import patch

    from yeartrace.files import pdf_worker

    result = {}
    if os.name == "nt":
        k = ct.WinDLL("kernel32.dll", use_last_error=True)
        real = ct.WinDLL
        result["wine"] = hasattr(real("ntdll.dll"), "wine_get_version")

        class InspectKernel:
            def __getattr__(self, name):
                return getattr(k, name)

            def SetInformationJobObject(self, job, info, buf, length):
                ok = k.SetInformationJobObject(job, info, buf, length)
                result["requested"] = [
                    ct.c_uint32.from_buffer(buf, 16).value,
                    ct.c_uint64.from_buffer(buf, 112).value,
                ]
                actual = ct.create_string_buffer(144)
                if k.QueryInformationJobObject(job, 9, actual, len(actual), None):
                    result["readback"] = [
                        ct.c_uint32.from_buffer(actual, 16).value,
                        ct.c_uint64.from_buffer(actual, 112).value,
                    ]
                return ok

        def inspect_kernel(name, *args, **kwargs):
            if name.lower() in ("kernel32", "kernel32.dll"):
                return InspectKernel()
            return real(name, *args, **kwargs)

        with patch.object(ct, "WinDLL", side_effect=inspect_kernel):
            result["text"], result["note"] = pdf_worker(Path(sys.argv[1]))
        in_job = ct.c_int()
        result["attached"] = bool(
            k.IsProcessInJob(ct.c_void_p(-1), None, ct.byref(in_job)) and in_job.value
        )
    else:
        import resource

        result["text"], result["note"] = pdf_worker(Path(sys.argv[1]))
        result["limit"] = resource.getrlimit(resource.RLIMIT_AS)[0]
    print(json.dumps(result))


class SyntheticOfficeTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temporary).resolve() / "年迹 办公材料"
        self.root.mkdir()
        self.home = self.root.parent / "私有索引"

    def archive(self, name, items):
        path = self.root / name
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as package:
            for key, value in items:
                package.writestr(key, value)
        return path

    def write(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return path

    def test_word_body_headers_footnotes_and_macro_parts(self):
        def paragraph(text):
            return (
                f'<w:document xmlns:w="urn:word"><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:document>'
            )

        for suffix in ("docx", "docm"):
            with self.subTest(suffix=suffix):
                path = self.archive(
                    "运营报告." + suffix,
                    [
                        ("word/document.xml", paragraph("已归档 &amp; 待验收")),
                        ("word/header1.xml", paragraph("年度工作")),
                        ("word/footer2.xml", paragraph("第二页")),
                        ("word/footnotes.xml", paragraph("合成脚注")),
                        ("word/vbaProject.bin", "不解析宏"),
                        ("word/_rels/document.xml.rels", "不访问外链"),
                        ("../outside.xml", "禁止展开到磁盘"),
                    ],
                )
                body, note = files.extract(path)
                self.assertFalse(note)
                for item in ("已归档 & 待验收", "年度工作", "第二页", "合成脚注"):
                    self.assertIn(item, body)
                self.assertNotIn("不解析宏", body)
                self.assertNotIn("不访问外链", body)
                self.assertFalse((self.root.parent / "outside.xml").exists())

    def test_powerpoint_slide_order_and_speaker_notes(self):
        def slide(text):
            return f'<p:sld xmlns:p="urn:p" xmlns:a="urn:a"><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:sld>'

        for suffix in ("pptx", "pptm"):
            with self.subTest(suffix=suffix):
                path = self.archive(
                    "进度." + suffix,
                    [
                        ("ppt/slides/slide10.xml", slide("十月")),
                        ("ppt/slides/slide2.xml", slide("二月")),
                        ("ppt/slides/slide1.xml", slide("一月")),
                        ("ppt/notesSlides/notesSlide2.xml", slide("演讲者备注")),
                    ],
                )
                text, note = files.extract(path)
                self.assertFalse(note)
                self.assertLess(text.index("一月"), text.index("二月"))
                self.assertLess(text.index("二月"), text.index("十月"))
                self.assertIn("演讲者备注", text)

    def test_spreadsheet_shared_inline_and_cached_value(self):
        strings = "<sst><si><r><t>项目</t></r><r><t>材料</t></r></si></sst>"
        sheet = (
            "<worksheet><sheetData><row>"
            '<c t="s"><v>0</v></c><c t="inlineStr"><is><t>内联</t></is></c>'
            "<c><f>SUM(B1:B3)</f><v>42</v></c>"
            "</row></sheetData></worksheet>"
        )
        for suffix in ("xlsx", "xlsm"):
            with self.subTest(suffix=suffix):
                path = self.archive(
                    "预算." + suffix,
                    [
                        ("xl/worksheets/sheet1.xml", sheet),
                        ("xl/sharedStrings.xml", strings),
                    ],
                )
                text, _ = files.extract(path)
                self.assertIn("项目材料 | 内联 | 42", text)
                self.assertNotIn("SUM", text)

    def test_opendocument_formats(self):
        doc = (
            '<office:document-content xmlns:office="urn:o" xmlns:text="urn:t">'
            "<text:h>项目概览</text:h><text:p>已提交<text:span>验收材料</text:span></text:p>"
            "</office:document-content>"
        )
        for suffix in ("odt", "ods", "odp"):
            with self.subTest(suffix=suffix):
                path = self.archive("季度." + suffix, [("content.xml", doc)])
                self.assertEqual(files.extract(path), ("项目概览\n已提交验收材料", ""))

    def test_legacy_and_damaged_office_documents_are_marked_as_incomplete(self):
        for suffix in ("doc", "xls", "ppt", "rtf", "wps", "et", "dps", "docx", "xlsm", "odp"):
            with self.subTest(suffix=suffix):
                text, note = files.extract(self.write("旧材料." + suffix, b"not a document"))
                self.assertEqual(text, "")
                self.assertTrue(note)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            bad = [
                [("word/document.xml", "<document>")],
                [("word/document.xml", "<doc/>"), ("word/document.xml", "<doc/>")],
                [("xl/worksheets/sheet1.xml", '<sheet><row><c t="s"><v>999</v></c></row></sheet>')],
                [("word/vbaProject.bin", "opaque")],
                [("word/document.xml", "<!DOCTYPE r><r><p><t>ignored</t></p></r>".encode("utf-16"))],
            ]
            for index, entries in enumerate(bad):
                with self.subTest(index=index):
                    text, note = files.extract(self.archive(f"坏文件{index}.docx", entries))
                    self.assertEqual(text, "")
                    self.assertTrue(note)

    def test_oversized_xml_is_skipped_before_decompression(self):
        path = self.root / "体积超限.docx"
        with (
            zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive,
            archive.open("word/document.xml", "w") as xml,
        ):
            for _ in range(129):
                xml.write(b"x" * 65536)
        with patch.object(zipfile.ZipFile, "read", side_effect=AssertionError("unexpected read")):
            text, note = files.extract(path)
        self.assertEqual(text, "")
        self.assertTrue(note)

    def test_bounded_spreadsheet_row_and_text_read(self):
        # 1,200 references to a 4K character string should stop once the text cap is reached.
        sheet = "<worksheet><row>" + '<c t="s"><v>0</v></c>' * 1200 + "</row></worksheet>"
        text = "材" * 4096
        path = self.archive(
            "多次引用.xlsx",
            [
                ("xl/worksheets/sheet1.xml", sheet),
                ("xl/sharedStrings.xml", f"<sst><si><t>{text}</t></si></sst>"),
            ],
        )
        large = self.root / "大文件.txt"
        with large.open("wb") as output:
            for _ in range(128):
                output.write(b"a" * 65536)
        for document in (path, large):
            with self.subTest(document=document.name):
                tracing = tracemalloc.is_tracing()
                if not tracing:
                    tracemalloc.start()
                try:
                    baseline = tracemalloc.get_traced_memory()[0]
                    tracemalloc.reset_peak()
                    body, note = files.extract(document)
                    peak = tracemalloc.get_traced_memory()[1] - baseline
                finally:
                    if not tracing:
                        tracemalloc.stop()
                self.assertEqual(len(body), files.LIMIT)
                self.assertIn("截断", note)
                self.assertLess(peak, 6 * 1024**2)

    def test_text_encodings_and_unreadable_content(self):
        text = "验收,2025年12月\r\n合成数据"
        for suffix, encoding in (("md", "utf-8-sig"), ("csv", "gb18030"), ("txt", "utf-16")):
            with self.subTest(suffix=suffix):
                path = self.write("说明." + suffix, text.encode(encoding))
                self.assertEqual(files.extract(path), (text, ""))
        document = self.write("非文本.txt", b"before\x00after")
        body, note = files.extract(document)
        self.assertFalse(body)
        self.assertTrue(note)

    def test_time_range_incremental_identity_duplicate_content_and_version_family(self):
        path = self.write("交付清单-v1.md", "合成资料".encode())
        other = self.write("交付清单-v2.md", path.read_bytes())
        config = {"all_dates": True, "project": "示例工程"}
        with db.connect(self.home) as connection:
            row, note = files.file_row(connection, path, config)
            self.assertFalse(note)
            self.assertEqual(row["title"], path.name)
            first = json.loads(row["meta"])
            self.assertEqual(first["modified"], row["stamp"])
            self.assertEqual(first["size"], path.stat().st_size)
            if os.name == "nt":
                self.assertTrue(first["created"])
            db.save_evidence(connection, row)
            with patch.object(files, "extract", side_effect=AssertionError("unexpected re-parse")):
                self.assertEqual(files.file_row(connection, path, config), (None, "未变化"))
                second, _ = files.file_row(connection, other, config)
            self.assertEqual(second["sha"], row["sha"])
            self.assertEqual(second["body"], row["body"])
            self.assertEqual(json.loads(second["meta"])["family"], first["family"])
            before_work = {"start": "2001-01-01", "end": "2001-01-31", "project": ""}
            self.assertIsNone(files.file_row(connection, path, before_work)[0])
            self.assertEqual(connection.execute("SELECT count(*) FROM facts").fetchone()[0], 0)

    def test_file_length_change_during_index_requires_a_retry(self):
        path = self.write("计划.md", b"one")

        def mutate(document):
            document.write_bytes(b"two items")
            return "unknown", ""

        with (
            db.connect(self.home) as connection,
            patch.object(files, "extract", side_effect=mutate),
            self.assertRaisesRegex(ValueError, "变更"),
        ):
            files.file_row(connection, path, {"all_dates": True, "project": ""})

    def test_oversized_or_failed_pdf_keeps_a_warning(self):
        path = self.write("过大.pdf", b"")
        with path.open("wb") as stream:
            stream.truncate(files.MAX_PDF + 1)
        with patch.object(files.subprocess, "run") as worker:
            body, note = files.extract(path)
            worker.assert_not_called()
        self.assertFalse(body)
        self.assertTrue(note)
        path.write_bytes(b"not a PDF")
        body, note = files.extract(path)
        self.assertFalse(body)
        self.assertTrue(note)
        with patch.object(files.subprocess, "run", side_effect=subprocess.TimeoutExpired("pdf", 25)):
            body, note = files.extract(path)
            self.assertFalse(body)
            self.assertTrue(note)

    @unittest.skipUnless(importlib.util.find_spec("pypdf"), "requires the pinned PDF dependency")
    def test_pdf_chinese_text_scan_and_page_cap(self):
        path = self.write("中文 会议报告.pdf", pdf())
        body, note = files.extract(path)
        self.assertEqual(body.strip(), "年迹")
        self.assertFalse(note)
        path.write_bytes(pdf(blank=True))
        body, note = files.extract(path)
        self.assertFalse(body.strip())
        self.assertIn("OCR", note)
        path.write_bytes(pdf(pages=121))
        body, note = files.extract(path)
        self.assertEqual(body.count("年迹"), 120)
        self.assertIn("截断", note)

    @unittest.skipUnless(importlib.util.find_spec("pypdf"), "requires the pinned PDF dependency")
    def test_pdf_worker_applies_resource_limit_in_disposable_process(self):
        path = self.write("有界解析.pdf", pdf())
        code = inspect.getsource(_quota_probe) + "\n_quota_probe()"
        process = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-c", code, str(path)],
            cwd=Path(files.__file__).resolve().parents[1],
            capture_output=True,
            check=False,
            timeout=45,
        )
        self.assertEqual(process.returncode, 0, process.stderr.decode("utf-8", "replace"))
        info = json.loads(process.stdout)
        self.assertEqual(info["text"].strip(), "年迹")
        if os.name == "nt":
            self.assertTrue(info["attached"])
            self.assertEqual(info["requested"], [0x100, 512 * 1024**2])
            if not info["wine"]:
                # Wine 10 accepts the limit but currently reports zero on readback.
                self.assertEqual(info["readback"][1], 512 * 1024**2)
                self.assertTrue(info["readback"][0] & 0x100)
        else:
            self.assertLessEqual(info["limit"], 512 * 1024**2)
            self.assertGreater(info["limit"], 0)


if __name__ == "__main__":
    unittest.main()
