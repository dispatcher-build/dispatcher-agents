import shutil
import subprocess
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from dispatcher_cli.main import _push_dir
from dispatcher_cli.view_builder import cmd_ui


class PlainView(TestCase):
    @skipUnless(shutil.which("node"), "Preview script test needs Node")
    def test_preview_theme_checks_parent_origin_and_value(self):
        fixture = Path(__file__).resolve().parent / "dispatcher_cli/view/fixture.js"
        script = """
const assert = require('node:assert/strict')
const source = require('node:fs').readFileSync(process.argv[1], 'utf8')
for (const [baseURI, origin] of [['file:///demo.html', 'null'], ['http://localhost:9000/demo', 'http://localhost:9000']]) {
  const parent = {}
  const root = { dataset: {}, style: {} }
  let receive
  const window = { addEventListener: (type, fn) => { if (type === 'message') receive = fn } }
  require('node:vm').runInNewContext(source, {
    URL, window, parent, document: {baseURI, documentElement: root}, __RECORDS__: []
  })
  const data = {appearance: 'dark'}
  receive({source: parent, origin: 'https://other.invalid', data})
  receive({source: {}, origin, data})
  receive({source: parent, origin, data: {appearance: 'unknown'}})
  assert.equal(root.dataset.theme, undefined)
  receive({source: parent, origin, data})
  assert.equal(root.dataset.theme, 'dark')
}
"""
        subprocess.run(["node", "-e", script, str(fixture)], check=True)

    def test_default_init_and_preview_never_invoke_npm_or_rewrite_html(self):
        with TemporaryDirectory() as root, patch("dispatcher_cli.view_builder.compiler", side_effect=AssertionError), redirect_stdout(StringIO()):
            target = Path(root) / "ui/index.html"
            cmd_ui(SimpleNamespace(action="init", dir=root, records=None))
            self.assertEqual(list(target.parent.iterdir()), [target])
            self.assertIn("dispatcher.records", target.read_text())
            self.assertNotIn("dispatcher.run", target.read_text())
            edited = target.read_text().replace("<head>", '<head lang="en">')
            target.write_text(edited)
            for action in ("build", "preview"):
                cmd_ui(SimpleNamespace(action=action, dir=root, records=None))
            self.assertEqual(target.read_text(), edited)
            self.assertIn("Content-Security-Policy", (Path(root) / ".worker-preview.html").read_text())


class Views(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.run_view("init")

    def run_view(self, name, records=None):
        with redirect_stdout(StringIO()):
            cmd_ui(SimpleNamespace(dir=str(self.root), action=name, records=records, preact=name == "init"))

    def test_build(self):
        out = self.root / "ui/index.html"
        data = out.read_text()
        self.assertIn("dispatcher.ready", data)
        self.assertNotIn("<script src=", data)
        self.assertNotIn("node_modules", data)
        self.assertLess(out.stat().st_size, 30000)
        with self.assertRaises(SystemExit):
            self.run_view("init")
        self.assertEqual(data, out.read_text())

    def test_broken_build(self):
        target = self.root / "ui/index.html"
        prior = target.read_bytes()
        (self.root / "ui/worker.js").write_text("const = ")
        error = StringIO()
        with redirect_stderr(error), self.assertRaises(SystemExit):
            self.run_view("build")
        self.assertIn("worker.js:1:", error.getvalue())
        self.assertEqual(prior, target.read_bytes())

    def test_watch_preview(self):
        fixture = self.root / ".example.json"
        fixture.write_text('{"kind":"report","payload":{"text":"first report"}}')

        def edit(_):
            output = (self.root / ".worker-preview.html").read_text()
            if "first report" in output:
                fixture.write_text('{"kind":"report","payload":{"text":"second report"}}')
                return
            self.assertIn("second report", output)
            raise KeyboardInterrupt

        with (
            patch("dispatcher_cli.view_builder.time.sleep", side_effect=edit),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.run_view("watch", str(fixture))
        self.assertNotIn("second report", (self.root / "ui/index.html").read_text())

    def test_preview_private(self):
        fixture = self.root / ".fixtures.json"
        fixture.write_text('[{"kind":"report","payload":{"text":"</script><img src=x>"}}]')
        self.run_view("preview", str(fixture))
        data = (self.root / ".worker-preview.html").read_text()
        self.assertNotIn("</script><img", data)
        self.assertIn('sandbox="allow-scripts allow-forms allow-popups"', data)
        (self.root / "node_modules").mkdir()
        (self.root / "node_modules/demo.js").write_text("x")
        seen = []
        client = SimpleNamespace(write_file=lambda _, path, text: seen.append(path) or {})
        _push_dir(client, "x", self.root, quiet=True)
        self.assertEqual(sorted(seen), ["ui/index.html", "ui/worker.css", "ui/worker.js"])
