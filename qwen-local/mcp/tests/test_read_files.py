"""Tests for the ``qwen_read_files`` tool.

The model is the in-process ``FakeOpenAI`` (or a closed port, for "model
down"). Every test points ``QWEN_LOCAL_RUNS`` at a ``.qwen-local`` folder in a
temporary directory, and its files live there too, outside the current
folder, so nothing is written into the repository.

Run with::

    cd qwen-local/mcp && python3 -m unittest discover -s tests -p 'test_*.py'
"""

import json
import os
import re
import socket
import tempfile
import threading
import unittest
from unittest import mock

import digest
import files
import server
from fake_openai import FakeOpenAI

ANSWER = "L2: alpha is the answer."

DESCRIPTION = (
    "Have a local model read local files, folders or globs (text, Markdown, LaTeX, logs, PDF, "
    "docx/odt/epub/html/rst, .gz/.xz/.bz2) and return only what the instruction asks — extract "
    "specific points, answer a question, summarize selected sections — without loading the "
    "content into your context. Do not Read a long document before delegating. With "
    "output_path the result is written to a file; mode 'transformar' rewrites the material "
    "piece by piece (e.g. translation), and a folder input maps to one output file per input. "
    "To ask a follow-up about an earlier qwen-local result, pass its log from .qwen-local/out. "
    "Sensitive paths (~/.ssh, .env, keys) are refused."
)


def _reply(content, finish_reason="stop"):
    return {
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": finish_reason,
            }
        ],
        "timings": {},
    }


def _upper(request):
    """A transform reply: the request's text, upper-cased."""
    user = request["messages"][-1]["content"]
    text = user.split("\n\nText", 1)[1].split(":\n", 1)[1]
    return _reply(text.upper())


def _closed_port():
    """Bind then release a port, returning a number nothing is listening on."""
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


_PAIR = re.compile(r'(\S+?)=("(?:[^"\\]|\\.)*"|\S*)')


def _header(result):
    """The ``key=value`` pairs of a result's first line (quoted values decoded)."""
    first = result.split("\n", 1)[0]
    assert first.startswith("[qwen-local] "), first
    return {
        key: json.loads(value) if value.startswith('"') else value
        for key, value in _PAIR.findall(first[len("[qwen-local] "):])
    }


def _body(result):
    return result.split("\n\n", 1)[1]


def _call(arguments):
    """Call ``qwen_read_files`` through the JSON-RPC dispatcher; return the ``result``."""
    request = {
        "jsonrpc": "2.0",
        "id": 7,
        "method": "tools/call",
        "params": {"name": "qwen_read_files", "arguments": arguments},
    }
    return server.dispatch(request)["result"]


class ReadFilesTestBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.docs = os.path.join(self.root, "docs")
        os.mkdir(self.docs)
        self.out = os.path.join(self.root, "out")
        self.runs = os.path.join(self.root, ".qwen-local")
        environ = mock.patch.dict(os.environ, {
            "QWEN_LOCAL_RUNS": self.runs,
            "QWEN_LOCAL_URL": "http://127.0.0.1:{}".format(_closed_port()),
        })
        environ.start()
        self.addCleanup(environ.stop)
        os.environ.pop("QWEN_LOCAL_MAX_PARTS", None)

    def fake(self, **kwargs):
        """Start a ``FakeOpenAI`` for this test and point ``QWEN_LOCAL_URL`` at it."""
        fake = FakeOpenAI(**kwargs).start()
        self.addCleanup(fake.stop)
        os.environ["QWEN_LOCAL_URL"] = fake.base_url
        return fake

    def write(self, rel, data):
        """Write ``data`` (text or bytes) under the temp root, creating folders; return the path."""
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if isinstance(data, bytes):
            with open(path, "wb") as handle:
                handle.write(data)
        else:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(data)
        return path

    def read(self, path):
        with open(path, encoding="utf-8") as handle:
            return handle.read()

    def records(self):
        with open(os.path.join(self.runs, "runs.jsonl"), encoding="utf-8") as handle:
            return [json.loads(line) for line in handle]

    def two_docs(self):
        """``docs/a.md`` and ``docs/sub/b.md``; return their paths."""
        return self.write("docs/a.md", "alpha\n"), self.write("docs/sub/b.md", "beta\n")

    def transform(self, paths=None, output_path=None, **kwargs):
        return server.qwen_read_files(
            [self.docs] if paths is None else paths, "upper-case it", mode="transformar",
            output_path=self.out if output_path is None else output_path, **kwargs
        )


