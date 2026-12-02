"""Import a project from GitHub: paste the repository URL, AEGIS downloads it, detects how to install,
run and test it, and writes the aegis-project.json used by the Studio.

  python -m src.studio --github https://github.com/usuario/repositorio

Accepted URLs: https://github.com/o/r, https://github.com/o/r.git, https://github.com/o/r/tree/<branch>[/<subfolder>],
github.com/o/r, git@github.com:o/r.git and o/r. Private repositories work with the git credentials of
this computer (git clone) or with the GITHUB_TOKEN environment variable (zip download).

The project is downloaded into runtime/github/<owner>__<repo>. The original repository is never changed:
AEGIS edits, tests and runs copies. Telemetry comes from the AEGIS proxy in front of the service, so the
project does not need to write logs in any special format.
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from aegis.ui import say

NAME = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
REF = re.compile(r"^[A-Za-z0-9_./-]{1,200}$")
MAX_ZIP_BYTES = 200 * 1024 * 1024
MAX_FILES = 20_000
WINDOW_S = 3
TRAFFIC_WINDOWS = 30


@dataclass(frozen=True)
class Repo:
    owner: str
    name: str
    ref: str | None = None
    subdir: str | None = None

    @property
    def slug(self) -> str:
        return f"{self.owner}/{self.name}"

    @property
    def url(self) -> str:
        return f"https://github.com/{self.owner}/{self.name}"

    @property
    def folder(self) -> str:
        return f"{self.owner}__{self.name}" + (f"__{re.sub(r'[^A-Za-z0-9_.-]', '-', self.ref)}" if self.ref else "")


def parse_url(text: str) -> Repo:
    """Turns what the user pasted into owner/name/ref. Raises ValueError with a message for people."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Cole a URL de um repositório do GitHub.")
    s = text.strip()
    ssh = re.match(r"^git@github\.com:([^/]+)/([^/]+?)(?:\.git)?/?$", s)
    if ssh:
        parts, ref, subdir = [ssh[1], ssh[2]], None, None
    else:
        s = re.sub(r"^(?:https?://)?(?:www\.)?", "", s, flags=re.I).split("#")[0].split("?")[0].rstrip("/")
        if s.lower().startswith("github.com/"):
            s = s[len("github.com/"):]
        elif "/" in s and "." in s.split("/")[0]:
            raise ValueError("Use um endereço do github.com.")
        parts = s.split("/")
        if len(parts) < 2:
            raise ValueError("Informe dono e repositório, por exemplo https://github.com/usuario/projeto.")
        ref = subdir = None
        if len(parts) >= 4 and parts[2] in {"tree", "commit"}:
            ref, subdir = parts[3], "/".join(parts[4:]) or None
        elif len(parts) > 2 and parts[2] not in {"", "tree"}:
            raise ValueError("Use a URL da página principal do repositório (ou de um branch em /tree/<branch>).")
        parts = parts[:2]
    owner, name = parts[0], re.sub(r"\.git$", "", parts[1])
    if not NAME.match(owner) or not NAME.match(name) or name in {".", ".."}:
        raise ValueError("A URL não parece ser de um repositório do GitHub.")
    if ref is not None and (not REF.match(ref) or ".." in ref.split("/")):
        raise ValueError("O branch informado na URL tem caracteres inválidos.")
    if subdir is not None and (not REF.match(subdir) or ".." in subdir.split("/")):
        raise ValueError("A pasta informada na URL tem caracteres inválidos.")
    return Repo(owner, name, ref, subdir)


# ---------------------------------------------------------------- download
def _run_git(args, cwd=None, timeout=300):
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    return subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout,
                          encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)


def _clone(repo: Repo, dest: Path, log):
    args = ["clone", "--depth", "1", "--quiet"] + (["--branch", repo.ref] if repo.ref else []) + [repo.url + ".git", str(dest)]
    log(f"$ git clone --depth 1 {repo.url}" + (f" (branch {repo.ref})" if repo.ref else ""))
    result = _run_git(args)
    if result.returncode != 0:
        shutil.rmtree(dest, ignore_errors=True)
        detail = (result.stderr or "").strip().splitlines()
        raise ValueError("O git não conseguiu baixar o repositório. Confira a URL e, se ele for privado, "
                         "o acesso desta máquina ao GitHub." + (f" ({detail[-1][:200]})" if detail else ""))
    head = _run_git(["rev-parse", "HEAD"], cwd=dest, timeout=30)
    return head.stdout.strip() or None


