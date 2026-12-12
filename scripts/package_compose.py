"""Produce a standalone source bundle for Docker Compose, using only build inputs."""

import hashlib
import subprocess
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXED = (
    "docker-compose.yml", "docker-compose.existing.yml", "docker-compose.build.yml", ".env.example", ".env.existing.example",
    "Dockerfile", ".dockerignore", "pyproject.toml", "uv.lock", "backend/medialink/deployment.py",
    "frontend/package.json", "frontend/package-lock.json", "frontend/index.html", "frontend/tsconfig.json",
    "frontend/vite.config.ts", "start.sh", "start.command", "start.cmd", "docs/DOCKER.md",
)


def inputs(root):
    files = {name: name for name in FIXED}
    files["README.md"] = "deploy/README.compose.md"

    def source_paths(*flags):
        data = subprocess.check_output(
            ["git", "ls-files", "-z", *flags, "--", "backend/medialink", "frontend/src"], cwd=root,
        )
        return set(data.decode().split("\0"))

    # Omit unstaged deletions as well as files already removed from the index.
    for name in source_paths() - source_paths("--deleted"):
        path = Path(name)
        if ((path.parent == Path("backend/medialink") and path.suffix == ".py")
                or (path.parent == Path("frontend/src") and path.suffix in {".vue", ".ts", ".css"})
                or name == "frontend/src/assets/tmdb-logo.svg"):
            files[name] = name
    for name in ("backend/medialink/app.py", "frontend/src/main.ts"):
        if name not in files:
            raise ValueError(f"缺少已跟踪的构建输入 {name}")
    return files


def package(root, destination):
    files = inputs(root)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, "x", compression=zipfile.ZIP_DEFLATED) as bundle:
        for target, source in sorted(files.items()):
            path = root / source
            if path.resolve() != path or not path.is_file():
                raise ValueError(f"文件缺失或存在符号链接 {source}")
            # BuildKit may reuse equal-size files with identical mtimes between ZIP upgrades.
            info = zipfile.ZipInfo.from_file(path, "MediaLink-Compose/" + target, strict_timestamps=False)
            info.create_system = 3
            info.external_attr = (0o100755 if target in {"start.sh", "start.command"} else 0o100644) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            data = path.read_bytes()
            if target == "README.md":
                # The bundle moves deploy/README.compose.md to its root.
                data = data.replace(b"](../docs/", b"](docs/")
            if target == "start.cmd":
                data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            bundle.writestr(info, data)


if __name__ == "__main__":
    import tempfile

    output = ROOT / "dist" / "MediaLink-Compose.zip"
    output.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as work:
        candidate = Path(work) / output.name
        package(ROOT, candidate)
        candidate.replace(output)
    print(output)
    print("SHA256", hashlib.sha256(output.read_bytes()).hexdigest())