class ConsolidateTest(ReadFilesTestBase):
    def test_consolidate_answer_and_log(self):
        fake = self.fake(chat_response=_reply(ANSWER))
        a, b = self.two_docs()
        image = self.write("docs/img.png", b"\x89PNG\x00\x00")
        result = server.qwen_read_files([self.docs], "what is alpha?")
        header = _header(result)
        self.assertEqual((header["source"], header["parts"], header["files"]),
                         ("local-model", "1", "2"))
        self.assertEqual(result.split("\n")[1], server.VERIFY_LINE)
        body = _body(result)
        self.assertTrue(body.startswith(ANSWER), body)
        self.assertIn("- binary: 1 file: {}".format(image), body)  # skipped files are always listed
        log = self.read(header["log"])
        self.assertTrue(header["log"].startswith(os.path.join(self.runs, "out")))
        self.assertIn("===== {} =====\nalpha\n".format(a), log)
        self.assertIn("===== {} =====\nbeta\n".format(b), log)
        self.assertEqual(header["chars"], str(len(log)))
        (request,) = fake.requests
        user = request[1]["messages"][-1]["content"]
        self.assertIn("L1: ===== {} =====".format(a), user)
        self.assertIn("what is alpha?", user)
        (entry,) = self.records()
        self.assertEqual(entry["tool"], "qwen_read_files")
        self.assertEqual((entry["paths"], entry["mode"], entry["source"], entry["parts"]),
                         ([self.docs], "consolidar", "local-model", 1))
        self.assertEqual((entry["log"], entry["output_path"], entry["written"]),
                         (header["log"], None, []))

    def test_offline_lists_files_without_content(self):
        a = self.write("docs/a.md", "CONTENT_MARKER\n" * 3)
        result = server.qwen_read_files([self.docs], "anything?")
        header = _header(result)
        self.assertEqual((header["source"], header["note"]), ("none", "local-model-unavailable"))
        self.assertIn("{}: 3 lines, 45 characters".format(a), result)
        self.assertIn("normally", result)
        self.assertNotIn("CONTENT_MARKER", result)
        self.assertNotIn(server.VERIFY_LINE, result)
        self.assertEqual(self.records()[-1]["source"], "none")

    def test_many_skipped_files_grouped_by_reason(self):
        self.fake(chat_response=_reply(ANSWER))
        build = os.path.join(self.docs, "build")
        os.mkdir(build)
        for i in range(2000):
            with open(os.path.join(build, "f{:04d}.o".format(i)), "wb") as handle:
                handle.write(b"\x7fELF\x00\x00")
        a = self.write("docs/a.md", "alpha\n")
        env = self.write("docs/.env", "TOKEN=1\n")
        result = server.qwen_read_files([self.docs], "what is alpha?")
        self.assertLess(len(result), 2000)
        header, body = _header(result), _body(result)
        self.assertEqual((header["source"], header["files"]), ("local-model", "1"))
        self.assertTrue(body.startswith(ANSWER), body)
        self.assertIn("Not read (2001 files)", body)
        self.assertIn("- binary: 2000 files, e.g. ", body)
        self.assertIn("- sensitive: 1 file: {}".format(env), body)
        shown = re.findall(re.escape(build) + r"/f\d{4}\.o", body)
        self.assertEqual(len(shown), 9)  # ten examples overall, one of them the .env
        runs_jsonl = os.path.join(self.runs, "runs.jsonl")
        self.assertIn(runs_jsonl, body)
        entry = self.records()[-1]
        self.assertEqual(len(entry["skipped"]), 2001)
        self.assertIn([env, "sensitive"], entry["skipped"])
        self.assertIn([os.path.join(build, "f1999.o"), "binary"], entry["skipped"])
        self.assertEqual(entry["files"], [a])

    def test_few_skipped_files_all_shown(self):
        self.fake(chat_response=_reply(ANSWER))
        self.write("docs/a.md", "alpha\n")
        images = [self.write("docs/img{}.png".format(i), b"\x89PNG\x00") for i in range(3)]
        body = _body(server.qwen_read_files([self.docs], "x"))
        self.assertIn("Not read (3 files):\n- binary: 3 files: {}".format(", ".join(images)), body)
        self.assertNotIn("runs.jsonl", body)  # nothing left out: no pointer to the full list

    def test_offline_listing_capped(self):
        paths = [self.write("docs/f{:02d}.md".format(i), "x\n") for i in range(60)]
        result = server.qwen_read_files([self.docs], "x")
        self.assertEqual(_header(result)["note"], "local-model-unavailable")
        body = _body(result)
        self.assertEqual(body.count(": 1 lines, 2 characters"), 50)
        self.assertIn(paths[49], body)
        self.assertNotIn(paths[50], body)
        self.assertIn("and 10 more", body)
        self.assertIn(os.path.join(self.runs, "runs.jsonl"), body)
        self.assertEqual(self.records()[-1]["files"], paths)

    def test_output_path_consolidar_writes_file(self):
        answer = "".join("{:04d} ".format(i) for i in range(400))  # 2000 characters
        fake = self.fake(chat_response=_reply(answer))
        a = self.write("docs/a.md", "alpha\n")
        target = os.path.join(self.out, "summary.md")
        result = server.qwen_read_files([a], "summarize", output_path=target)
        self.assertEqual(self.read(target), answer)
        header = _header(result)
        self.assertEqual((header["source"], header["written"]), ("local-model", target))
        self.assertIn(answer[:200], result)
        self.assertNotIn(answer[:301], result)
        self.assertLess(len(_body(result)), 700)
        self.assertEqual(fake.requests[0][1]["max_tokens"], digest.LONG_OUTPUT_MAX_TOKENS)
        entry = self.records()[-1]
        self.assertEqual((entry["output_path"], entry["written"]), (target, [target]))

    def test_empty_reply_lists_files_and_keeps_plugin(self):
        self.fake(chat_response=_reply("", "length"))
        a = self.write("docs/a.md", "CONTENT_MARKER\n")
        target = os.path.join(self.out, "summary.md")
        result = server.qwen_read_files([a], "summarize", think=True, output_path=target)
        header, body = _header(result), _body(result)
        self.assertEqual((header["source"], header["note"]), ("none", "local-model-empty-reply"))
        self.assertIn("{}: 1 lines, 15 characters".format(a), body)
        self.assertIn("still available", body)
        self.assertIn("think=false", body)
        self.assertIn("Nothing was written to {}".format(target), body)
        self.assertNotIn("continue without qwen-local", body)
        self.assertNotIn("CONTENT_MARKER", body)
        self.assertFalse(os.path.exists(target))

    def test_output_path_model_down_writes_nothing(self):
        a = self.write("docs/a.md", "alpha\n")
        target = os.path.join(self.out, "summary.md")
        result = server.qwen_read_files([a], "summarize", output_path=target)
        self.assertEqual(_header(result)["note"], "local-model-unavailable")
        self.assertIn("Nothing was written to {}".format(target), result)
        self.assertFalse(os.path.exists(target))

    def test_consolidar_too_large(self):
        fake = self.fake(chat_response=_reply(ANSWER))
        os.environ["QWEN_LOCAL_MAX_PARTS"] = "1"
        self.write("docs/big.md", ("a" * 79 + "\n") * 4000)  # ~91K tokens: two parts
        result = server.qwen_read_files([self.docs], "summarize")
        header = _header(result)
        self.assertEqual((header["source"], header["note"]), ("none", "too-large"))
        body = _body(result)
        self.assertIn(header["log"], body)
        self.assertIn("fewer files", body)
        self.assertIn("2 parts", body)
        self.assertEqual(fake.requests, [])
        self.assertEqual(self.records()[-1]["source"], "none")

    def test_huge_file_refused_without_reading_it(self):
        fake = self.fake(chat_response=_reply(ANSWER), tokens_per_char=0.3)
        self.write("docs/a.md", "alpha\n")
        big = self.write("docs/big.log", "text line\n" * 1000)
        os.truncate(big, 97_000_000)  # sparse: takes no disk space
        for mode, output in (("consolidar", None), ("transformar", self.out)):
            with self.subTest(mode=mode), \
                    mock.patch.object(files, "convert", wraps=files.convert) as convert:
                result = server.qwen_read_files([self.docs], "x", mode=mode, output_path=output)
                convert.assert_not_called()
                header, body = _header(result), _body(result)
                self.assertEqual((header["source"], header["note"]), ("none", "too-large"))
                self.assertNotIn("log", header)
                self.assertIn("97,000,006 bytes", body)
                self.assertIn("2,560,000 characters", body)
                self.assertEqual(self.records()[-1]["note"], "too-large")
        self.assertEqual(fake.requests, [])
        self.assertEqual(fake.tokenize_requests, [])
        self.assertEqual(os.listdir(os.path.join(self.runs, "out")), [])  # no log copy
        self.assertFalse(os.path.exists(self.out))

    def test_cancel_while_loading_stops_before_the_next_file(self):
        fake = self.fake(chat_response=_reply(ANSWER))
        self.two_docs()
        cancel = threading.Event()
        real_convert = files.convert

        def convert_then_cancel(path, **kwargs):
            cancel.set()
            return real_convert(path, **kwargs)

        with mock.patch.object(files, "convert", side_effect=convert_then_cancel) as convert:
            result = server.qwen_read_files([self.docs], "x", cancel=cancel)
        self.assertEqual(convert.call_count, 1)
        self.assertEqual((_header(result)["source"], _header(result)["note"]),
                         ("none", "cancelled"))
        self.assertEqual(fake.requests, [])
        self.assertEqual(self.records()[-1]["note"], "cancelled")

    @unittest.skipIf(os.geteuid() == 0, "root may write to any folder")
    def test_write_failure_returns_answer_inline(self):
        folder = os.path.join(self.root, "reports")
        os.mkdir(folder)
        self.addCleanup(os.chmod, folder, 0o755)

        def lock_then_answer(request):  # the folder was writable when checked
            os.chmod(folder, 0o555)
            return _reply(ANSWER)

        self.fake(chat_response=lock_then_answer)
        a = self.write("docs/a.md", "alpha\n")
        target = os.path.join(folder, "out.md")
        result = server.qwen_read_files([a], "x", output_path=target)
        header = _header(result)
        self.assertEqual(header["source"], "local-model")
        self.assertTrue(header["note"].startswith("write-failed: "), header["note"])
        self.assertNotIn("written", header)
        self.assertEqual(_body(result), ANSWER)
        self.assertFalse(os.path.exists(target))
        entry = self.records()[-1]
        self.assertEqual((entry["source"], entry["written"]), ("local-model", []))

    def test_followup_on_previous_log(self):
        fake = self.fake(chat_response=_reply(ANSWER))
        a = self.write("docs/a.md", "alpha\n")
        log = _header(server.qwen_read_files([a], "first question"))["log"]
        self.assertTrue(log.startswith(os.path.join(self.runs, "out") + os.sep))
        result = server.qwen_read_files([log], "second question")
        self.assertEqual(_header(result)["source"], "local-model")
        user = fake.requests[-1][1]["messages"][-1]["content"]
        self.assertIn("===== {} =====".format(log), user)
        self.assertIn("===== {} =====".format(a), user)
        self.assertIn("alpha", user)

    def test_all_files_skipped_no_model_call(self):
        fake = self.fake(chat_response=_reply(ANSWER))
        empty_bin = os.path.join(self.root, "bin")
        os.mkdir(empty_bin)
        os.environ["PATH"] = empty_bin  # no pdftotext; mock.patch.dict restores PATH
        image = self.write("docs/img.png", b"\x89PNG\x00\x00")
        pdf = self.write("docs/doc.pdf", b"%PDF-1.4 fake")
        result = server.qwen_read_files([self.docs], "x")
        self.assertEqual(fake.requests, [])
        header = _header(result)
        self.assertEqual(header["source"], "none")
        self.assertNotIn("log", header)
        self.assertIn("- binary: 1 file: {}".format(image), result)
        self.assertIn("poppler", result)
        self.assertIn("(Debian/Ubuntu): 1 file: {}".format(pdf), result)
        self.assertEqual(self.records()[-1]["source"], "none")

    def test_cancelled_before_model(self):
        fake = self.fake(chat_response=_reply(ANSWER))
        a = self.write("docs/a.md", "alpha\n")
        cancel = threading.Event()
        cancel.set()
        result = server.qwen_read_files([a], "x", cancel=cancel)
        self.assertEqual(_header(result)["note"], "cancelled")
        self.assertEqual(fake.requests, [])

    def test_sensitive_and_missing_paths_are_error_results(self):
        fake = self.fake(chat_response=_reply(ANSWER))
        env = self.write("docs/.env", "TOKEN=1\n")
        for path in (env, os.path.join(self.docs, "missing.md"),
                     os.path.join(self.docs, "*.nope")):
            with self.subTest(path=path):
                result = _call({"paths": [path], "instruction": "x"})
                self.assertTrue(result.get("isError"))
                text = result["content"][0]["text"]
                self.assertIn(path, text)
                self.assertNotIn("Traceback", text)
                self.assertNotIn("TOKEN=1", text)
        self.assertEqual(fake.requests, [])
        self.assertFalse(os.path.exists(self.runs))


