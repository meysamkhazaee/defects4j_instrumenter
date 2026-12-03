#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
from pathlib import Path


def tool(name: str, java_home: Path | None) -> str:
    candidates = []
    if java_home:
        candidates.append(java_home / "bin" / (name + ".exe" if os.name == "nt" else name))
        candidates.append(java_home / "bin" / name)
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    found = shutil.which(name)
    if not found:
        raise SystemExit(f"error: required Java tool not found: {name}")
    return found


def java_major(java: str) -> int | None:
    cp = subprocess.run([java, "-version"], text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
    m = re.search(r'version "(?:1\.)?([0-9]+)', cp.stdout)
    return int(m.group(1)) if m else None


def load_version() -> str:
    """Read version dynamically from project VERSION file."""
    candidates = [
        Path(__file__).resolve().parent.parent / "VERSION",
        Path(__file__).resolve().parent / "VERSION",
    ]
    for p in candidates:
        if p.is_file():
            try:
                return p.read_text(encoding="utf-8").strip()
            except Exception:
                pass
    return "0"



def main() -> int:
    parser = argparse.ArgumentParser(description="Build the Defects4J EFL Java agent")
    parser.add_argument("--junit-jar", type=Path, required=True, help="JUnit 4 jar used to compile the test runner")
    parser.add_argument("--build-dir", type=Path)
    parser.add_argument("--java-home", type=Path)
    args = parser.parse_args()

    root = Path(__file__).resolve().parent
    build = (args.build_dir or root / "build").resolve()
    source = root / "src" / "main" / "java"
    if build.exists():
        shutil.rmtree(build)
    (build / "classes").mkdir(parents=True)
    (build / "generated").mkdir(parents=True)

    java_home = args.java_home.expanduser().resolve() if args.java_home else None
    java = tool("java", java_home)
    javac = tool("javac", java_home)
    jar = tool("jar", java_home)

    major = java_major(java)
    if major != 11:
        raise SystemExit(f"error: Defects4J 3.0.1 and the agent need JDK 11, found {major}")
    generated = build / "generated"
    shutil.copytree(source, generated, dirs_exist_ok=True)
    for path in generated.rglob("*.java"):
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("org.objectweb.asm", "jdk.internal.org.objectweb.asm"), encoding="utf-8")
    compile_source = generated
    javac_args = [
        "--add-exports", "java.base/jdk.internal.org.objectweb.asm=ALL-UNNAMED",
        "-source", "11", "-target", "11", "-nowarn", "-cp", str(args.junit_jar.resolve()),
    ]

    sources = sorted(str(path) for path in compile_source.rglob("*.java"))
    if not sources:
        raise SystemExit(f"error: no Java sources found under {compile_source}")
    subprocess.run([javac, *javac_args, "-d", str(build / "classes"), *sources], check=True)

    class_dir = build / "classes"
    manifest = build / "MANIFEST.MF"
    manifest.write_text(
        "Manifest-Version: 1.0\n"
        "Premain-Class: org.efl.defects4j.agent.Agent\n"
        "Can-Redefine-Classes: false\n"
        "Can-Retransform-Classes: false\n"
        "Implementation-Title: EFL Defects4J Ordered Trace Agent\n"
        f"Implementation-Version: {load_version()}\n",
        encoding="utf-8",
    )
    agent_jar = build / "defects4j-efl-agent.jar"
    subprocess.run([jar, "cfm", str(agent_jar), str(manifest), "-C", str(class_dir), "."], check=True)

    runtime_jar = build / "defects4j-efl-runtime.jar"
    classes = build / "classes"
    runtime = sorted((classes / "org/efl/defects4j/agent").glob("TraceRuntime*.class"))
    command = [jar, "cf", str(runtime_jar)]
    for path in runtime:
        command += ["-C", str(classes), path.relative_to(classes).as_posix()]
    subprocess.run(command, check=True)

    version_text = subprocess.run([java, "-version"], text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False).stdout.splitlines()
    (build / "build-java-version.txt").write_text((version_text[0] if version_text else "unknown") + "\n", encoding="utf-8")
    print(f"Built {agent_jar}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