def safe_extract(data: bytes, dest: Path):
    """Extract a GitHub zipball (single top-level folder) refusing absolute paths, '..', links and zip bombs."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        infos = archive.infolist()
        if len(infos) > MAX_FILES:
            raise ValueError(f"O repositório tem mais de {MAX_FILES} arquivos.")
        if sum(i.file_size for i in infos) > MAX_ZIP_BYTES:
            raise ValueError("O repositório descompactado passa de 200 MB.")
        dest.mkdir(parents=True)
        root = dest.resolve()
        for info in infos:
            parts = PurePosixPath(info.filename.replace("\\", "/")).parts
            if len(parts) <= 1:
                continue
            rel = PurePosixPath(*parts[1:])
            if rel.is_absolute() or ".." in rel.parts or ":" in info.filename:
                raise ValueError("O arquivo zip contém caminhos inválidos.")
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                continue  # symbolic link: skipped
            target = (root / rel).resolve()
            if not target.is_relative_to(root):
                raise ValueError("O arquivo zip contém caminhos inválidos.")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as src, target.open("wb") as out:
                shutil.copyfileobj(src, out)


def _download_zip(repo: Repo, dest: Path, log, opener=urlopen):
    url = f"https://api.github.com/repos/{repo.slug}/zipball" + (f"/{repo.ref}" if repo.ref else "")
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "aegis-github-import"}
    if os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    log(f"$ baixando {repo.url} (zip, git não encontrado)")
    try:
        with opener(Request(url, headers=headers), timeout=120) as response:
            data = response.read(MAX_ZIP_BYTES + 1)
    except HTTPError as exc:
        hint = " Ele é privado? Defina GITHUB_TOKEN ou instale o git." if exc.code in {401, 403, 404} else ""
        raise ValueError(f"O GitHub respondeu HTTP {exc.code} para {repo.slug}.{hint}") from exc
    except URLError as exc:
        raise ValueError(f"Sem acesso ao GitHub: {exc.reason}") from exc
    if len(data) > MAX_ZIP_BYTES:
        raise ValueError("O arquivo do repositório passa de 200 MB.")
    safe_extract(data, dest)
    return None


def fetch(repo: Repo, base: Path, log=say, refresh=False) -> tuple[Path, str | None]:
    """Downloads the repository into base/<owner>__<repo>. Reuses an earlier download unless refresh."""
    dest = Path(base) / repo.folder
    if dest.is_dir() and not refresh:
        log(f"Usando o download anterior em {dest.name}. Para baixar de novo, use --atualizar.")
        head = _run_git(["rev-parse", "HEAD"], cwd=dest, timeout=30) if (dest / ".git").exists() and shutil.which("git") else None
        return dest, (head.stdout.strip() if head and head.returncode == 0 else None)
    if dest.exists():
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    commit = _clone(repo, dest, log) if shutil.which("git") else _download_zip(repo, dest, log)
    log(f"✓ repositório baixado em {dest}")
    return dest, commit


# ---------------------------------------------------------------- detection
def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _read(path: Path, limit=200_000) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""


ROUTE = re.compile(r"""(?:@\w+\.(?:route|get)|\b(?:app|router)\.get|path)\(\s*["'](/[A-Za-z0-9_./-]*)["']""")


def discover_routes(root: Path, limit=8) -> list[str]:
    """Static GET routes found in the code (Flask/FastAPI decorators, Express app.get, Django path)."""
    found = []
    for path in sorted(root.rglob("*")):
        if len(found) >= limit * 4:
            break
        if path.suffix not in {".py", ".js", ".ts", ".mjs", ".cjs"} or any(
                p in {"node_modules", ".git", ".venv", "venv", "tests", "test", "__tests__"} for p in path.parts):
            continue
        for route in ROUTE.findall(_read(path)):
            if route not in found and ":" not in route and "<" not in route and "{" not in route:
                found.append(route)
    routes = ["/"] + [r for r in found if r != "/"]
    return routes[:limit]


def _python_app(root: Path):
    """(kind, module) for a FastAPI/Flask object called app in a usual entry file."""
    for rel in ("main.py", "app.py", "app/main.py", "src/main.py", "src/app.py", "api/main.py", "server.py"):
        text = _read(root / rel)
        if not text:
            continue
        module = rel[:-3].replace("/", ".")
        if module.startswith("src."):
            module = module[4:]
        if re.search(r"^\s*app\s*=\s*FastAPI\(", text, re.M):
            return "fastapi", module, rel
        if re.search(r"^\s*app\s*=\s*Flask\(", text, re.M):
            return "flask", module, rel
        if "__main__" in text:
            return "script", module, rel
    return None, None, None


def _has_python_tests(root: Path) -> bool:
    if (root / "tests").is_dir() or (root / "test").is_dir():
        return True
    return any(p.name.startswith("test_") or p.name.endswith("_test.py") for p in root.glob("*.py"))


def detect(root: Path) -> dict:
    """Best-effort guess of install/run/tests commands. Everything is written to the config for review."""
    root = Path(root)
    notes, install = [], []
    cfg = {"stack": "desconhecida", "install": [], "run": None, "tests": None, "pythonpath": []}
    package = root / "package.json"
    if package.is_file():
        try:
            pkg = json.loads(_read(package))
        except json.JSONDecodeError:
            pkg = {}
        scripts = pkg.get("scripts") or {}
        pm = "pnpm" if (root / "pnpm-lock.yaml").exists() else "yarn" if (root / "yarn.lock").exists() else "npm"
        cfg["stack"] = "Node.js"
        if pm == "npm":
            install.append(["npm", "ci" if (root / "package-lock.json").exists() else "install", "--no-audit", "--no-fund"])
        else:
            install.append([pm, "install"])
        if "start" in scripts:
            cfg["run"] = [pm, "start"] if pm != "npm" else ["npm", "start"]
        elif "dev" in scripts:
            cfg["run"] = [pm, "run", "dev"]
        elif pkg.get("main") or (root / "index.js").exists() or (root / "server.js").exists():
            main = pkg.get("main") or ("server.js" if (root / "server.js").exists() else "index.js")
            cfg["run"] = ["node", main]
        test = scripts.get("test", "")
        if test and "no test specified" not in test:
            cfg["tests"] = [pm, "test"]
        notes.append("O serviço recebe a porta pela variável PORT (padrão em Express, Next.js e afins).")
    elif any((root / f).exists() for f in ("requirements.txt", "pyproject.toml", "setup.py", "manage.py", "Pipfile")) \
            or any(root.glob("*.py")):
        cfg["stack"] = "Python"
        venv = ["{python}", "-m", "venv", ".venv"]
        pip = ["{venv}", "-m", "pip", "install", "--disable-pip-version-check", "-q"]
        install.append(venv)
        reqs = _read(root / "requirements.txt").lower()
        if (root / "requirements.txt").is_file():
            install.append(pip + ["-r", "requirements.txt"])
        elif (root / "pyproject.toml").is_file() or (root / "setup.py").is_file():
            install.append(pip + ["."])
            notes.append("O pacote é instalado no ambiente do AEGIS; a cópia em teste tem prioridade via PYTHONPATH.")
        tests = _has_python_tests(root)
        if tests:
            if "pytest" not in reqs:
                install.append(pip + ["pytest"])
            cfg["tests"] = ["{venv}", "-m", "pytest", "-q", "-p", "no:cacheprovider"]
        if (root / "manage.py").is_file():
            cfg["run"] = ["{venv}", "manage.py", "runserver", "127.0.0.1:{port}", "--noreload"]
            if not tests:
                cfg["tests"] = ["{venv}", "manage.py", "test"]
        else:
            kind, module, rel = _python_app(root)
            if kind == "fastapi":
                if "uvicorn" not in reqs:
                    install.append(pip + ["uvicorn"])
                cfg["run"] = ["{venv}", "-m", "uvicorn", f"{module}:app", "--host", "127.0.0.1", "--port", "{port}"]
            elif kind == "flask":
                cfg["run"] = ["{venv}", "-m", "flask", "--app", module, "run", "--host", "127.0.0.1", "--port", "{port}"]
            elif kind == "script":
                cfg["run"] = ["{venv}", rel]
                notes.append(f"{rel} é executado diretamente; ele deve ler a porta da variável PORT.")
        cfg["pythonpath"] = ["src", "."] if (root / "src").is_dir() else ["."]
    elif (root / "go.mod").is_file():
        cfg["stack"] = "Go"
        cfg["run"], cfg["tests"] = ["go", "run", "."], ["go", "test", "./..."]
        notes.append("O serviço deve ler a porta da variável PORT.")
    elif (root / "pom.xml").is_file():
        cfg["stack"] = "Java (Maven)"
        mvn = "mvnw.cmd" if os.name == "nt" and (root / "mvnw.cmd").exists() else "./mvnw" if (root / "mvnw").exists() else "mvn"
        cfg["tests"] = [mvn, "-q", "test"]
        if "spring-boot" in _read(root / "pom.xml"):
            cfg["run"] = [mvn, "-q", "spring-boot:run", "-Dspring-boot.run.arguments=--server.port={port}"]
    elif (root / "build.gradle").is_file() or (root / "build.gradle.kts").is_file():
        cfg["stack"] = "Java (Gradle)"
        gradle = "gradlew.bat" if os.name == "nt" and (root / "gradlew.bat").exists() else "./gradlew" if (root / "gradlew").exists() else "gradle"
        cfg["tests"] = [gradle, "test"]
        cfg["run"] = [gradle, "bootRun", "--args=--server.port={port}"]
    if cfg["run"] is None:
        notes.append("Não encontrei como iniciar o serviço. Edite \"run\" no aegis-project.json gerado.")
    if cfg["tests"] is None:
        notes.append("Não encontrei testes automatizados. A aprovação vai depender só da sua revisão do diff.")
    cfg["install"] = install
    cfg["notes"] = notes
    return cfg


def write_config(repo: Repo, root: Path, commit: str | None, base: Path) -> Path:
    """Writes runtime/github/<owner>__<repo>.aegis-project.json (outside the repository)."""
    root = Path(root)
    name = root.relative_to(base).as_posix() if root.is_relative_to(base) else root.name
    own = root / "aegis-project.json"
    detected = detect(root)
    config = {"project": name, "source": {"github": repo.url, "ref": repo.ref, "subdir": repo.subdir, "commit": commit},
              "stack": detected["stack"], "logs": ".aegis/acesso.jsonl", "window_s": WINDOW_S,
              "install": detected["install"], "run": detected["run"], "tests": detected["tests"],
              "http": {"port": "auto"}, "pythonpath": detected["pythonpath"],
              "traffic": {"paths": discover_routes(root), "windows": TRAFFIC_WINDOWS}, "notes": detected["notes"]}
    if own.is_file():
        try:
            theirs = json.loads(own.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"O aegis-project.json do repositório é inválido: {exc}") from exc
        if "http" not in theirs:
            config.pop("http")  # the project writes its own log; the proxy would duplicate every request
        config["install"] = []  # only what the repository's own config asks for
        config.update({k: v for k, v in theirs.items() if k != "project"})
        config["notes"] = ["Configuração lida do aegis-project.json do próprio repositório."]
    path = Path(base) / f"{name.replace('/', '__')}.aegis-project.json"
    path.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def venv_python(root: Path) -> Path:
    return Path(root) / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def resolve(argv, root: Path, port: int | None = None) -> list[str]:
    """Replace {python}, {venv} and {port}, and resolve npm/yarn/... to their .cmd wrappers on Windows."""
    out = []
    for i, arg in enumerate(argv):
        arg = arg.replace("{python}", sys.executable).replace("{venv}", str(venv_python(root)))
        if port is not None:
            arg = arg.replace("{port}", str(port))
        if i == 0 and not os.path.isabs(arg) and "/" not in arg and "\\" not in arg:
            arg = shutil.which(arg) or arg
        elif i == 0 and arg.startswith("./"):
            arg = str(Path(root) / arg[2:])
        out.append(arg)
    return out


def install(config_path: Path, log=say, timeout=900) -> bool:
    """Runs the install commands in the downloaded repository. Returns False when one of them fails."""
    config = json.loads(Path(config_path).read_text(encoding="utf-8"))
    root = (Path(config_path).parent / config.get("project", ".")).resolve()
    for argv in config.get("install") or []:
        if argv[:4] == ["{python}", "-m", "venv", ".venv"] and venv_python(root).exists():
            continue
        cmd = resolve(argv, root)
        log("$ " + " ".join(argv))
        try:
            result = subprocess.run(cmd, cwd=root, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            log(f"✗ não foi possível rodar: {exc}")
            return False
        tail = (result.stdout + result.stderr).strip().splitlines()[-15:]
        for line in tail:
            log("  " + line)
        if result.returncode != 0:
            log(f"✗ o comando terminou com código {result.returncode}")
            return False
    return True


def prepare(url: str, base: Path, log=say, refresh=False, run_install=True) -> tuple[Path, bool]:
    """URL → download → detected config (+ install). Returns (config path, installed ok)."""
    repo = parse_url(url)
    root, commit = fetch(repo, base, log, refresh)
    if repo.subdir:
        root = root / repo.subdir
        if not root.is_dir():
            raise ValueError(f"A pasta {repo.subdir} não existe no repositório.")
        log(f"Usando a pasta {repo.subdir} do repositório.")
    config = write_config(repo, root, commit, base)
    data = json.loads(config.read_text(encoding="utf-8"))
    log(f"Stack detectada: {data['stack']}")
    for key in ("run", "tests"):
        log(f"  {key}: {' '.join(data[key]) if data[key] else '(não encontrado)'}")
    log(f"  tráfego de exemplo: {', '.join(data['traffic']['paths'])}")
    for note in data.get("notes", []):
        log(f"  · {note}")
    log(f"Configuração gerada: {config}")
    ok = install(config, log) if run_install else True
    return config, ok