class TransformTest(ReadFilesTestBase):
    def test_transformar_requires_output_path(self):
        fake = self.fake(chat_response=_upper)
        self.two_docs()
        result = _call({"paths": [self.docs], "instruction": "x", "mode": "transformar"})
        self.assertTrue(result.get("isError"))
        self.assertIn("output_path", result["content"][0]["text"])
        self.assertEqual(fake.requests, [])
        self.assertFalse(os.path.exists(self.runs))

    def test_transformar_dir_mirrors_tree(self):
        fake = self.fake(chat_response=_upper)
        a, b = self.two_docs()
        result = self.transform()
        out_a, out_b = os.path.join(self.out, "a.md"), os.path.join(self.out, "sub", "b.md")
        self.assertEqual(self.read(out_a), "ALPHA\n")
        self.assertEqual(self.read(out_b), "BETA\n")
        self.assertEqual(len(fake.requests), 2)
        for _, body in fake.requests:
            self.assertNotIn("L1: ", body["messages"][-1]["content"])
        header = _header(result)
        self.assertEqual((header["source"], header["written"], header["parts"]),
                         ("local-model", self.out, "2"))
        body = _body(result)
        self.assertIn("{}: 1 lines, 6 characters".format(out_a), body)
        self.assertIn("{}: 1 lines, 5 characters".format(out_b), body)
        self.assertIn("ALPHA", body)  # the sample
        entry = self.records()[-1]
        self.assertEqual((entry["mode"], entry["output_path"], entry["written"]),
                         ("transformar", self.out, [out_a, out_b]))

    def test_transform_result_says_to_spot_check(self):
        self.fake(chat_response=_upper)
        a = self.write("docs/a.md", "alpha\n")
        for paths, output in (([a], os.path.join(self.root, "a-upper.md")), ([self.docs], None)):
            with self.subTest(paths=paths):
                result = self.transform(paths, output)
                self.assertEqual(result.split("\n")[1], server.TRANSFORM_VERIFY_LINE)
                self.assertIn("spot-check", server.TRANSFORM_VERIFY_LINE)
                self.assertNotIn("cited lines", result)

    def test_transformar_single_file_to_file(self):
        self.fake(chat_response=_upper)
        a = self.write("docs/a.md", "alpha\n")
        target = os.path.join(self.root, "a-upper.md")
        result = self.transform([a], target)
        self.assertEqual(self.read(target), "ALPHA\n")
        self.assertEqual(_header(result)["written"], target)
        self.assertIn("ALPHA", _body(result))
        # An output_path ending in "/" is a folder, even for one file.
        folder = os.path.join(self.root, "upper")
        self.transform([a], folder + "/")
        self.assertEqual(self.read(os.path.join(folder, "a.md")), "ALPHA\n")

    def test_transformar_existing_target_refused_before_model(self):
        fake = self.fake(chat_response=_upper)
        self.two_docs()
        kept = self.write("out/sub/b.md", "keep me\n")
        result = _call({"paths": [self.docs], "instruction": "x", "mode": "transformar",
                        "output_path": self.out})
        self.assertTrue(result.get("isError"))
        text = result["content"][0]["text"]
        self.assertIn("overwrite", text)
        self.assertNotIn("Traceback", text)
        self.assertEqual(fake.requests, [])
        self.assertFalse(os.path.exists(os.path.join(self.out, "a.md")))
        self.assertEqual(self.read(kept), "keep me\n")
        self.assertFalse(os.path.exists(self.runs))

    def test_rerun_into_output_folder_inside_input_skips_previous_output(self):
        fake = self.fake(chat_response=_upper)
        self.write("docs/a.md", "alpha\n")
        en = os.path.join(self.docs, "en")
        self.transform(output_path=en)
        self.assertEqual(self.read(os.path.join(en, "a.md")), "ALPHA\n")
        for paths in ([self.docs], [os.path.join(self.docs, "**", "*.md")]):
            with self.subTest(paths=paths):
                fake.requests.clear()
                result = self.transform(paths, en, overwrite=True)
                self.assertEqual(_header(result)["files"], "1")
                self.assertEqual(len(fake.requests), 1)
                self.assertNotIn("ALPHA", fake.requests[0][1]["messages"][-1]["content"])
                self.assertFalse(os.path.exists(os.path.join(en, "en")))
                self.assertEqual(self.read(os.path.join(en, "a.md")), "ALPHA\n")

    def test_output_over_an_input_refused_before_model(self):
        fake = self.fake(chat_response=_upper)
        a = self.write("docs/a.md", "alpha\n")
        cases = [
            {"paths": [a], "mode": "transformar", "output_path": a, "overwrite": True},
            {"paths": [a], "mode": "transformar", "output_path": a},
            {"paths": [a], "output_path": a, "overwrite": True},  # consolidar
            {"paths": [self.docs], "output_path": a, "overwrite": True},
            {"paths": [self.docs], "mode": "transformar", "output_path": self.docs,
             "overwrite": True},
        ]
        for args in cases:
            with self.subTest(args=args):
                result = _call(dict(args, instruction="x"))
                self.assertTrue(result.get("isError"))
                text = result["content"][0]["text"]
                self.assertIn(a, text)
                self.assertIn("is also one of the files read", text)
                self.assertNotIn("pass overwrite=true", text)
        self.assertEqual(fake.requests, [])
        self.assertEqual(self.read(a), "alpha\n")
        self.assertFalse(os.path.exists(self.runs))

    def test_transformar_two_inputs_to_one_target_refused(self):
        fake = self.fake(chat_response=_upper)
        self.write("docs/x/same.md", "one\n")
        self.write("docs/y/same.md", "two\n")
        result = _call({"paths": [os.path.join(self.docs, "x"), os.path.join(self.docs, "y")],
                        "instruction": "x", "mode": "transformar", "output_path": self.out})
        self.assertTrue(result.get("isError"))
        self.assertIn(os.path.join(self.out, "same.md"), result["content"][0]["text"])
        self.assertEqual(fake.requests, [])

    def test_transformar_too_large_document_refused_before_model(self):
        fake = self.fake(chat_response=_upper)
        os.environ["QWEN_LOCAL_MAX_PARTS"] = "1"
        self.write("docs/a.md", "small\n")  # sorted first: would be done first
        big = self.write("docs/b.md", ("word " * 15 + "\n\n") * 2000)  # ~44K tokens: two parts
        result = self.transform()
        header = _header(result)
        self.assertEqual((header["source"], header["note"]), ("none", "too-large"))
        body = _body(result)
        self.assertIn(big, body)
        self.assertIn(header["log"], body)
        self.assertEqual(fake.requests, [])
        self.assertFalse(os.path.exists(self.out))

    def test_transformar_too_large_measured_by_real_tokens(self):
        fake = self.fake(chat_response=_upper, tokens_per_char=1.0)
        os.environ["QWEN_LOCAL_MAX_PARTS"] = "1"
        self.write("docs/a.md", "small\n")  # sorted first: would be done first
        big = self.write("docs/b.md", "1234567\n" * 6000)  # 48K tokens; ~14K estimated
        result = self.transform()
        header = _header(result)
        self.assertEqual((header["source"], header["note"]), ("none", "too-large"))
        body = _body(result)
        self.assertIn(big, body)
        self.assertIn("~48000 estimated tokens", body)
        self.assertEqual(fake.requests, [])
        self.assertFalse(os.path.exists(self.out))

    def test_transformar_overflow_beyond_max_parts_midway(self):
        # Without /tokenize, b.md passes the size check by the estimate, then turns
        # out not to fit the server's context even in QWEN_LOCAL_MAX_PARTS parts.
        self.fake(chat_response=_upper, context_limit=500)
        os.environ["QWEN_LOCAL_MAX_PARTS"] = "2"
        a = self.write("docs/a.md", "alpha\n")
        b = self.write("docs/b.md", "".join("line {}\n".format(i) for i in range(1, 401)))
        result = self.transform()
        out_a, out_b = os.path.join(self.out, "a.md"), os.path.join(self.out, "b.md")
        self.assertEqual(self.read(out_a), "ALPHA\n")
        self.assertFalse(os.path.exists(out_b))
        header = _header(result)
        self.assertEqual((header["source"], header["note"]), ("local-model", "too-large"))
        body = _body(result)
        self.assertIn("1 of 2", body)
        self.assertIn(b, body)
        self.assertIn("QWEN_LOCAL_MAX_PARTS", body)
        self.assertEqual(self.records()[-1]["written"], [out_a])
        # The same document alone: nothing written, the too-large answer.
        os.remove(a)
        result = self.transform(overwrite=True)
        header = _header(result)
        self.assertEqual((header["source"], header["note"]), ("none", "too-large"))
        self.assertIn(b, _body(result))
        self.assertIn(header["log"], _body(result))
        self.assertFalse(os.path.exists(out_b))

    def test_failure_midway_keeps_completed_files(self):
        fake = None

        def first_then_fail(request):
            fake.chat_status = 500  # every later request fails
            return _upper(request)

        fake = self.fake(chat_response=first_then_fail)
        a, b = self.two_docs()
        result = self.transform()
        out_a, out_b = os.path.join(self.out, "a.md"), os.path.join(self.out, "sub", "b.md")
        self.assertEqual(self.read(out_a), "ALPHA\n")
        self.assertFalse(os.path.exists(out_b))
        self.assertEqual(len(fake.requests), 2)
        header = _header(result)
        self.assertEqual((header["source"], header["note"]),
                         ("local-model", "local-model-unavailable"))
        body = _body(result)
        self.assertIn(out_a, body)
        self.assertIn(b, body)
        self.assertIn(out_b, body)
        self.assertIn("1 of 2", body)
        self.assertEqual(self.records()[-1]["written"], [out_a])

    def test_empty_reply_writes_nothing(self):
        self.fake(chat_response=_reply("", "length"))
        a = self.write("docs/a.md", "alpha\n")
        target = os.path.join(self.root, "a-upper.md")
        result = self.transform([a], target, think=True)
        header, body = _header(result), _body(result)
        self.assertEqual((header["source"], header["note"]), ("none", "local-model-empty-reply"))
        self.assertFalse(os.path.exists(target))
        self.assertIn("{}: 1 lines, 6 characters".format(a), body)
        self.assertIn("still available", body)
        self.assertNotIn("written", header)

    def test_empty_reply_midway_keeps_completed_files(self):
        fake = None

        def first_then_empty(request):
            return _upper(request) if len(fake.requests) == 1 else _reply("", "length")

        fake = self.fake(chat_response=first_then_empty)
        a, b = self.two_docs()
        result = self.transform()
        out_a, out_b = os.path.join(self.out, "a.md"), os.path.join(self.out, "sub", "b.md")
        self.assertEqual(self.read(out_a), "ALPHA\n")
        self.assertFalse(os.path.exists(out_b))
        header, body = _header(result), _body(result)
        self.assertEqual((header["source"], header["note"]),
                         ("local-model", "local-model-empty-reply"))
        self.assertIn("empty answer", body)
        self.assertIn("still available", body)
        self.assertIn("- {} (to {})".format(b, out_b), body)

    def test_pending_listing_capped(self):
        fake = None

        def first_then_fail(request):
            fake.chat_status = 500  # every later request fails
            return _upper(request)

        fake = self.fake(chat_response=first_then_fail)
        paths = [self.write("docs/f{:02d}.md".format(i), "x\n") for i in range(60)]
        body = _body(self.transform())
        self.assertIn("1 of 60", body)
        self.assertEqual(body.count(" (to {}".format(self.out)), 50)
        self.assertNotIn(paths[51], body)
        self.assertIn("and 9 more", body)
        self.assertIn(os.path.join(self.runs, "runs.jsonl"), body)
        entry = self.records()[-1]
        self.assertEqual(entry["pending"], paths[1:])
        self.assertEqual(entry["written"], [os.path.join(self.out, "f00.md")])

    def test_model_down_before_any_file_lists_files(self):
        a, b = self.two_docs()
        result = self.transform()
        header = _header(result)
        self.assertEqual((header["source"], header["note"]), ("none", "local-model-unavailable"))
        self.assertIn("{}: 1 lines, 6 characters".format(a), result)
        self.assertIn(b, result)
        self.assertIn("normally", result)
        self.assertFalse(os.path.exists(self.out))

    @unittest.skipIf(os.geteuid() == 0, "root may write to any folder")
    def test_write_failure_marks_file_and_continues(self):
        os.makedirs(os.path.join(self.out, "sub"))
        self.addCleanup(os.chmod, self.out, 0o755)

        def lock_then_upper(request):  # out/ was writable when checked; out/sub stays so
            os.chmod(self.out, 0o555)
            return _upper(request)

        self.fake(chat_response=lock_then_upper)
        self.two_docs()
        result = self.transform()
        out_a, out_b = os.path.join(self.out, "a.md"), os.path.join(self.out, "sub", "b.md")
        self.assertFalse(os.path.exists(out_a))
        self.assertEqual(self.read(out_b), "BETA\n")
        body = _body(result)
        self.assertIn("{}: write-failed: ".format(out_a), body)
        kept = re.search(r"the text is in (\S+\.log)", body).group(1)
        self.assertEqual(self.read(kept), "ALPHA\n")
        self.assertIn("write-failed", _header(result)["note"])
        self.assertEqual(self.records()[-1]["written"], [out_b])


