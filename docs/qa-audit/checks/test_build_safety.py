"""Offline install/build contracts. Only copied scripts and temporary fixture paths are used."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"


@unittest.skipUnless(os.name == "posix", "Linux installer")
class BuildSafety(unittest.TestCase):
    def setUp(self):
        fixture = tempfile.TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.base = Path(fixture.name)
        self.root = self.base / "源码 副本"
        self.client = self.root / "client"
        self.modules = self.client / "node_modules"
        self.dist = self.client / "dist"
        self.shared = self.base / "shared"
        self.bin = self.base / "bin"
        venv = self.root / "server/.venv/bin"
        for directory in (self.root / "scripts", venv, self.dist / "assets", self.modules, self.shared, self.bin):
            directory.mkdir(parents=True)
        for script in ("install.sh", "build.sh", "client-paths.sh"):
            shutil.copyfile(SCRIPTS / script, self.root / "scripts" / script)
        self.settings = self.root / "server/.env"
        self.settings.write_bytes(b"KEEP=legacy\n")
        (self.dist / "index.html").write_bytes(b"old")
        (self.client / "package.json").write_bytes(b"{}")
        (self.client / "package-lock.json").write_bytes(b"{}")
        self.trace = self.base / "calls"
        self.trace.touch()
        # No inherited PATH, real npm, network, package installer, privileged tool or service.
        self.env = {
            "PATH": str(self.bin),
            "HOME": str(self.base),
            "IVYEA_CN": "0",
            "RELEASE": '{"tag_name":"v1.18.0"}',
            "TRACE": str(self.trace),
            "PY": sys.executable,
            "ROOT": str(self.root),
        }
        for command in ("dirname", "mkdir", "ln"):
            (self.bin / command).symlink_to(shutil.which(command))
        self.stub(self.bin / "awk", "echo 4096")
        self.stub(self.bin / "id", "echo 1000")
        self.stub(self.bin / "python3", 'exec "$PY" -I -B -S "$@"')
        self.stub(
            venv / "python",
            """
            if [[ $SWITCH == pip && "$*" == *requirements.txt* ]]; then
                ln -s "$HOME/shared" "$ROOT/client/node_modules"
            fi
            exit 0
        """,
        )
        self.stub(self.bin / "curl", '[[ -n $RELEASE ]] || exit 6\necho "$RELEASE"')
        self.stub(
            self.bin / "node",
            'v=${NODE_VERSION:-22.22.2}; if [[ $1 == -e ]]; then echo "${v%%.*}"; else echo "v$v"; fi',
        )
        self.stub(
            self.bin / "npm",
            """
            case "$1" in
                --version) echo "${NPM_VERSION-10.9.2}"; exit "${NPM_STATUS:-0}" ;;
                ci)
                    [[ "$PWD" == "$ROOT/client" && $NODE_ENV == development && -f package-lock.json ]] || exit 2
                    [[ $SWITCH != failure ]] || exit 3
                    # Only touch a synthetic sentinel. A followed link would change the shared fixture.
                    mkdir -p node_modules
                    echo ci > node_modules/sentinel
                    if [[ $SWITCH == ci ]]; then ln -s "$HOME/shared" "$ROOT/client/dist"; fi
                    ;;
                run) [[ $2 == build && -f node_modules/sentinel ]] || exit 4
                    mkdir -p dist/assets
                    echo built > dist/assets/sentinel
                    echo fresh > dist/index.html ;;
                *) exit 5 ;;
            esac
        """,
        )

    @staticmethod
    def stub(path, body):
        path.write_text('#!/bin/bash\nset -e\necho "${0##*/} $*" >> "$TRACE"\n' + body + "\n")
        path.chmod(0o700)

    def invoke(self, script="install.sh", success=True, **env):
        result = subprocess.run(
            ["/bin/bash", f"scripts/{script}"],
            cwd=self.root,
            env={**self.env, **env},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
            encoding="utf-8",
        )
        self.assertEqual(result.returncode == 0, success, result)
        self.assertEqual(self.settings.read_bytes(), b"KEEP=legacy\n")
        return result.stderr, self.trace.read_text()

    def test_optional_installer_flags_under_nounset(self):
        # Run the actual argument expansions under the platform Bash (3.2 on macOS).
        script = (SCRIPTS / "install.sh").read_text(encoding="utf8")
        for name, count in (("constraints", 3), ("BROWSER_ARGS", 1)):
            expansion = '${' + name + '[@]+"${' + name + '[@]}"}'
            self.assertEqual(script.count(expansion), count)
            code = (
                f'set -eu; {name}=(); set -- {expansion}; test "$#" = 0; '
                f'{name}=(-c "path with spaces"); set -- {expansion}; '
                'test "$#" = 2 && test "$1" = -c && test "$2" = "path with spaces"'
            )
            subprocess.run(["/bin/bash", "-c", code], check=True, timeout=10)

    def test_links_fail_before_any_installer(self):
        (self.root / ".git").mkdir()
        for path in (self.modules, self.dist / "assets", self.dist / "index.html", self.dist, self.client):
            target = self.shared / path.name
            path.rename(target)
            flag = (
                target
                if target.is_file()
                else target / ("node_modules/sentinel" if path == self.client else "sentinel")
            )
            flag.write_bytes(b"keep")
            for destination in (target, self.shared / "missing"):
                path.symlink_to(destination, target_is_directory=target.is_dir())
                for script in ("build.sh", "install.sh"):
                    with self.subTest(script=script, path=path.name, target=destination.name):
                        err, trace = self.invoke(script, success=False)
                        self.assertIn(str(path.relative_to(self.root)), err)
                        self.assertEqual(trace, "")
                        self.assertEqual(flag.read_bytes(), b"keep")
                        self.assertTrue(path.is_symlink())
                path.unlink()
            target.rename(path)

    def test_incompatible_node_never_starts_install_or_build(self):
        (self.root / ".git").mkdir()
        for version in ("18.20.8", "20.18.3", "21.7.3", "22.1.0-rc1", "invalid"):
            for script in ("install.sh", "build.sh"):
                with self.subTest(version=version, script=script):
                    self.trace.write_bytes(b"")
                    err, trace = self.invoke(script, success=False, NODE_VERSION=version)
                    self.assertIn("20.19", err)
                    self.assertNotIn("npm ci", trace)
                    self.assertNotIn("pip ", trace)
                    self.assertEqual((self.dist / "index.html").read_bytes(), b"old")

    def test_compatible_source_build_versions(self):
        for version in ("20.19.0", "22.0.0", "24.24.0", "26.1.0"):
            with self.subTest(version=version):
                self.trace.write_bytes(b"")
                _, trace = self.invoke("build.sh", NODE_VERSION=version)
                self.assertIn("npm run build", trace)

    def test_update_rejects_old_node_before_fast_forward(self):
        # A private file-only upstream. Even a broken guard cannot call systemctl.
        git = shutil.which("git")
        self.assertTrue(git)
        (self.bin / "git").symlink_to(git)
        shutil.copyfile(SCRIPTS / "update.sh", self.root / "scripts/update.sh")
        self.stub(self.root / "scripts/install.sh", "exit 77")
        env = {**self.env, "GIT_CONFIG_NOSYSTEM": "1", "GIT_ALLOW_PROTOCOL": "file"}

        def run(root, *args):
            return subprocess.check_output(
                [git, "-c", "user.name=fixture", "-c", "user.email=test@example.invalid", *args],
                cwd=root, env=env, text=True, timeout=10,
            ).strip()

        self.assertFalse((self.root / ".git").exists())
        run(self.root, "init", "-b", "main", ".")
        self.assertEqual(Path(run(self.root, "rev-parse", "--show-toplevel")).resolve(), self.root.resolve())
        (self.root / "docs").mkdir()
        marker = self.root / "docs/history-writer.txt"
        marker.write_text("ivyea-history-v2")
        run(self.root, "add", "scripts", "docs")
        run(self.root, "commit", "-m", "fixture")
        before = run(self.root, "rev-parse", "HEAD")
        remote = self.base / "upstream"
        run(self.root, "clone", "--no-local", ".", str(remote))
        self.assertEqual(Path(run(remote, "rev-parse", "--show-toplevel")).resolve(), remote.resolve())
        (remote / "docs/change").write_text("new release")
        run(remote, "add", "docs")
        run(remote, "commit", "-m", "candidate")
        run(self.root, "remote", "add", "origin", str(remote))
        run(self.root, "fetch", "origin")
        run(self.root, "branch", "--set-upstream-to=origin/main")
        py = self.root / "server/.venv/bin/python"
        original = py.read_bytes()
        err, trace = self.invoke("update.sh", success=False, NODE_VERSION="20.18.3",
                                 GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="file")
        self.assertEqual(run(self.root, "rev-parse", "HEAD"), before)
        self.assertIn("20.19", err)
        self.assertNotIn("install.sh", trace)
        self.assertEqual(py.read_bytes(), original)
        self.assertEqual((self.dist / "index.html").read_bytes(), b"old")

        for bad in ({"NPM_STATUS": "42"}, {"NPM_VERSION": "10.9.2-rc.1"}):
            with self.subTest(bad=bad):
                self.trace.write_bytes(b"")
                err, trace = self.invoke("update.sh", success=False, NODE_VERSION="22.22.2",
                                         GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="file", **bad)
                self.assertIn("npm --version", trace)
                self.assertIn("npm", err)
                self.assertNotIn("install.sh", trace)
                self.assertEqual(run(self.root, "rev-parse", "HEAD"), before)
                self.assertFalse((self.root / "docs/change").exists())
                self.assertEqual(py.read_bytes(), original)
                self.assertEqual((self.dist / "index.html").read_bytes(), b"old")

    def test_broken_npm_blocks_source_install_and_build(self):
        (self.root / ".git").mkdir()
        for version, status in (("10.9.2", "42"), ("", "0"), ("10", "0"), ("01.2.3", "0"),
                                ("11.1.0-rc.1", "0"), ("11.1.0\nextra", "0")):
            for script in ("install.sh", "build.sh"):
                with self.subTest(script=script, version=version, status=status):
                    self.trace.write_bytes(b"")
                    err, trace = self.invoke(script, success=False, NPM_VERSION=version, NPM_STATUS=status)
                    self.assertIn("npm", err)
                    self.assertIn("npm --version", trace)
                    self.assertNotIn("npm ci", trace)
                    self.assertNotIn("pip ", trace)
                    self.assertEqual((self.dist / "index.html").read_bytes(), b"old")

    def test_fresh_source_without_modules_or_dist(self):
        self.modules.rmdir()
        self.dist.rename(self.base / "old")
        _, trace = self.invoke()
        self.assertIn("npm ci ", trace)
        self.assertEqual((self.dist / "index.html").read_bytes(), b"fresh\n")

    def test_direct_build_uses_ci(self):
        _, trace = self.invoke("build.sh")
        self.assertEqual(trace.splitlines(), ["node --version", "npm --version", "npm ci", "npm run build"])
        self.assertEqual((self.dist / "index.html").read_bytes(), b"fresh\n")

    def test_checkout_and_worktree_rebuild_stale_dist(self):
        git = self.root / ".git"
        for linked in (True, False):
            with self.subTest(linked=linked):
                if linked:
                    git.write_bytes(b"gitdir: fixture\n")
                else:
                    git.mkdir()
                (self.dist / "index.html").write_bytes(b"stale")
                self.trace.write_bytes(b"")
                _, trace = self.invoke()
                self.assertLess(trace.index("npm ci "), trace.index("npm run build"))
                self.assertEqual((self.dist / "index.html").read_bytes(), b"fresh\n")
                if linked:
                    git.unlink()

    def test_ci_failure_stops_build(self):
        (self.root / ".git").mkdir()
        _, trace = self.invoke(success=False, SWITCH="failure")
        self.assertIn("npm ci ", trace)
        self.assertNotIn("npm run build", trace)
        self.assertEqual((self.dist / "index.html").read_bytes(), b"old")

    def test_link_appearing_during_install(self):
        (self.root / ".git").mkdir()
        self.modules.rmdir()
        err, trace = self.invoke(success=False, SWITCH="pip")
        self.assertIn("client/node_modules", err)
        self.assertNotIn("npm ci", trace)
        self.assertFalse((self.shared / "sentinel").exists())

    def test_link_appearing_before_build(self):
        self.dist.rename(self.base / "old")
        err, trace = self.invoke("build.sh", success=False, SWITCH="ci")
        self.assertIn("client/dist", err)
        self.assertNotIn("npm run build", trace)
        self.assertFalse((self.shared / "index.html").exists())

    def test_local_agent_wins_over_existing_cli(self):
        self.stub(self.root / "server/.venv/bin/ivyea", "exit 0")
        bundle = self.base / "bundle"
        bundle.mkdir()
        (bundle / "pyproject.toml").touch()
        _, trace = self.invoke(IVYEA_AGENT_LOCAL=str(bundle), IVYEA_AGENT_AUTO_START="0")
        self.assertIn("pip install -e " + str(bundle), trace)
        self.assertNotIn("service-start", trace)

    def test_prebuilt_without_node_and_unverified_release_refusal(self):
        for name in ("node", "npm"):
            (self.bin / name).unlink()
        for response, override, ref in (
            ("", "", None),
            ('{"tag_name":"main"}', "", None),
            ('{"tag_name":"v1.18.0"}', "", "v1.18.0"),
            ("", "explicit", "explicit"),
        ):
            with self.subTest(response=response, override=override):
                self.trace.write_bytes(b"")
                _, trace = self.invoke(RELEASE=response, IVYEA_AGENT_REF=override, success=ref is not None)
                if ref:
                    self.assertIn(f"pip install git+https://github.com/Hector-xue/ivyea-agent.git@{ref}\n", trace)
                else:
                    self.assertNotIn("pip install git+", trace)
                self.assertNotIn("ivyea-agent.git@v1.17.1", trace)
                self.assertEqual("curl " in trace, not override)
                self.assertEqual((self.dist / "index.html").read_bytes(), b"old")


class ContainerInputs(unittest.TestCase):
    def test_container_components_checked_before_build_tools_leave(self):
        import re

        recipe = (SCRIPTS.parent / "Dockerfile").read_text(encoding="utf-8")
        # Match and slice the same normalized text, even in long multiline stages.
        recipe = recipe.replace(chr(92) + chr(10), " ")
        run = re.search(
            r"^RUN --mount=type=bind,from=python-build,source=/opt/build-tools,target=/opt/build-tools,ro\s+"
            r"PYTHONPATH=/opt/build-tools/lib/python3\.12/site-packages "
            r"python -B scripts/dependency_contract\.py --installed linux --container$",
            recipe, re.M,
        )
        self.assertIsNotNone(run)
        self.assertIn("COPY scripts/dependency_contract.py", recipe[:run.start()])
        self.assertIn("assert all(u.find_spec(n) is None", recipe[run.end():])
        self.assertIn("RUN python scripts/dependency_contract.py --installed linux\n", recipe[run.end():])

    def test_lock_check_survives_release_staging(self):
        import re

        root = SCRIPTS.parent
        recipe = (root / "Dockerfile").read_text(encoding="utf-8")
        workflow = (root / ".github/workflows/release.yml").read_text(encoding="utf-8")
        excluded = set(re.findall(r"--exclude='([^']+)'", workflow))
        self.assertIn("docs/qa-audit", excluded)
        self.assertIn("RUN python ", recipe)
        self.assertIn("libatomic1", recipe)
        self.assertIn("COPY server/app/core/browser_driver.py", recipe)
        self.assertNotIn("ARG IVYEA_AGENT_REF=", recipe)
        self.assertIn("IVYEA_AGENT_REF:", (root / "docker-compose.yml").read_text())
        self.assertNotIn("git config --global", (SCRIPTS / "install.sh").read_text())
        run = re.search(r"^RUN python (\S+dependency_contract\.py) --installed linux$", recipe, re.M)
        self.assertIsNotNone(run)
        check = Path(run.group(1))
        previous = recipe[:run.start()]
        self.assertIn(f"COPY {check.as_posix()} ./{check.as_posix()}", previous)
        self.assertIn("COPY server/locks/ ./server/locks/", previous)
        for file in [check, *(Path("server/locks") / f"{name}-312.txt" for name in ("linux", "windows", "macos"))]:
            self.assertTrue((root / file).is_file(), file)
            for parent in (file, *file.parents):
                self.assertNotIn(parent.as_posix(), excluded)
        for target in ("--wheels", "--installed windows", "--installed macos"):
            self.assertIn(f"python {check.as_posix()} {target}", workflow)


class WindowsInstaller(unittest.TestCase):
    def test_windows_password_pipe_encodings(self):
        import base64
        import bcrypt
        import re

        source = (SCRIPTS / "install.ps1").read_text(encoding="utf-8-sig")
        code = re.search(r'(?m)^\s*\$PwHash = \$PwBytes \| & \$VenvPy -c "([^"]+)"', source)
        self.assertIsNotNone(code)
        sample = "临时 password 🟢".encode()
        for prefix in (b"", b"\xef\xbb\xbf"):
            with self.subTest(bom=bool(prefix)):
                result = subprocess.run(
                    [sys.executable, "-IB", "-c", code.group(1)],
                    input=prefix + base64.b64encode(sample) + b"\r\n",
                    capture_output=True, check=True, timeout=15,
                )
                self.assertTrue(bcrypt.checkpw(sample, result.stdout.strip()))
                self.assertNotIn(sample, result.stdout)
        bad = subprocess.run(
            [sys.executable, "-IB", "-c", code.group(1)],
            input=b"!!!not-a-password!!!", capture_output=True, timeout=15,
        )
        self.assertNotEqual(bad.returncode, 0)
        self.assertFalse(bad.stdout)

    def test_single_verified_agent_start(self):
        source = (SCRIPTS / "install.ps1").read_text(encoding="utf-8-sig")
        self.assertEqual(source.count("$go = Read-Host"), 1)
        self.assertEqual(source.count(" self service-start "), 1)
        version = source.index(r"elseif ($IvyeaAgentRef -cmatch '^v[0-9]+\.[0-9]+\.[0-9]+$') {")
        check = source.index("& $VenvPy -m pip check", version)
        self.assertLess(source.index("Installed Agent tag mismatch.", version), check)
        guard = source.index("$env:IVYEA_AGENT_AUTO_START -ne '0'", check)
        self.assertLess(guard, source.index(" self service-start "))
        self.assertLess(source.index(" self service-start "), source.index("$go = Read-Host"))
        if os.name == "nt":
            subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                 "$e=$null; [Management.Automation.Language.Parser]::ParseFile("
                 "(Resolve-Path install.ps1), [ref]$null, [ref]$e) | Out-Null; if ($e.Count) {exit 1}"],
                cwd=SCRIPTS, check=True, timeout=20,
            )

    def test_powershell_guard_positions_and_release_ref(self):
        source = (SCRIPTS / "install.ps1").read_text(encoding="utf-8-sig")
        self.assertIn('$npmVersion = & npm --version', source)
        self.assertIn('--only-binary=:all: --require-hashes', source)
        self.assertIn('browser_driver.py', source)
        self.assertNotIn("回退在线 pip", source)
        self.assertIn('$LASTEXITCODE -eq 0 -and $npmVersion -is [string] -and $npmVersion -match', source)
        checks = [i for i, line in enumerate(source.splitlines()) if line == "Assert-LocalClientPaths"]
        self.assertEqual(len(checks), 3)
        for command in ("winget install", "-m pip install", "-m venv"):
            self.assertLess(checks[0], source[: source.index(command)].count("\n"))
        self.assertIn("Assert-LocalClientPaths\n& npm ci", source)
        self.assertIn("Assert-LocalClientPaths\n& npm run build", source)
        self.assertIn(r'Test-Path -LiteralPath "$RepoRoot\.git"', source)
        self.assertIn("::ReparsePoint", source)
        self.assertIn("[System.IO.DirectoryNotFoundException]", source)
        for relative in (
            "client",
            r"client\node_modules",
            r"client\dist",
            r"client\dist\assets",
            r"client\dist\index.html",
        ):
            self.assertIn(f'"{relative}"', source.split("# 预构建发行包")[0])
        for script in ("install.ps1", "install-components.ps1"):
            source = (SCRIPTS / script).read_text(encoding="utf-8-sig")
            self.assertLess(source.index("$env:IVYEA_AGENT_REF"), source.index("releases/latest"))
            self.assertNotIn('$IvyeaAgentRef = "v1.17.1"', source)
            self.assertIn("Cannot verify IvyeaAgent release", source)
            self.assertNotIn('$IvyeaAgentRef = "main"', source)

    @unittest.skipUnless(os.name == "nt", "requires native Windows junctions")
    def test_native_windows_junctions(self):
        # Run only the guard, never winget, pip, npm or later installer steps.
        source = (SCRIPTS / "install.ps1").read_text(encoding="utf-8-sig")
        guard = source[source.index("function Assert-LocalClientPaths") : source.index("\nAssert-LocalClientPaths\n")]
        command = (
            """
            $ErrorActionPreference = 'Stop'
            $RepoRoot = (Get-Location).Path
        """
            + guard
            + r"""
            New-Item -ItemType Directory -Path shared | Out-Null
            foreach ($path in @('client', 'client\node_modules', 'client\dist', 'client\dist\assets')) {
                Assert-LocalClientPaths
                New-Item -ItemType Junction -Path $path -Target "$RepoRoot\shared" | Out-Null
                $blocked = $false
                try { Assert-LocalClientPaths }
                catch {
                    if (-not $_.Exception.Message.Contains($path)) { throw }
                    $blocked = $true
                }
                if (-not $blocked) { throw "unprotected junction $path" }
                [System.IO.Directory]::Delete("$RepoRoot\$path")
                New-Item -ItemType Directory -Path $path | Out-Null
            }
            Assert-LocalClientPaths
        """
        )
        with tempfile.TemporaryDirectory() as fixture:
            subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                cwd=fixture,
                stdin=subprocess.DEVNULL,
                check=True,
                timeout=20,
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
