"""deploy.sh and install-multiuser.sh's code step, against throwaway git repos: the deck's files and claude-statusline-kit's rotate/,
committed on main. deploy.sh runs straight from its repo with DECK_LIVE (a scratch folder, nothing restarted); the installer runs --dry-run
under a scratch DECK_SYSROOT. Neither touches the live code, launchd or another account."""
import os, shutil, subprocess, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = {"server.py": "print('deck')\n", "router.py": "x = 1\n", "index.html": "<!doctype html>\n", "sw.js": "//\n", "manifest.webmanifest": "{}\n",
         "vendor/v.js": "//\n", "icons/i.png": "png\n", "bin/deck": "#!/opt/homebrew/bin/python3\nprint('deck cli')\n",
         "bin/claude-openrouter": "#!/usr/bin/env bash\necho hi\n"}
KIT = {"rotate/rclaude": "#!/usr/bin/env python3\nprint('rclaude')\n", "rotate/claude_rotate/__init__.py": "\n",
       "rotate/claude_rotate/cli.py": "def main(): pass\n", "rotate/tests/test_x.py": "\n", "rotate/install.sh": "#!/bin/bash\n"}
EXE = {"bin/deck", "bin/claude-openrouter", "rotate/rclaude", "rotate/install.sh"}
GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}

def git(d, *a): subprocess.run(["git", "-C", str(d), *a], check=True, capture_output=True, env={**os.environ, **GIT_ENV})

def repo(d, files, extra=()):
    d.mkdir(parents=True); git(d, "init", "-q", "-b", "main")
    for name, body in files.items():
        p = d / name; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(body)
        if name in EXE: p.chmod(0o755)
    for name in extra: shutil.copy2(ROOT / name, d / name)
    git(d, "add", "-A"); git(d, "commit", "-q", "-m", "x")
    return d

class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp())); self.addCleanup(shutil.rmtree, self.tmp, True)
        self.src = repo(self.tmp / "deck", FILES, ("deploy.sh", "install-multiuser.sh"))
        self.kit = repo(self.tmp / "claude-statusline-kit", KIT)
        # a hostile working folder and PATH: neither may be used by the scripts
        self.cwd = self.tmp / "cwd"; self.cwd.mkdir(); self.mark = self.tmp / "planted"
        (self.cwd / "py_compile.py").write_text(f"open({str(self.mark)!r}, 'w').write('py_compile')\n")
        self.bad = self.tmp / "badbin"; self.bad.mkdir()
        for tool in ("tar", "find", "diff", "chmod"):
            p = self.bad / tool; p.write_text(f"#!/bin/sh\necho {tool} >> {self.mark}\nexec {shutil.which(tool)} \"$@\"\n"); p.chmod(0o755)

class Deploy(Base):
    def deploy(self, **env):
        e = {"HOME": os.environ["HOME"], "PATH": f"{self.bad}:{os.environ['PATH']}", "DECK_LIVE": str(self.tmp / "live"), **env}
        return subprocess.run([str(self.src / "deploy.sh")], cwd=self.cwd, env=e, capture_output=True, text=True, timeout=60)

    def test_deploys_main_of_both_repos(self):
        r = self.deploy(); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        live = self.tmp / "live"
        for name in FILES: self.assertTrue((live / name).is_file(), name)
        for name in ("rotate/rclaude", "rotate/claude_rotate/__init__.py", "rotate/claude_rotate/cli.py"): self.assertTrue((live / name).is_file(), name)
        self.assertFalse((live / "rotate/tests").exists()); self.assertFalse((live / "rotate/install.sh").exists())  # only rclaude and its package
        for name in ("bin/deck", "bin/claude-openrouter", "rotate/rclaude"): self.assertEqual((live / name).stat().st_mode & 0o777, 0o755, name)
        self.assertEqual((live / "server.py").stat().st_mode & 0o777, 0o644)
        self.assertEqual([p for p in live.rglob("__pycache__")], [])
        self.assertEqual((live / "rotate/REVISION").read_text().strip(), subprocess.run(["git", "-C", str(self.kit), "rev-parse", "--short", "main"], capture_output=True, text=True).stdout.strip())
        self.assertIn("already matches", self.deploy().stdout)

    def test_ignores_the_callers_folder_and_path(self):  # run as root: a module planted in the folder it's run from, or a tool early on PATH, must not run
        r = self.deploy(); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(self.mark.exists(), self.mark.exists() and self.mark.read_text())

    def test_only_what_is_committed(self):
        (self.src / "server.py").write_text("uncommitted\n"); (self.kit / "rotate/rclaude").write_text("uncommitted\n")
        self.deploy(); self.assertEqual((self.tmp / "live/server.py").read_text(), FILES["server.py"])
        self.assertEqual((self.tmp / "live/rotate/rclaude").read_text(), KIT["rotate/rclaude"])

    def test_refuses_symlinks_in_the_kit(self):
        os.symlink("/etc/passwd", self.kit / "rotate/claude_rotate/evil.py"); git(self.kit, "add", "-A"); git(self.kit, "commit", "-q", "-m", "link")
        r = self.deploy(); self.assertNotEqual(r.returncode, 0); self.assertIn("symlinks", r.stdout + r.stderr)
        self.assertFalse((self.tmp / "live").exists())

    def test_refuses_code_that_does_not_compile(self):
        (self.kit / "rotate/claude_rotate/cli.py").write_text("def (:\n"); git(self.kit, "commit", "-qam", "broken")
        r = self.deploy(); self.assertNotEqual(r.returncode, 0); self.assertFalse((self.tmp / "live").exists())

    def test_fails_without_the_kit(self):
        r = self.deploy(DECK_KIT=str(self.tmp / "nowhere")); self.assertNotEqual(r.returncode, 0); self.assertFalse((self.tmp / "live").exists())

    def restarts(self):  # a stand-in launchctl: one deck (a label with an "_"), running only while the live server.py isn't marked broken
        st = self.tmp / "lc"; st.mkdir(exist_ok=True); lc = self.tmp / "launchctl"; live = self.tmp / "live"
        lc.write_text(f"""#!/bin/sh
case "$1 $2" in "print system") echo '  0 - local.session-deck.john_smith';; "print gui/"*) exit 1;;
  print*) [ -e {st}/up ] && echo 'state = running' || echo 'state = waiting';;
  kickstart*) echo "$3" >> {st}/kicks; if grep -q broken {live}/server.py; then rm -f {st}/up; else touch {st}/up; fi;; esac
"""); lc.chmod(0o755)
        return {"DECK_LAUNCHCTL": str(lc), "DECK_WAIT": "0"}, st

    def test_restart_checked_and_rolled_back(self):  # a failed restart used to print "deployed", with the old code already gone
        env, st = self.restarts()
        r = self.deploy(**env); self.assertEqual(r.returncode, 0, r.stdout + r.stderr); self.assertIn("restarted system/local.session-deck.john_smith", r.stdout)
        (self.src / "server.py").write_text("print('broken')\n"); git(self.src, "commit", "-qam", "starts but dies")
        r = self.deploy(**env); self.assertEqual(r.returncode, 1, r.stdout); self.assertIn("put the previous code", r.stdout)
        self.assertEqual((self.tmp / "live/server.py").read_text(), FILES["server.py"]); self.assertTrue((st / "up").exists())  # the old code, running again
        self.assertFalse((self.tmp / "live.old").exists()); self.assertEqual((st / "kicks").read_text().split(), ["system/local.session-deck.john_smith"] * 3)
        self.assertNotIn("already matches", self.deploy(**env).stdout)  # a re-run tries again

    def test_dry_run_changes_nothing(self):
        r = self.deploy(DECK_DRY_RUN="1"); self.assertEqual(r.returncode, 0, r.stdout + r.stderr); self.assertIn("would install", r.stdout)
        self.assertFalse((self.tmp / "live").exists())

    def test_scratch_paths_must_be_absolute(self):
        r = self.deploy(DECK_LIVE="live"); self.assertNotEqual(r.returncode, 0); self.assertIn("absolute", r.stdout + r.stderr)