class SkippedListTest(unittest.TestCase):
    def test_more_reasons_than_shown(self):
        runs = server.store.Store("/runs")
        for extra, tail in ((2, "- 2 more files, for 2 other reasons"),
                            (1, "- 1 more file, for 1 other reason")):
            with self.subTest(extra=extra):
                skipped = [("/x/f{:02d}".format(i), "reason {:02d}".format(i))
                           for i in range(10 + extra)]
                text = server._with_skipped("answer", skipped, runs)
                lines = text.split("\n")
                self.assertEqual(lines[2], "[qwen-local] Not read ({} files):".format(10 + extra))
                self.assertEqual(lines[3], "- reason 00: 1 file: /x/f00")
                self.assertEqual(lines[-2], tail)
                self.assertIn("/runs/runs.jsonl", lines[-1])
                self.assertEqual(len(re.findall(r"/x/f\d\d", text)), 10)


class RegistrationTest(unittest.TestCase):
    def test_qwen_read_files_registration(self):
        tool = server.TOOLS["qwen_read_files"]
        self.assertTrue(tool.cancellable)
        self.assertEqual(tool.description, DESCRIPTION)
        self.assertEqual(tool.schema["required"], ["paths", "instruction"])
        self.assertEqual(tool.schema["properties"]["mode"]["enum"], ["consolidar", "transformar"])
        self.assertEqual(
            set(tool.schema["properties"]),
            {"paths", "instruction", "think", "output_path", "mode", "overwrite"},
        )


if __name__ == "__main__":
    unittest.main()
