"""A tiny Java project that stands in for a Defects4J checkout."""
import os
import shutil
import subprocess
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ZIP = ROOT / "defects4j-3.0.1.zip"
JDK = Path(os.environ.get("JAVA_HOME") or "/usr/lib/jvm/java-11-openjdk-amd64")


def available() -> bool:
    return ZIP.is_file() and (JDK / "bin" / "javac").is_file() and shutil.which("zstd") is not None


def make(target: Path):
    from defects4j_efl_instrumenter.models import AgentBuild, VersionMetadata

    os.environ["JAVA_HOME"] = str(JDK)
    os.environ["PATH"] = f"{JDK}/bin:" + os.environ["PATH"]
    jar = target / "junit.jar"
    with zipfile.ZipFile(ZIP) as bundle:
        name = next(n for n in bundle.namelist() if n.endswith("framework/projects/lib/junit-4.12-hamcrest-1.3.jar"))
        jar.write_bytes(bundle.read(name))
    build = target / "agent"
    subprocess.run(["python3", str(ROOT / "java-agent/build.py"), "--java-home", str(JDK), "--junit-jar", str(jar),
                    "--build-dir", str(build)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    work = target / "checkout"
    shutil.copytree(ROOT / "tests/java", work)
    for source, output, cp in (("src", "classes", ""), ("test", "test-classes", f"{work}/classes:{jar}")):
        subprocess.run(["javac", "-g", "-nowarn", "-source", "8", "-target", "8", "-cp", cp, "-d", str(work / output),
                        *map(str, sorted((work / source).rglob("*.java")))], check=True, stderr=subprocess.DEVNULL)
    meta = VersionMetadata("Toy", 1, work, source_dirs=[work / "src"], class_dirs=[work / "classes"],
                           classes_modified=["toy.Calc"], classes_relevant=["toy.Calc"],
                           cp_test=f"{work}/classes:{work}/test-classes:{jar}")
    return meta, AgentBuild(build / "defects4j-efl-agent.jar", jar)
