"""为本机 Release 收集安装包自带的许可文件，生成需人工复核的组件清单。"""
from __future__ import annotations

from hashlib import sha256
from importlib import metadata
from pathlib import Path
import re
import sys

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[1]
NOTICE = re.compile(r"^(?:licen[sc]e|copying|notice|copyright|thirdparty(?:notices|licenses))", re.I)


def dependency_tree() -> dict[str, metadata.Distribution]:
    names = [
        Requirement(line).name
        for line in (ROOT / "requirements.txt").read_text(encoding="utf-8-sig").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    result = {}
    while names:
        name = canonicalize_name(names.pop())
        if name in result:
            continue
        dist = result[name] = metadata.distribution(name)
        for value in dist.requires or []:
            req = Requirement(value)
            if not req.marker or req.marker.evaluate({"extra": ""}):
                names.append(req.name)
    result["pyinstaller"] = metadata.distribution("pyinstaller")
    return result


def main() -> None:
    target = ROOT / "dist" / "DaFeiYi" / "licenses" / "packages"
    target.mkdir(parents=True, exist_ok=True)
    python_version = sys.version.split()[0]
    (target / "Python-LICENSE.txt").write_bytes((Path(sys.base_prefix) / "LICENSE.txt").read_bytes())
    lines = [
        "# 运行依赖与构建工具的许可文件",
        "",
        f"构建使用 CPython {python_version}。以下按依赖清单和本机安装版本生成，"
        "不代表每个组件都被收录到成品中。原生库、模型和缺失声明需单独核对。",
        "",
        "| 软件包 | 版本 | 安装包内收集到的文件数 |",
        "| --- | --- | --- |",
    ]
    for name, dist in sorted(dependency_tree().items()):
        seen = set()
        for file in sorted(dist.files or [], key=str):
            if not NOTICE.match(file.name) or file.suffix.lower() in {".py", ".pyc", ".dll", ".exe"}:
                continue
            location = Path(dist.locate_file(file))
            if not location.is_file() or not location.resolve().is_relative_to(Path(sys.prefix).resolve()):
                continue
            content = location.read_bytes()
            digest = sha256(content).digest()
            if digest in seen:
                continue
            seen.add(digest)
            folder = target / name
            folder.mkdir(exist_ok=True)
            (folder / f"{len(seen):02}-{file.name}").write_bytes(content)
        link = f"https://pypi.org/project/{name}/{dist.version}/"
        count = str(len(seen)) if seen else "未附带，请查上游"
        lines.append(f"| [{name}]({link}) | {dist.version} | {count} |")
    (target / "INDEX.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
