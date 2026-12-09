"""Self-tests of the CI workflow, the container runner and the shell lint helper (stream E).

The workflow's step scripts are extracted from .github/workflows/ci.yml and executed here, so
the tag/VERSION check, the mandoc step and the render-config guard are tested, not just read.
run.sh and entry.sh are driven with recording fakes of docker and python3.
"""

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from helpers import shellfiles

REPO = Path(__file__).resolve().parents[2]
WORKFLOW = REPO / ".github" / "workflows" / "ci.yml"
CONTAINER = REPO / "tests" / "container"
REQUIRED_PACKAGES = ("bash tcsh python3 python3-pyyaml python3-pytest krb5-workstation gnupg2 git "
                     "openssh-clients util-linux coreutils procps-ng diffutils findutils which").split()


@pytest.fixture(scope="module")
def jobs():
    return yaml.safe_load(WORKFLOW.read_text())["jobs"]


def step_script(job, needle):
    for step in job["steps"]:
        if needle in str(step.get("name", "")) + str(step.get("run", "")):
            return step["run"]
    raise AssertionError("no step mentioning %r" % needle)


def run_step(script, cwd, env=None):
    """Run a workflow step the way GitHub does (bash -e -o pipefail)."""
    bash = shutil.which("bash") or "/bin/bash"
    full_env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(cwd)}
    full_env.update(env or {})
    proc = subprocess.run([bash, "--noprofile", "--norc", "-e", "-o", "pipefail", "-c", script], cwd=str(cwd),
                          env=full_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return proc.returncode, proc.stdout.decode(), proc.stderr.decode()


def write_exe(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)
    return path


# --- workflow ------------------------------------------------------------------------------------

def test_triggers():
    data = yaml.safe_load(WORKFLOW.read_text())
    on = data.get("on", data.get(True))  # YAML 1.1 reads the key "on" as true
    assert set(on) >= {"push", "pull_request"}
    assert "v*" in on["push"]["tags"]
    assert data["permissions"] == {"contents": "read"}


def test_unit_job(jobs):
    job = jobs["unit"]
    assert job["runs-on"].startswith("ubuntu")
    assert job["strategy"]["matrix"]["python"] == ["3.9", "3.12"]
    text = json.dumps(job)
    assert "tcsh dash" in text and "python -m pytest" in text
    assert '\\"PyYAML>=5.4\\" \\"pytest>=7\\"' in text, "stdlib + PyYAML only (and pytest)"
    # Shell behaviour runs on the targets (EL containers) and macOS; ubuntu runs tests/unit (stream X).
    assert step_script(job, "python -m pytest").split()[-1] == "tests/unit"


def test_every_action_is_pinned_by_sha():
    """Mu2e org policy: every "uses:" names a full 40-hex commit."""
    import re
    uses = re.findall(r"^\s*-?\s*uses:\s*(\S+)", WORKFLOW.read_text(), re.MULTILINE)
    assert uses and all(re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", u) for u in uses), uses


def test_macos_job(jobs):
    job = jobs["macos-smoke"]
    assert job["runs-on"].startswith("macos")
    assert 'not slow' in step_script(job, "python -m pytest")


def test_container_jobs(jobs):
    job = jobs["container"]
    assert job["strategy"]["matrix"]["target"] == ["alma9", "alma10"]
    assert "tests/container/run.sh ${{ matrix.target }}" in step_script(job, "run.sh")


def test_shellcheck_job_covers_the_required_trees(jobs):
    script = step_script(jobs["shellcheck"], "shellfiles.py")
    for tree in ("runtime", "home", "share/remote", "tests/fakes"):
        assert " %s" % tree in script, tree
    assert "--shellcheck" in script


def test_render_config_step(jobs, tmp_path):
    script = step_script(jobs["render-config"], "render-config.py")
    rc, out, _ = run_step(script, tmp_path)
    assert rc == 0 and "does not exist yet; skipped" in out
    write_exe(tmp_path / "tools" / "render-config.py",
              "import sys\nsys.exit(0 if sys.argv[1:] == ['--check'] else 2)\n")
    pybin = tmp_path / "pybin"
    pybin.mkdir()
    os.symlink(sys.executable, str(pybin / "python"))
    env = {"PATH": "%s:%s" % (pybin, os.environ.get("PATH", ""))}
    assert run_step(script, tmp_path, env)[0] == 0
    (tmp_path / "tools" / "render-config.py").write_text("import sys\nsys.exit(1)\n")
    assert run_step(script, tmp_path, env)[0] == 1, "a stale rendering fails the job"


def test_mandoc_step(jobs, tmp_path):
    script = step_script(jobs["mandoc"], "mandoc -T lint")
    rc, out, _ = run_step(script, tmp_path)
    assert rc == 0 and "no man pages" in out
    if not shutil.which("mandoc"):
        pytest.skip("mandoc not installed here")
    page = tmp_path / "man" / "man1" / "x.1"
    page.parent.mkdir(parents=True)
    page.write_text(".Dd December 8, 2026\n.Dt X 1\n.Os\n.Sh NAME\n.Nm x\n.Nd example\n")
    assert run_step(script, tmp_path)[0] == 0
    page.write_text(".Dd December 8, 2026\n.Dt X 1\n.Os\n.Sh NAME\n.Nm x\n.Nd example\n.Bl -tag\n")
    assert run_step(script, tmp_path)[0] != 0, "a mandoc warning fails the job"


@pytest.mark.parametrize("tag, version, ok", [
    ("v1.2.3", "1.2.3\n", True),
    ("v0.9.0", "0.9.0", True),
    ("v1.2.3", "1.2.4\n", False),
    ("v1.2", "1.2\n", False),
    ("v1.2.3-rc1", "1.2.3-rc1\n", False),
])
def test_tag_version_step(jobs, tmp_path, tag, version, ok):
    job = jobs["tag-version"]
    assert job["if"] == "startsWith(github.ref, 'refs/tags/v')"
    (tmp_path / "VERSION").write_text(version)
    rc, out, _ = run_step(step_script(job, "VERSION"), tmp_path, {"GITHUB_REF_NAME": tag})
    assert (rc == 0) == ok, out


def test_repository_version_is_strict():
    assert __import__("re").match(r"^\d+\.\d+\.\d+$", (REPO / "VERSION").read_text().strip())


def test_everything_that_names_the_version_agrees_with_version():
    """VERSION is the one source: the INTERFACES 11 rule (X.Y.Z plus trailing newlines only), pyproject's
    dynamic version and CMake's project() read the file; every man page names it in .TH; CHANGELOG has a
    dated section for it."""
    re = __import__("re")
    raw = (REPO / "VERSION").read_text()
    version = raw.rstrip("\n")
    assert re.fullmatch(r"\d+\.\d+\.\d+", version) and raw == version + "\n", repr(raw)
    pyproject = (REPO / "pyproject.toml").read_text()
    assert re.search(r'^dynamic = \["version"\]$', pyproject, re.M)
    assert re.search(r'^version = \{file = "VERSION"\}$', pyproject, re.M)
    cmake = (REPO / "CMakeLists.txt").read_text()
    assert 'file(STRINGS "${CMAKE_CURRENT_SOURCE_DIR}/VERSION" MU2EDAQ_VERSION' in cmake
    assert "VERSION ${MU2EDAQ_VERSION}" in cmake
    pages = sorted((REPO / "man").glob("man*/*.[1-9]"))
    assert pages
    for page in pages:
        th = [line for line in page.read_text().splitlines() if line.startswith(".TH ")]
        assert len(th) == 1 and '"mu2edaq-bootstrap %s"' % version in th[0], (page.name, th)
    assert re.search(r"^## \[%s\] - \d{4}-\d{2}-\d{2}$" % re.escape(version),
                     (REPO / "CHANGELOG.md").read_text(), re.M)


# --- container files -------------------------------------------------------------------------------

@pytest.mark.parametrize("target", ["alma9", "alma10"])
def test_dockerfiles(target):
    text = (CONTAINER / ("Dockerfile.%s" % target)).read_text()
    assert "FROM almalinux:%s\n" % target[4:] in text
    install = text.split("dnf -y install --allowerasing", 1)[1].split("&&", 1)[0].split()
    for pkg in REQUIRED_PACKAGES:
        assert pkg in install, pkg
    assert "for pkg in dash ShellCheck mandoc" in text
    assert "ENV MU2EDAQ_TEST_CONTAINER=%s" % target in text
    assert "\nUSER dfbuild\n" in text and "useradd --create-home" in text
    assert "--mount=type=secret,id=extra_ca" in text
    assert "rm -f /etc/pki/ca-trust/source/anchors/mu2edaq-build-ca.pem" in text, "the CA does not persist"


@pytest.fixture
def fake_docker(tmp_path):
    """A docker that records each invocation as a JSON line and exits $FAKE_DOCKER_RUN_RC on run."""
    log = tmp_path / "docker.log"
    exe = write_exe(tmp_path / "bin" / "docker", "#!/bin/sh\n"
                    "%s -c 'import json,sys; open(sys.argv[1], \"a\").write(json.dumps(sys.argv[2:]) + \"\\n\")' "
                    "\"$FAKE_DOCKER_LOG\" \"$@\"\n"
                    "[ \"$1\" = run ] && exit \"${FAKE_DOCKER_RUN_RC:-0}\"\nexit 0\n" % sys.executable)
    env = {"PATH": "/usr/bin:/bin", "MU2EDAQ_DOCKER": str(exe), "FAKE_DOCKER_LOG": str(log)}

    def calls():
        return [json.loads(l) for l in log.read_text().splitlines()] if log.exists() else []
    return env, calls


def runsh(args, env):
    proc = subprocess.run([str(CONTAINER / "run.sh")] + args, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE)
    return proc.returncode, proc.stdout.decode(), proc.stderr.decode()


def test_run_sh_usage(fake_docker):
    env, calls = fake_docker
    assert runsh([], env)[0] == 2
    assert runsh(["alma8"], env)[0] == 2
    rc, out, _ = runsh(["--help"], env)
    assert rc == 0 and "usage: tests/container/run.sh {alma9|alma10}" in out
    assert runsh(["alma9"], dict(env, MU2EDAQ_DOCKER="/nonexistent/docker"))[0] == 4
    assert runsh(["alma9"], dict(env, MU2EDAQ_TEST_CA_FILE="/nonexistent.pem"))[0] == 2
    assert calls() == []


def test_run_sh_builds_then_runs_with_pytest_args(fake_docker):
    env, calls = fake_docker
    rc, _, err = runsh(["alma10", "-x", "-k", "two words"], dict(env, FAKE_DOCKER_RUN_RC="5"))
    assert rc == 5, "run.sh exits with the container's (pytest's) status"
    build, run = calls()
    assert build[:5] == ["build", "-t", "mu2edaq-bootstrap-test:alma10", "-f", str(CONTAINER / "Dockerfile.alma10")]
    assert build[-1] == str(CONTAINER) and "--secret" not in build
    assert run[:4] == ["run", "--rm", "--init", "--network"] and run[4] == "none"
    assert run[5:7] == ["-v", "%s:/src:ro" % REPO]
    assert run[7:] == ["mu2edaq-bootstrap-test:alma10", "/bin/sh", "/src/tests/container/entry.sh",
                       "-x", "-k", "two words"]


def test_run_sh_options(fake_docker, tmp_path):
    env, calls = fake_docker
    ca = tmp_path / "ca.pem"
    ca.write_text("-----BEGIN CERTIFICATE-----\n")
    env = dict(env, MU2EDAQ_TEST_CA_FILE=str(ca), MU2EDAQ_TEST_PLATFORM="linux/amd64",
               MU2EDAQ_TEST_NETWORK="bridge", MU2EDAQ_TEST_IMAGE="img")
    assert runsh(["alma9"], env)[0] == 0
    build, run = calls()
    assert ["--secret", "id=extra_ca,src=%s" % ca] == build[5:7]
    assert ["--platform", "linux/amd64"] == build[7:9]
    assert run[3:5] == ["--network", "bridge"] and run[7:10] == ["--platform", "linux/amd64", "img:alma9"]
    assert runsh(["alma9"], dict(env, MU2EDAQ_TEST_NO_BUILD="1"))[0] == 0
    assert [c[0] for c in calls()] == ["build", "run", "run"]


def test_entry_sh_copies_snapshots_and_runs_pytest(tmp_path):
    src, work = tmp_path / "src", tmp_path / "work"
    for rel in ("pytest.ini", "tests/test_x.py", "runtime/bin/tool", "venv/bin/python", ".git",
                "tests/__pycache__/x.pyc", "runs/r1/plan.json"):
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_text("x\n")
    (src / "runtime/bin/tool").chmod(0o755)
    work.mkdir()
    record = tmp_path / "python3.json"
    pybin = tmp_path / "pybin"
    write_exe(pybin / "python3", "#!/bin/sh\n"
              "if [ \"$1\" = --version ]; then echo 'Python 3.x'; exit 0; fi\n"
              "%s -c 'import json,os,sys; json.dump({\"argv\": sys.argv[2:], \"cwd\": os.getcwd(), "
              "\"shells\": os.environ.get(\"MU2EDAQ_TEST_REQUIRE_SHELLS\")}, open(sys.argv[1], \"w\"))' "
              "\"%s\" \"$@\"\nexit 7\n" % (sys.executable, record))
    env = {"PATH": "%s:/usr/bin:/bin" % pybin, "HOME": str(tmp_path), "MU2EDAQ_SRC": str(src),
           "MU2EDAQ_WORK": str(work), "MU2EDAQ_TEST_CONTAINER": "alma9"}
    proc = subprocess.run(["/bin/sh", str(CONTAINER / "entry.sh"), "-q", "tests/unit"], env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.returncode == 7, proc.stderr.decode()
    got = json.loads(record.read_text())
    assert got["argv"] == ["-m", "pytest", "-p", "no:cacheprovider", "-q", "tests/unit"]
    assert os.path.realpath(got["cwd"]) == os.path.realpath(str(work))
    assert got["shells"].split()[:4] == ["bash", "sh", "posix", "tcsh"]
    assert (work / "pytest.ini").is_file() and (work / "tests/test_x.py").is_file()
    assert stat.S_IMODE((work / "runtime/bin/tool").stat().st_mode) & 0o111
    for gone in ("venv", "tests/__pycache__", "runs"):
        assert not (work / gone).exists(), gone
    if shutil.which("git"):
        log = subprocess.run(["git", "log", "--format=%s"], cwd=str(work), stdout=subprocess.PIPE).stdout.decode()
        assert log.startswith("test snapshot of ")
    assert "entry.sh: alma9" in proc.stderr.decode()


def test_entry_sh_without_mount(tmp_path):
    proc = subprocess.run(["/bin/sh", str(CONTAINER / "entry.sh")], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env={"PATH": "/usr/bin:/bin", "MU2EDAQ_SRC": str(tmp_path / "missing")})
    assert proc.returncode == 4 and b"is not mounted" in proc.stderr


# --- shell lint helper -----------------------------------------------------------------------------

def test_shellfiles_dialects(tmp_path):
    files = {
        "home/profile": "", "home/bashrc": "", "home/cshrc": "", "home/login": "", "home/gitconfig.in": "",
        "runtime/init/bash.sh.in": "", "runtime/init/csh.csh.in": "", "runtime/sh.d/10-path.sh": "",
        "runtime/sh.d/50-aliases.bash": "", "runtime/csh.d/10-path.csh": "",
        "runtime/libexec/mu2edaq-tail": "#!/bin/bash\n", "runtime/libexec/mu2edaq-session": "#!/bin/sh\n",
        "runtime/bin/mu2edaq-dotfiles": "#!/usr/bin/env sh\n", "runtime/generated/config.tsv": "a\tb\n",
        "share/remote/probe": "#!/bin/dash\n", "share/remote/tool.py": "#!/usr/bin/env python3\n",
        "tests/fixtures/profile": "",
    }
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    got = {str(f.relative_to(tmp_path)): d for d, f in shellfiles.classify(["home", "runtime", "share", "tests",
                                                                             "nonexistent"], tmp_path)}
    assert got == {
        "home/profile": "sh", "home/bashrc": "sh", "home/cshrc": "csh", "home/login": "csh",
        "runtime/init/bash.sh.in": "sh", "runtime/init/csh.csh.in": "csh", "runtime/sh.d/10-path.sh": "sh",
        "runtime/sh.d/50-aliases.bash": "bash", "runtime/csh.d/10-path.csh": "csh",
        "runtime/libexec/mu2edaq-tail": "bash", "runtime/libexec/mu2edaq-session": "sh",
        "runtime/bin/mu2edaq-dotfiles": "sh", "share/remote/probe": "sh",
    }


def _shellcheck():
    return os.environ.get("SHELLCHECK") or shutil.which("shellcheck") or (
        "/opt/homebrew/bin/shellcheck" if os.access("/opt/homebrew/bin/shellcheck", os.X_OK) else None)


def test_shellfiles_runs_shellcheck(tmp_path):
    sc = _shellcheck()
    if not sc:
        pytest.skip("shellcheck not installed")
    (tmp_path / "runtime" / "sh.d").mkdir(parents=True)
    good = tmp_path / "runtime" / "sh.d" / "10-good.sh"
    good.write_text('x=1\nprintf "%s\\n" "$x"\n')
    (tmp_path / "runtime" / "csh.d").mkdir()
    (tmp_path / "runtime" / "csh.d" / "10-good.csh").write_text("set x = 1\n")
    args = ["--root", str(tmp_path), "--shellcheck", "--shellcheck-bin", sc, "runtime"]
    assert shellfiles.main(args) == 0
    (tmp_path / "runtime" / "sh.d" / "20-bashism.sh").write_text('[[ -n "$HOME" ]] && echo yes\n')
    assert shellfiles.main(args) == 1, "a bashism in a *.sh file must fail (POSIX dialect enforced)"


def test_harness_shell_files_are_shellcheck_clean():
    sc = _shellcheck()
    if not sc:
        pytest.skip("shellcheck not installed")
    assert shellfiles.main(["--shellcheck", "--shellcheck-bin", sc, "tests/fakes", "tests/container"]) == 0


def test_harness_shell_files_parse_under_dash_and_posix_bash():
    files = [f for d, f in shellfiles.classify(["tests/fakes", "tests/container"], REPO) if d == "sh"]
    assert len(files) >= 15
    for shell in (shutil.which("dash"), "/bin/sh"):
        if not shell:
            continue
        for f in files:
            proc = subprocess.run([shell, "-n", str(f)], stderr=subprocess.PIPE)
            assert proc.returncode == 0, (shell, f, proc.stderr.decode())