class InstallerCode(Base):
    def install(self, *args):
        conf = self.tmp / "mu.conf"; conf.write_text(f"DECK_HOST=mac.example.ts.net\n{os.environ.get('USER') or 'nobody'} you@example.com launch=agent\n")
        e = {"HOME": os.environ["HOME"], "PATH": f"{self.bad}:{os.environ['PATH']}", "DECK_SYSROOT": str(self.tmp / "root")}
        return subprocess.run([str(self.src / "install-multiuser.sh"), "--dry-run", "--conf", str(conf), *args], cwd=self.cwd, env=e,
                              capture_output=True, text=True, timeout=60)

    def test_takes_the_kit_from_main(self):
        r = self.install(); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("== 2. Code", r.stdout); self.assertNotIn("error", r.stderr)
        self.assertFalse(self.mark.exists(), self.mark.exists() and self.mark.read_text())

    def test_kit_folder_option(self):
        moved = self.tmp / "elsewhere"; self.kit.rename(moved)
        self.assertNotEqual(self.install().returncode, 0)
        r = self.install("--kit", str(moved)); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_kit_folder_from_the_config(self):
        moved = self.tmp / "elsewhere"; self.kit.rename(moved)
        conf = self.tmp / "mu.conf"
        e = {"HOME": os.environ["HOME"], "PATH": os.environ["PATH"], "DECK_SYSROOT": str(self.tmp / "root")}
        conf.write_text(f"DECK_HOST=mac.example.ts.net\nDECK_KIT={moved}\n{os.environ.get('USER') or 'nobody'} you@example.com launch=agent\n")
        r = subprocess.run([str(self.src / "install-multiuser.sh"), "--dry-run", "--conf", str(conf)], cwd=self.cwd, env=e, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_takes_what_is_committed_and_routes_every_login(self):  # it copied the working tree; a comma in DECK_TS_USER routed only the last login
        (self.src / "server.py").write_text("uncommitted\n")
        conf = self.tmp / "mu.conf"; conf.write_text(f"DECK_HOST=mac.example.ts.net\n{os.environ.get('USER') or 'nobody'} a@example.com,b@example.com\n")
        e = {"HOME": os.environ["HOME"], "PATH": os.environ["PATH"], "DECK_SYSROOT": str(self.tmp / "root")}
        r = subprocess.run([str(self.src / "install-multiuser.sh"), "--dry-run", "--conf", str(conf)], cwd=self.cwd, env=e, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr); self.assertIn("would install main@", r.stdout)
        self.assertRegex(r.stdout, r"a@example\.com=[^,<]+deck\.sock,b@example\.com=[^,<]+deck\.sock")

    def test_fails_loudly_without_the_kit(self):
        shutil.rmtree(self.kit); r = self.install()
        self.assertNotEqual(r.returncode, 0); self.assertIn("claude-statusline-kit", r.stderr)

    def test_refuses_symlinks_in_the_kit(self):
        os.symlink("/etc/passwd", self.kit / "rotate/claude_rotate/evil.py"); git(self.kit, "add", "-A"); git(self.kit, "commit", "-q", "-m", "link")
        r = self.install(); self.assertNotEqual(r.returncode, 0); self.assertIn("symlinks", r.stderr)

if __name__ == "__main__": unittest.main()
