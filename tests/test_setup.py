import json, os, subprocess, sys, tempfile, unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


class Setup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="with space ")
        self.addCleanup(self.tmp.cleanup)
        self.settings, self.script = self.tmp.name + "/settings.json", self.tmp.name + "/statusline.py"

    def run_it(self, what):
        subprocess.run([sys.executable, ROOT + "/plugin_setup.py", what], check=True, capture_output=True, env={**os.environ, "CLAUDE_CONFIG_DIR": self.tmp.name})

    def put(self, value):
        with open(self.settings, "w") as f:
            json.dump(value, f)

    def get(self):
        with open(self.settings) as f:
            return json.load(f)

    def test_on_and_off_keep_other_settings(self):
        self.put({"model": "opus"})
        self.run_it("on")
        cmd = self.get()["statusLine"]["command"]
        out = subprocess.run(cmd, shell=True, input='{"model":{"display_name":"Test"}}', capture_output=True, text=True)
        self.assertIn("Test", out.stdout)
        self.run_it("off")
        self.assertEqual(self.get(), {"model": "opus"})

    def test_a_wrapped_command_is_kept(self):
        self.put({"statusLine": {"type": "command", "command": "tee.mjs -- python3 ~/.claude/statusline.py"}})
        before = self.get()
        self.run_it("on")
        self.assertEqual(self.get(), before)

    def test_sync_only_updates_our_own_copy(self):
        self.run_it("sync")
        self.assertFalse(os.path.exists(self.script))
        with open(self.script, "w") as f:
            f.write("someone else's")
        self.run_it("sync")
        with open(self.script) as f:
            self.assertEqual(f.read(), "someone else's")
        with open(self.script, "w") as f:
            f.write("# ultra_effort_enter, an older version")
        self.run_it("sync")
        with open(self.script, encoding="utf-8") as f, open(ROOT + "/statusline.py", encoding="utf-8") as g:
            self.assertEqual(f.read(), g.read())


unittest.main()
