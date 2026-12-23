#!/usr/bin/env python3
"""
Tests for the one-line install (`curl ... | bash`) on a Mac without Homebrew.

The Homebrew installer, Homebrew and Ansible are fakes: the script's installer URL and Homebrew prefixes are
pointed into a temporary folder.
"""

import os
import pty
import re
import select
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Like the real installer: asks for a password only when stdin is a terminal, and fails without sudo otherwise
FAKE_INSTALLER = r"""
if [ -t 0 ] && [ -z "${NONINTERACTIVE:-}" ]; then
    printf 'Password:'
    read -r answer
    [ "$answer" = "sesame" ] || exit 1
elif [ -z "${FAKE_PASSWORDLESS_SUDO:-}" ]; then
    echo "Need sudo access on macOS" >&2
    exit 1
fi
mkdir -p "$FAKE_ROOT/opt/homebrew/bin"
cat > "$FAKE_ROOT/opt/homebrew/bin/brew" << 'BREW'
#!/bin/sh
[ "$1" = shellenv ] && echo "export PATH=\"$FAKE_ROOT/opt/homebrew/bin:\$PATH\""
exit 0
BREW
chmod +x "$FAKE_ROOT/opt/homebrew/bin/brew"
"""


@unittest.skipUnless(os.path.exists(os.path.join(REPO_ROOT, ".git")), "needs a git checkout to clone from")
class TestOneLineInstall(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.home = os.path.join(self.root, "home")
        self.tools = os.path.join(self.root, "tools")
        os.makedirs(self.home)
        os.makedirs(self.tools)

        with open(os.path.join(REPO_ROOT, "scripts", "bootstrap.sh"), encoding="utf-8") as f:
            text = f.read()
        # Nothing here may reach the real Homebrew: its installer would run against this machine.
        # So every replacement must match, or the test stops before running anything.
        for old, new in (
            ("https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh", f"file://{self.root}/installer.sh"),
            ("/opt/homebrew", f"{self.root}/opt/homebrew"),
            ("/usr/local", f"{self.root}/usr/local"),
            # The fakes come before the system's own commands
            ('CALLER_PATH="$PATH"\nexport PATH="', f'CALLER_PATH="$PATH"\nexport PATH="{self.tools}:'),
        ):
            self.assertIn(old, text)
            text = text.replace(old, new)
        self.assertNotIn("githubusercontent", text)
        self.script = text
        self.script_path = os.path.join(self.root, "piped.sh")
        with open(self.script_path, "w", encoding="utf-8") as f:
            f.write(self.script)

        with open(os.path.join(self.root, "installer.sh"), "w", encoding="utf-8") as f:
            f.write(FAKE_INSTALLER)
        self.tool("uname", "echo Darwin")
        self.tool("xcode-select", "echo /fake/clt")
        self.tool("python3", f'exec "{sys.executable}" "$@"')
        for name in ("ansible", "ansible-playbook"):
            self.tool(name, "echo fake")
        # Reads its stdin: under `curl | bash` that must not eat the rest of the script
        self.tool("ansible-galaxy", "cat > /dev/null")

        self.env = {
            "HOME": self.home,
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
            "SHELL": "/bin/zsh",
            "FAKE_ROOT": self.root,
            "BUSHEL_REPO_URL": REPO_ROOT,
            "BUSHEL_MANIFEST_URL": f"file://{self.root}/none.json",
        }

    def tool(self, name, body):
        path = os.path.join(self.tools, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"#!/bin/sh\n{body}\n")
        os.chmod(path, 0o755)

    def read(self, name):
        with open(os.path.join(self.home, name), encoding="utf-8") as f:
            return f.read()

    def pipe(self, script=None, **env):
        """Pipe the script into bash with no terminal at all."""
        return subprocess.run(["bash"], input=script or self.script, env={**self.env, **env}, cwd=self.home,
                              capture_output=True, text=True, start_new_session=True, timeout=120)

    def pipe_in_terminal(self, answer):
        """Pipe the script into bash inside a terminal, and type `answer` at the password prompt."""
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(self.home)
            os.execve("/bin/bash", ["bash", "-c", 'cat "$0" | bash', self.script_path], self.env)
        out, sent, deadline = b"", False, time.time() + 120
        try:
            while time.time() < deadline:
                if not select.select([fd], [], [], 1)[0]:
                    continue
                try:
                    chunk = os.read(fd, 4096)
                except OSError:  # Linux reports the closed terminal as an error
                    break
                if not chunk:
                    break
                out += chunk
                if not sent and b"Password:" in out:
                    os.write(fd, answer.encode() + b"\n")
                    sent = True
            else:
                os.kill(pid, 9)
        finally:
            status = os.waitpid(pid, 0)[1]
            os.close(fd)
        return os.waitstatus_to_exitcode(status), out.decode("utf-8", "replace")

    def test_asks_for_the_password_when_piped_in_a_terminal(self):
        code, out = self.pipe_in_terminal("sesame")
        self.assertEqual(code, 0, out)
        self.assertIn("Password:", out)
        self.assertIn("Bootstrap complete", out)
        self.assertTrue(os.access(os.path.join(self.home, ".local/bin/bushel"), os.X_OK))

    def test_stops_when_homebrew_is_not_installed(self):
        code, out = self.pipe_in_terminal("wrong")
        self.assertEqual(code, 1, out)
        self.assertIn("Homebrew was not installed", out)
        self.assertFalse(os.path.exists(os.path.join(self.home, ".local/bin/bushel")))

    def test_without_a_terminal(self):
        res = self.pipe()
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertIn("Homebrew was not installed", res.stderr)

        res = self.pipe(FAKE_PASSWORDLESS_SUDO="1")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("Bootstrap complete", res.stdout)

    def test_failed_installer_download(self):
        os.remove(os.path.join(self.root, "installer.sh"))
        res = self.pipe(FAKE_PASSWORDLESS_SUDO="1")
        self.assertEqual(res.returncode, 1)
        self.assertIn("Could not download the Homebrew installer", res.stderr)

    def test_partial_download_runs_nothing(self):
        self.pipe(self.script[:self.script.rindex("main \"$@\"")])
        self.assertEqual(os.listdir(self.home), [])

    def test_path_is_added_once_and_found_by_a_new_shell(self):
        with open(os.path.join(self.home, ".zprofile"), "w", encoding="utf-8") as f:
            f.write("export MINE=1")  # no newline at the end
        for _ in range(2):
            res = self.pipe(FAKE_PASSWORDLESS_SUDO="1")
            self.assertEqual(res.returncode, 0, res.stderr)
        profile = self.read(".zprofile")
        self.assertTrue(profile.startswith("export MINE=1\n"))
        self.assertEqual(profile.count(">>> bushel PATH >>>"), 1)
        self.assertRegex(res.stdout, re.escape('export PATH="$HOME/.local/bin:$PATH"'))

        zsh = shutil.which("zsh")
        if zsh:
            found = subprocess.run([zsh, "-lc", "echo $MINE; command -v bushel brew"], env=self.env,
                                   capture_output=True, text=True)
            self.assertEqual(found.stdout.split(), ["1", f"{self.home}/.local/bin/bushel",
                                                    f"{self.root}/opt/homebrew/bin/brew"], found.stderr)

    def test_no_path_hint_when_already_on_path(self):
        res = self.pipe(FAKE_PASSWORDLESS_SUDO="1", PATH=f"{self.home}/.local/bin:{self.env['PATH']}")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertNotIn("To use bushel in this window", res.stdout)

    def test_bash_users_keep_their_profile(self):
        with open(os.path.join(self.home, ".profile"), "w", encoding="utf-8") as f:
            f.write("export MINE=1\n")
        res = self.pipe(FAKE_PASSWORDLESS_SUDO="1", SHELL="/bin/bash")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("bushel PATH", self.read(".profile"))
        self.assertFalse(os.path.exists(os.path.join(self.home, ".bash_profile")))

    def test_existing_path_line_is_left_alone(self):
        line = 'export PATH="$HOME/.local/bin:$PATH"\n'
        with open(os.path.join(self.home, ".zprofile"), "w", encoding="utf-8") as f:
            f.write(line)
        self.assertEqual(self.pipe(FAKE_PASSWORDLESS_SUDO="1").returncode, 0)
        self.assertEqual(self.read(".zprofile"), line)


class TestPublishedCopy(unittest.TestCase):
    def test_channels_copy_matches(self):
        with open(os.path.join(REPO_ROOT, "scripts/bootstrap.sh"), encoding="utf-8") as a, \
                open(os.path.join(REPO_ROOT, "channels/bootstrap.sh"), encoding="utf-8") as b:
            self.assertEqual(a.read(), b.read())


if __name__ == "__main__":
    unittest.main()
