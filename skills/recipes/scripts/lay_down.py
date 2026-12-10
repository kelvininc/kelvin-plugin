"""Lay a recipe or a feature page down as a complete app: one call, nothing for the model to get wrong.

    python3 <skill dir>/scripts/lay_down.py <recipe or page> --name <app-name> [--dir <app-dir>]
        [--title "<Title>"] [--description "<one line>"] [--rename <placeholder>=<new> ...]
        [--page <feature page> ...] [--lang python|java|csharp] [--no-sync] [--quiet]
    python3 <skill dir>/scripts/lay_down.py --print <feature page> [<feature page> ...] [--lang python|java|csharp]

A recipe is a directory with a RECIPE.md: next to this skill's SKILL.md for Python, under `java/` for Java, under
`csharp/` for C#; a page
is `features/<name>.md` plus its language file `features/<lang>/<name>.md` (the Code and Test blocks), whose
app.yaml, Code and Test blocks are a complete app (the same blocks the plugin's CI runs). Python, the default: copy
`scaffold/`, write `app.yaml` (a recipe's file, or the header plus the page's app.yaml blocks), `main.py` and
`tests/test_main.py`, the `ui_schemas/` files (a page names each one on its ```json fence), render `pyproject.toml`
(name, version, description, the dependencies: a recipe's front matter or the page's ```toml block), run `uv sync`.
Java (`--lang java`): copy `scaffold-java/` (the CLI's Java template: the Maven wrapper, the Dockerfile), render
`pom.xml`, then the recipe's files (`app.yaml`, `ui_schemas/`, `src/main/java/kelvin/app/Main.java`,
`src/test/java/kelvin/app/MainTest.java`), or the page's `app.yaml`, `ui_schemas/`, `class Main` and `class MainTest`
blocks as those two files, and compile (`./mvnw -B -q -DskipTests compile`: the SDK resolves and the scaffold
builds before the model writes code). C# (`--lang csharp`): copy `scaffold-csharp/` (the CLI's C# template:
`App.slnx`, `Directory.Build.props`, `global.json`, the Dockerfile, `src/App/Program.cs`, the test project), render
`src/App/App.csproj`, then the recipe's files (`app.yaml`, `ui_schemas/`, `src/App/App.cs`,
`tests/App.Tests/AppTests.cs`), or the page's `app.yaml`, `ui_schemas/`, `class App` and `class AppTests` blocks as
those two files, and build (`dotnet build -v q`: the SDK restores and the scaffold builds). Either way: rename the placeholders with word boundaries across the app's
sources (file names included), set the `app.yaml` header, then print the notes (RECIPE.md, or the page and its
language file), every app file and the extra pages asked for (each with its language file), so the model reads
them in the same call. Refuses a
directory that already holds an `app.yaml` (change an existing app in place: `--print` prints feature pages
without laying anything down, with the language file of the app in the current directory: Java when it holds
a `pom.xml`, C# when it has a `*.csproj` under `src/` or a `*.slnx` or `*.sln` and no `main.py`, unless `--lang`
says otherwise). A page with no file in that language prints with a line naming
the pages that have one. Everything printed stays under OUTPUT_BUDGET characters: a page's blocks that became
files are replaced by a pointer; extra pages that do not fit are cut, in the order asked, each first to its
app.yaml and Code sections and then to as much more as fits (ESSENTIAL_SECTIONS), each cut naming the sections it
leaves out and the `--print` that prints it whole; only a page left no room at all becomes a note saying to print
it alone (Claude Code moves a longer tool output to a file the model must read again). Standard library only;
Python 3.9 or later; `uv` on PATH for a Python app, a JDK for a Java one (the wrapper downloads Maven), a .NET 10
SDK for a C# one.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
FEATURES_DIR = SKILL_DIR.parent / "features"
LANGUAGE = "python"  # the default language; features/<lang>/<page>.md: a page's code, test, accessors and SDK rules
LANGUAGES = ("python", "java", "csharp")
LANGUAGE_NAMES = {"python": "Python", "java": "Java", "csharp": "C#"}
SCAFFOLDS = {
    "python": SKILL_DIR / "scaffold",
    "java": SKILL_DIR / "scaffold-java",
    "csharp": SKILL_DIR / "scaffold-csharp",
}
SCAFFOLD = SCAFFOLDS[LANGUAGE]
# a recipe: a directory there with a RECIPE.md
RECIPE_DIRS = {"python": SKILL_DIR, "java": SKILL_DIR / "java", "csharp": SKILL_DIR / "csharp"}
PYPROJECT_TEMPLATE = "pyproject.toml.jinja2"
POM_TEMPLATE = "pom.xml.jinja2"
CSPROJ_TEMPLATE = "src/App/App.csproj.jinja2"
COPY_IGNORE = shutil.ignore_patterns(
    "RECIPE.md",
    "__pycache__",
    ".pytest_cache",
    ".benchmarks",
    ".ruff_cache",
    "uv.lock",
    ".venv",
    "target",
    "bin",
    "obj",
)
# The step that makes a laid-down app buildable before the model writes code (`--no-sync` skips it).
SYNC = {
    "python": ("uv", "sync", "-q"),
    "java": ("./mvnw", "-B", "-q", "-DskipTests", "compile"),
    "csharp": ("dotnet", "build", "-v", "q", "-nologo"),
}
JAVA_MAIN = "src/main/java/kelvin/app/Main.java"  # the CLI template's fixed package, main class and jar
JAVA_TEST = "src/test/java/kelvin/app/MainTest.java"
CSHARP_MAIN = "src/App/App.cs"  # the CLI template's fixed projects (src/App, tests/App.Tests) and class Kelvin.App.App
CSHARP_TEST = "tests/App.Tests/AppTests.cs"
# The two sources a Java or C# recipe or page brings, and the top-level class each one holds
SOURCES = {
    "java": ((JAVA_MAIN, "Main"), (JAVA_TEST, "MainTest")),
    "csharp": ((CSHARP_MAIN, "App"), (CSHARP_TEST, "AppTests")),
}
RENAMED_FILES = {
    "python": ("app.yaml", "main.py", "tests/*.py", "ui_schemas/*.json"),
    "java": ("app.yaml", "ui_schemas/*.json", "src/main/java/**/*.java", "src/test/java/**/*.java"),
    "csharp": ("app.yaml", "ui_schemas/*.json", "src/App/**/*.cs", "tests/App.Tests/**/*.cs"),
}
PRINTED_FILES = {
    "python": ("app.yaml", "ui_schemas/*.json", "main.py", "tests/test_main.py"),
    "java": ("app.yaml", "ui_schemas/*.json", JAVA_MAIN, JAVA_TEST),
    "csharp": ("app.yaml", "ui_schemas/*.json", CSHARP_MAIN, CSHARP_TEST),
}
APP_VERSION = "0.1.0"
# The escaping of the CLI's template filters (kelvin.sdk.services.template), twinned: see toml_escape
TOML_ESCAPED = re.compile(r'["\\\x00-\x1f\x7f\ud800-\udfff]')
TOML_SHORT_ESCAPES = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\t": "\\t", "\n": "\\n", "\f": "\\f", "\r": "\\r"}
XML_UNREPRESENTABLE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
# What json.dumps leaves raw that a YAML double-quoted scalar must escape: DEL and the C1 controls (NEL is a line
# break to YAML 1.1), the Unicode line and paragraph separators, the BOM, U+FFFE, U+FFFF and lone surrogates
YAML_ESCAPED = re.compile(r"[\x7f-\x9f\u2028\u2029\ufeff\ufffe\uffff\ud800-\udfff]")
HEADER_KEYS = ("spec_version", "type", "name", "title", "description", "version")
HEADER_DEFAULTS = {"spec_version": "5.0.0", "type": "app", "version": APP_VERSION}
FENCE = re.compile(r"^```(\w+)([^\n]*)\n(.*?)^```", re.S | re.M)
JAVA_CLASS = re.compile(r"^(?:public\s+|final\s+)*class\s+(\w+)", re.M)  # a top-level class: no indentation
# A C# class at the top level of a file-scoped namespace: no indentation
CSHARP_CLASS = re.compile(r"^(?:(?:public|internal|static|sealed|partial|abstract)\s+)*class\s+(\w+)", re.M)
CLASS_PATTERNS = {"java": JAVA_CLASS, "csharp": CSHARP_CLASS}
OUTPUT_BUDGET = 28_000  # characters; Claude Code persists a tool output above ~30 KB to a file instead of showing it
TRAILER_RESERVE = 400  # room for the closing `=== laid down ... ===` line, printed after the pages are fitted
# What a page keeps when cut to fit, richest first: the blocks a build copies come before the prose.
ESSENTIAL_SECTIONS = (
    ("app.yaml", "ui_schemas", "Code", "Test", "Rules"),
    ("app.yaml", "ui_schemas", "Code", "Test"),
    ("app.yaml", "Code", "Test"),  # a second shape lifts the handler and its test class; the schema is short to write
    ("app.yaml", "Code", "Rules"),
    ("app.yaml", "Code"),  # the floor: every page gets it (app.yaml and Rules without Code) before any gets more
    ("app.yaml", "Rules"),
    ("app.yaml",),
)


# --- recipes -------------------------------------------------------------------------------------------


def recipes(lang: str = LANGUAGE) -> list[str]:
    """The recipes of a language: Python's next to SKILL.md, Java's under `java/`."""
    root = RECIPE_DIRS[lang]
    return sorted(p.name for p in root.iterdir() if (p / "RECIPE.md").is_file()) if root.is_dir() else []


def recipe_dir(recipe: str, lang: str = LANGUAGE) -> Path:
    return RECIPE_DIRS[lang] / recipe


def recipe_dependencies(recipe: str, lang: str = LANGUAGE) -> list[str]:
    """The `dependencies:` front matter of RECIPE.md: what the recipe needs beyond the bare SDK."""
    text = (recipe_dir(recipe, lang) / "RECIPE.md").read_text()
    if not text.startswith("---\n"):
        return []
    front = text.split("---\n", 2)[1]
    match = re.search(r"^dependencies:\s*\[(.*)\]\s*(?:#.*)?$", front, re.M)  # flow list: [a, "b[x]"]
    if match:
        items = match.group(1)
    else:  # block list
        items = ",".join(re.findall(r"^\s*-\s*(.+?)\s*(?:#.*)?$", front.split("dependencies:", 1)[-1], re.M))
    return _split_items(items)


def _split_items(items: str) -> list[str]:
    return [i.strip().strip("\"'") for i in items.split(",") if i.strip().strip("\"'")]


def recipe_notes(recipe: str, lang: str = LANGUAGE) -> str:
    """RECIPE.md without its front matter."""
    text = (recipe_dir(recipe, lang) / "RECIPE.md").read_text()
    return text.split("---\n", 2)[2].lstrip() if text.startswith("---\n") else text


def toml_escape(value: str) -> str:
    """The inside of a TOML basic string: the CLI's `toml_escape` filter (`kelvin.sdk.services.template`), twinned
    here because this script is stdlib only (the plugin's tests hold the two equal). The quote, the
    backslash and every control character are escaped, so the text also fits a comment line; a lone surrogate
    becomes U+FFFD."""

    def escape(m: re.Match[str]) -> str:
        char = m.group()
        if char in TOML_SHORT_ESCAPES:
            return TOML_SHORT_ESCAPES[char]
        return "\ufffd" if "\ud800" <= char <= "\udfff" else f"\\u{ord(char):04X}"

    return TOML_ESCAPED.sub(escape, value)


def xml_escape(value: str) -> str:
    """XML character data: the CLI's `xml_escape` filter, twinned (test). Tab, line feed and carriage return become
    character references (they read back as they were); what XML 1.0 cannot hold at all becomes U+FFFD."""
    text = XML_UNREPRESENTABLE.sub("\ufffd", html.escape(value, quote=True))
    return text.replace("\t", "&#9;").replace("\n", "&#10;").replace("\r", "&#13;")


MSBUILD_SPECIAL = re.compile(r"[%$@';?*]")


def msbuild_escape(value: str) -> str:
    """An MSBuild property's value in a .csproj: the CLI's `msbuild_escape` filter, twinned (test). MSBuild's special
    characters become its own `%XX` escape (so `$(Foo)` stays text), then the result is XML character data."""
    return xml_escape(MSBUILD_SPECIAL.sub(lambda m: f"%{ord(m.group()):02X}", value))


TEMPLATE_FILTERS = {"toml_escape": toml_escape, "xml_escape": xml_escape, "msbuild_escape": msbuild_escape}


def render_template(template: str, text: str, values: dict[str, str]) -> str:
    """A scaffold template as the CLI's Jinja2 renders it: every `{{ key | filter }}` in one pass, so a value that
    holds `{{ }}` stays text. A key it does not know, or a value without its format's filter, is refused."""

    def value(m: re.Match[str]) -> str:
        key, filter_name = m.group(1), m.group(2)
        if key not in values or filter_name not in TEMPLATE_FILTERS:
            raise SystemExit(f"{template}: {m.group(0)!r} is not a known value through one of {list(TEMPLATE_FILTERS)}")
        return TEMPLATE_FILTERS[filter_name](values[key])

    return re.sub(r"\{\{\s*(\w+)\s*(?:\|\s*(\w+)\s*)?\}\}", value, text)


def render_pyproject(name: str, description: str, dependencies: list[str]) -> str:
    """The scaffold's template as `kelvin app create` renders it, with what `uv add <dependencies>` would write."""
    sdk = next((d for d in dependencies if d.startswith("kelvin-python-sdk")), "kelvin-python-sdk")
    extras = [d for d in dependencies if not d.startswith("kelvin-python-sdk")]
    text = (SCAFFOLD / PYPROJECT_TEMPLATE).read_text()
    text = text.replace('    "kelvin-python-sdk",\n', "".join(f'    "{toml_escape(d)}",\n' for d in [sdk, *extras]), 1)
    values = {"app_name": name, "app_version": APP_VERSION, "app_description": description}
    return render_template(PYPROJECT_TEMPLATE, text, values)


def render_pom(name: str, title: str, description: str) -> str:
    """The Java scaffold's pom.xml template as `kelvin app create --lang java` renders it."""
    values = {"app_name": name, "app_version": APP_VERSION, "title": title, "app_description": description}
    return render_template(POM_TEMPLATE, (SCAFFOLDS["java"] / POM_TEMPLATE).read_text(), values)


def render_csproj(title: str, description: str) -> str:
    """The C# scaffold's src/App/App.csproj template as `kelvin app create --lang csharp` renders it."""
    values = {"app_version": APP_VERSION, "title": title, "app_description": description}
    return render_template(CSPROJ_TEMPLATE, (SCAFFOLDS["csharp"] / CSPROJ_TEMPLATE).read_text(), values)


def lay_csharp_scaffold(app_dir: Path, title: str, description: str) -> None:
    """The C# scaffold with its App.csproj rendered: what a C# recipe or page lies on."""
    shutil.copytree(SCAFFOLDS["csharp"], app_dir, dirs_exist_ok=True, ignore=shutil.ignore_patterns("*.jinja2"))
    (app_dir / "src" / "App" / "App.csproj").write_text(render_csproj(title, description))


def lay_scaffold(app_dir: Path, name: str, title: str, description: str, lang: str) -> None:
    """The Java or C# scaffold, its build file rendered."""
    if lang == "java":
        lay_java_scaffold(app_dir, name, title, description)
    else:
        lay_csharp_scaffold(app_dir, title, description)


def lay_java_scaffold(app_dir: Path, name: str, title: str, description: str) -> None:
    """The Java scaffold with its pom.xml rendered, the wrapper executable: what a Java recipe or page lies on."""
    shutil.copytree(SCAFFOLDS["java"], app_dir, dirs_exist_ok=True, ignore=shutil.ignore_patterns(POM_TEMPLATE))
    (app_dir / "pom.xml").write_text(render_pom(name, title, description))
    (app_dir / "mvnw").chmod(0o755)  # a plugin cache may have dropped the bit


def assemble(
    recipe: str, app_dir: Path, name: str, description: str, lang: str = LANGUAGE, title: str | None = None
) -> None:
    """scaffold + recipe + rendered pyproject.toml (Python) or pom.xml (Java), exactly what the tests run."""
    if lang != LANGUAGE:
        # the pom or the csproj is the CLI's; a Java or C# recipe needs only the SDK
        if recipe_dependencies(recipe, lang):
            raise SystemExit(f"{lang}/{recipe}/RECIPE.md: a {LANGUAGE_NAMES[lang]} recipe takes no `dependencies:`")
        lay_scaffold(app_dir, name, title or default_title(name), description, lang)
        shutil.copytree(recipe_dir(recipe, lang), app_dir, dirs_exist_ok=True, ignore=COPY_IGNORE)
        return
    shutil.copytree(SCAFFOLD, app_dir, dirs_exist_ok=True, ignore=shutil.ignore_patterns(PYPROJECT_TEMPLATE))
    shutil.copytree(recipe_dir(recipe), app_dir, dirs_exist_ok=True, ignore=COPY_IGNORE)
    (app_dir / "pyproject.toml").write_text(render_pyproject(name, description, recipe_dependencies(recipe)))


# --- feature pages --------------------------------------------------------------------------------------


def page_path(page: str) -> Path:
    return FEATURES_DIR / (page if page.endswith(".md") else f"{page}.md")


def page_language_path(page: str, lang: str = LANGUAGE) -> Path:
    """The language file of a page: its code, how the code reads what the operator sets, its test and the rules of
    that SDK (absent on a page that has none in that language: the glossary has none at all)."""
    return FEATURES_DIR / lang / page_path(page).name


def language_pages(lang: str) -> list[str]:
    """The pages that have a file in that language."""
    return sorted(p.stem for p in (FEATURES_DIR / lang).glob("*.md") if page_path(p.stem).is_file())


def page_files(page: str, lang: str = LANGUAGE) -> list[Path]:
    """The main page, then its language file when it exists."""
    language = page_language_path(page, lang)
    return [page_path(page), *([language] if language.is_file() else [])]


def page_text(page: str, lang: str = LANGUAGE) -> str:
    """The page as one text: the main page followed by its language file (what the block finders read)."""
    return "\n".join(p.read_text() for p in page_files(page, lang))


def page_label(path: Path) -> str:
    return f"features/{path.relative_to(FEATURES_DIR).as_posix()}"


def print_command(page: str, lang: str) -> str:
    return f"--print {page}" + ("" if lang == LANGUAGE else f" --lang {lang}")


def language_note(page: str, lang: str) -> str:
    """The line printed after a page that has a language file, but none in this language (the glossary has none
    at all and needs none)."""
    if page_language_path(page, lang).is_file() or not any(page_language_path(page, o).is_file() for o in LANGUAGES):
        return ""
    name = LANGUAGE_NAMES[lang]
    return (
        f"=== features/{lang}/{page_path(page).name}: none, the {name} SDK has no such feature; the pages with a "
        f"{name} file are: {', '.join(language_pages(lang))} ===\n"
    )


def detect_language(app_dir: Path) -> str:
    """The language of the app in a directory: java when it holds a `pom.xml` (the CLI's Java template and the Java
    scaffold write one), csharp when it has a `*.csproj` under `src/` (bin/ and obj/ excluded) or holds a `*.slnx`
    or `*.sln` (the C# template's `App.slnx`) and no `main.py`, python otherwise (`main.py`, `pyproject.toml`,
    `requirements.txt`, or nothing yet): the rule `kelvin app validate` follows."""
    if (app_dir / "pom.xml").is_file():
        return "java"
    src = app_dir / "src"
    if src.is_dir() and any(not {"bin", "obj"} & set(p.relative_to(src).parts[:-1]) for p in src.rglob("*.csproj")):
        return "csharp"
    if (any(app_dir.glob("*.slnx")) or any(app_dir.glob("*.sln"))) and not (app_dir / "main.py").exists():
        return "csharp"
    return LANGUAGE


def blocks(text: str, lang: str) -> list[tuple[str, str]]:
    """(fence info string, code) of every fenced block of that language, in order."""
    return [(m.group(2).strip(), m.group(3)) for m in FENCE.finditer(text) if m.group(1) == lang]


def section(text: str, title: str) -> str:
    """The text under the first `## title` or `### title`, up to the next heading of that level or higher.

    Headings count outside fenced blocks only: a `# comment` line inside a ```yaml block is YAML.
    """
    lines = text.split("\n")
    in_fence = False
    start = level = None
    for i, line in enumerate(lines):
        if line.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence or not line.startswith("#"):
            continue
        hashes = len(line) - len(line.lstrip("#"))
        if start is None:
            if hashes in (2, 3) and line[hashes:].strip() == title:
                start, level = i + 1, hashes
        elif hashes <= level:
            return "\n".join(lines[start:i])
    return "\n".join(lines[start:]) if start is not None else ""


def page_code(text: str) -> str | None:
    """main.py: the first ```python block under Code with `app = KelvinApp()`, plus every block tagged `python main.py`."""
    code_blocks = blocks(section(text, "Code") or text, "python")
    base = next((c for _, c in code_blocks if "app = KelvinApp()" in c), None)
    if base is None:
        return None
    variants = [c for info, c in blocks(text, "python") if info == "main.py" and c != base]
    return "\n\n".join([base.rstrip("\n"), *(v.rstrip("\n") for v in variants)]) + "\n"


def page_test(text: str) -> str | None:
    """tests/test_main.py: the first ```python block under Test (or the first that imports main)."""
    for scope in (section(text, "Test"), text):
        for _, code in blocks(scope, "python"):
            if re.search(r"^(import main|from main import)", code, re.M):
                return code
    return None


def java_class(code: str) -> str | None:
    """The name of the first top-level class of a Java compilation unit."""
    match = JAVA_CLASS.search(code)
    return match.group(1) if match else None


def page_java_class(text: str, name: str, title: str) -> str | None:
    """The first ```java block (no file named on its fence) whose top-level class is `name`: under `## title`, else
    anywhere."""
    for scope in (section(text, title), text):
        for info, code in blocks(scope, "java"):
            if not info and java_class(code) == name:
                return code
    return None


def page_class(text: str, name: str, title: str, lang: str) -> str | None:
    """The first block of that language (no file named on its fence) whose top-level class is `name`: under
    `## title`, else anywhere."""
    for scope in (section(text, title), text):
        for info, code in blocks(scope, lang):
            match = CLASS_PATTERNS[lang].search(code)
            if not info and match and match.group(1) == name:
                return code
    return None


def page_sources(text: str, lang: str) -> list[tuple[str, str | None]]:
    """(path, code) of a Java or C# page's two sources: its main class under Code, its test class under Test."""
    (main, main_class), (test, test_class) = SOURCES[lang]
    return [(main, page_class(text, main_class, "Code", lang)), (test, page_class(text, test_class, "Test", lang))]


def page_named_files(text: str, lang: str) -> list[tuple[str, str]]:
    """(path, code) of the Java or C# blocks that name their file on the fence (```csharp src/App/X.cs)."""
    return [(info.split()[0], code) for info, code in blocks(text, lang) if info.startswith(("src/", "tests/"))]


def page_csharp_main(text: str) -> str | None:
    """App.cs: the first ```csharp block under Code with `class App`."""
    return page_class(text, "App", "Code", "csharp")


def page_csharp_test(text: str) -> str | None:
    """AppTests.cs: the first ```csharp block under Test with `class AppTests`."""
    return page_class(text, "AppTests", "Test", "csharp")


def page_java_main(text: str) -> str | None:
    """Main.java: the first ```java block under Code with `class Main`."""
    return page_java_class(text, "Main", "Code")


def page_java_test(text: str) -> str | None:
    """MainTest.java: the first ```java block under Test with `class MainTest`."""
    return page_java_class(text, "MainTest", "Test")


def page_java_files(text: str) -> list[tuple[str, str]]:
    """(path, code) of the ```java blocks that name their file on the fence (```java src/main/java/kelvin/app/X.java)."""
    return [(info.split()[0], code) for info, code in blocks(text, "java") if info.startswith("src/")]


def page_dependencies(text: str) -> list[str]:
    """`dependencies = [...]` in a ```toml block on the page: what the app needs beyond the bare SDK."""
    for _, block in blocks(text, "toml"):
        match = re.search(r"dependencies\s*=\s*\[(.*?)\]", block, re.S)
        if match:
            return _split_items(match.group(1).replace("\n", ","))
    return []


def page_declare(text: str) -> str:
    """The app.yaml sections: the ```yaml blocks under `app.yaml` (older pages: `Declare`) that name no file on their fence."""
    scope = section(text, "app.yaml") or section(text, "Declare")
    return "\n".join(code.rstrip("\n") + "\n" for info, code in blocks(scope, "yaml") if not info)


def is_app(text: str, lang: str = LANGUAGE) -> bool:
    """Whether a page's blocks in that language are a complete app: the code and its test."""
    if lang != LANGUAGE:
        return all(code is not None for _, code in page_sources(text, lang))
    return page_code(text) is not None and page_test(text) is not None


def pages(lang: str = LANGUAGE) -> list[str]:
    """Feature pages whose blocks are a complete app in that language."""
    return [
        path.stem
        for path in sorted(FEATURES_DIR.glob("*.md"))
        if path.name != "SKILL.md" and is_app(page_text(path.stem, lang), lang)
    ]


def _write_declaration(app_dir: Path, text: str, name: str, title: str, description: str) -> None:
    """app.yaml (the header plus the page's app.yaml blocks) and the ui_schemas files the page's fences name."""
    declare = page_declare(text)
    values = {**HEADER_DEFAULTS, "name": name, "title": title, "description": description}
    header = "".join(
        f"{k}: {yaml_value(k, values[k])}\n" for k in HEADER_KEYS if not re.search(rf"^{k}:", declare, re.M)
    )
    (app_dir / "app.yaml").write_text(header + "\n" + declare)
    for info, block in blocks(text, "json"):
        target = info.split()[0] if info.startswith("ui_schemas/") else None
        if target:
            path = app_dir / target
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(block)


def assemble_page(page: str, app_dir: Path, name: str, title: str, description: str, lang: str = LANGUAGE) -> None:
    """The language's scaffold + the page's app.yaml, ui_schemas, Code and Test blocks."""
    text = page_text(page, lang)
    if not is_app(text, lang):
        if lang == LANGUAGE:
            what = "no KelvinApp() block or no test block"
        else:
            (_, main_class), (_, test_class) = SOURCES[lang]
            what = f"no `class {main_class}` block or no `class {test_class}` block"
        raise SystemExit(f"features/{page}.md with its {lang}/ file is not a complete app ({what})")
    if lang != LANGUAGE:
        lay_scaffold(app_dir, name, title, description, lang)
        for rel, code in [*page_sources(text, lang), *page_named_files(text, lang)]:
            path = app_dir / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(code or "")
    else:
        shutil.copytree(SCAFFOLD, app_dir, dirs_exist_ok=True, ignore=shutil.ignore_patterns(PYPROJECT_TEMPLATE))
        (app_dir / "pyproject.toml").write_text(render_pyproject(name, description, page_dependencies(text)))
        (app_dir / "main.py").write_text(page_code(text) or "")
        (app_dir / "tests").mkdir(exist_ok=True)
        (app_dir / "tests" / "__init__.py").write_text("")
        (app_dir / "tests" / "test_main.py").write_text(page_test(text) or "")
    _write_declaration(app_dir, text, name, title, description)


# --- common ---------------------------------------------------------------------------------------------


def resolve(start: str, lang: str = LANGUAGE) -> str:
    """'recipe' or 'page' for the positional argument, or a SystemExit naming both lists of that language."""
    if start in recipes(lang):
        return "recipe"
    if start in pages(lang):
        return "page"
    if lang != LANGUAGE:
        name = LANGUAGE_NAMES[lang]
        what = "recipe" if start in recipes() else "recipe or page"  # a Python recipe without a Java form
        raise SystemExit(
            f"no {name} {what} {start!r}; the {name} recipes are: {', '.join(recipes(lang)) or 'none'}; "
            f"the pages that lay down as a {name} app are: {', '.join(pages(lang))}"
        )
    raise SystemExit(
        f"no recipe or feature page {start!r}; the recipes are: {', '.join(recipes())}; "
        f"the pages that lay down as an app are: {', '.join(pages())}"
    )


def _targets(app_dir: Path, patterns: tuple[str, ...]) -> list[Path]:
    return [p for pattern in patterns for p in sorted(app_dir.glob(pattern)) if p.is_file()]


def rename(app_dir: Path, mapping: dict[str, str], lang: str = LANGUAGE) -> dict[str, int]:
    """Whole-word replacement, longest placeholder first so `temperature_alert` is done before `temperature`."""
    counts: dict[str, int] = {old: 0 for old in mapping}
    for path in _targets(app_dir, RENAMED_FILES[lang]):
        text = original = path.read_text()
        for old in sorted(mapping, key=len, reverse=True):
            new = mapping[old]
            text, n = re.subn(rf"(?<![A-Za-z0-9_]){re.escape(old)}(?![A-Za-z0-9_])", lambda _m, new=new: new, text)
            counts[old] += n
        if text != original:
            path.write_text(text)
    for path in _targets(app_dir, ("ui_schemas/*.json",)):  # a schema file is named after its action type
        if path.stem in mapping:
            path.rename(path.with_name(mapping[path.stem] + path.suffix))
    return counts


def yaml_value(key: str, value: str) -> str:
    """`title` and `description` are free text: a double-quoted YAML scalar on one line. json.dumps escapes the
    quote, the backslash and the C0 controls (its escapes are YAML's too); YAML_ESCAPED takes the rest."""
    if key not in ("title", "description"):
        return value
    return YAML_ESCAPED.sub(lambda m: f"\\u{ord(m.group()):04x}", json.dumps(value, ensure_ascii=False))


def set_header(app_dir: Path, name: str, title: str, description: str) -> None:
    path = app_dir / "app.yaml"
    text = path.read_text()
    for key, value in (("name", name), ("title", title), ("description", description), ("version", APP_VERSION)):
        line = f"{key}: {yaml_value(key, value)}"
        text, n = re.subn(rf"^{key}: .*$", lambda _m, line=line: line, text, count=1, flags=re.M)
        if n == 0:
            raise SystemExit(f"app.yaml has no `{key}:` line to set")
    path.write_text(text)


def default_title(name: str) -> str:
    return " ".join(w.capitalize() for w in re.split(r"[-_]+", name) if w)


def page_blocks_laid_down(text: str, lang: str = LANGUAGE) -> set[str]:
    """The fenced blocks of a page that assemble_page turns into files (the files are printed instead)."""
    used: set[str] = set()
    if lang != LANGUAGE:
        used.update(c for _, c in page_sources(text, lang) if c is not None)
        used.update(code for _, code in page_named_files(text, lang))
    else:
        code_blocks = blocks(section(text, "Code") or text, "python")
        base = next((c for _, c in code_blocks if "app = KelvinApp()" in c), None)
        if base is not None:
            used.add(base)
            used.update(c for info, c in blocks(text, "python") if info == "main.py")
        test = page_test(text)
        if test is not None:
            used.add(test)
        used.update(code for _, code in blocks(text, "toml") if "dependencies" in code)
    scope = section(text, "app.yaml") or section(text, "Declare")
    used.update(code for info, code in blocks(scope, "yaml") if not info)
    used.update(code for info, code in blocks(text, "json") if info.startswith("ui_schemas/"))
    return used


def page_without_laid_down_blocks(page: str, lang: str = LANGUAGE) -> str:
    """The page's prose and remaining blocks, its language file after it under its own header; each block that
    became a file says so (the file is printed below)."""
    used = page_blocks_laid_down(page_text(page, lang), lang)

    def pointer(m: re.Match[str]) -> str:
        return f"```{m.group(1)}\n(laid down: see the app file below)\n```" if m.group(3) in used else m.group(0)

    main, *language = page_files(page, lang)
    out = FENCE.sub(pointer, main.read_text())
    for path in language:
        out += f"\n=== {page_label(path)} ===\n{FENCE.sub(pointer, path.read_text())}"
    return out


def page_whole(page: str, lang: str = LANGUAGE) -> str:
    """The page and its language file, each under its header, for printing (or the line saying there is none)."""
    return "".join(f"=== {page_label(p)} ===\n{p.read_text()}\n" for p in page_files(page, lang)) + language_note(
        page, lang
    )


def page_rules(page: str, lang: str = LANGUAGE) -> str:
    """The Rules of the page and of its language file, in that order."""
    return "\n".join(r for r in (section(p.read_text(), "Rules").strip() for p in page_files(page, lang)) if r)


def page_essentials(page: str, sections: tuple[str, ...], lang: str = LANGUAGE, left_out: tuple[str, ...] = ()) -> str:
    """The sections of a page a build needs when the whole page does not fit the output budget: from the main
    page the ones it holds, then from the language file the ones it holds, under its own header; the first line
    says what it keeps, which of its sections it leaves out and how to print it whole."""
    without = f", without {', '.join(left_out)}" if left_out else ""
    out = [f"(cut to its {', '.join(sections)} sections{without}: `{print_command(page, lang)}` prints it whole)\n"]
    for i, path in enumerate(page_files(page, lang)):
        text = path.read_text()
        parts = [f"## {title}\n{section(text, title).strip()}" for title in sections if section(text, title).strip()]
        if parts:
            out.append(("" if i == 0 else f"=== {page_label(path)} ===\n") + "\n\n".join(parts) + "\n")
    return "\n".join(out) + language_note(page, lang)


def page_note(page: str, lang: str = LANGUAGE) -> str:
    """The line printed instead of a page: missing, or left out to keep the output under the budget."""
    path = page_path(page)
    if not path.is_file():
        return f"=== {page}: no such feature page; the features skill lists them ===\n"
    return (
        f"=== features/{path.name}: not printed (output budget); print it alone: "
        f"lay_down.py {print_command(page, lang)} ===\n"
    )


def page_choices(page: str, lang: str = LANGUAGE) -> tuple[list[str], int]:
    """What `fit_pages` can print for a page, richest first: the page whole, each cut of ESSENTIAL_SECTIONS that keeps
    a set of sections no cut before it kept (none for a page without those sections), then the note to print it
    alone; and the index of its floor."""
    note = page_note(page, lang)
    if not page_path(page).is_file():
        return [note], 0
    texts = [p.read_text() for p in page_files(page, lang)]
    held = [s for s in ESSENTIAL_SECTIONS[0] if any(section(t, s).strip() for t in texts)]
    floor_key = tuple(s for s in ("app.yaml", "Code" if "Code" in held else "Rules") if s in held)
    choices, kept, floor = [page_whole(page, lang)], [], 0
    for sections in ESSENTIAL_SECTIONS:
        key = tuple(s for s in sections if s in held)
        if not key or key in kept:
            continue
        kept.append(key)
        if key == floor_key:
            floor = len(choices)
        left_out = tuple(s for s in held if s not in key)
        choices.append(f"=== features/{page_path(page).name} ===\n{page_essentials(page, key, lang, left_out)}\n")
    return [*choices, note], floor


def fit_pages(pages_to_print: list[str], used: int, lang: str = LANGUAGE) -> str:
    """The pages within OUTPUT_BUDGET, in the order asked: first each takes its floor (app.yaml and Code; app.yaml
    and Rules for a page without Code), or the richest smaller cut that fits, or the note to print it alone; then
    each in turn takes the richest cut, or the whole page, that still fits. A page never gives up its floor to a
    page asked before it that takes more."""
    options = [page_choices(page, lang) for page in pages_to_print]
    picks = [len(choices) - 1 for choices, _ in options]  # every page starts as its note, the least it can print

    def fits(i: int, k: int) -> bool:
        return used + sum(len(c[k if j == i else picks[j]]) for j, (c, _) in enumerate(options)) <= OUTPUT_BUDGET

    for i, (choices, floor) in enumerate(options):
        picks[i] = next((k for k in range(floor, len(choices)) if fits(i, k)), picks[i])
    for i in range(len(options)):
        picks[i] = next((k for k in range(picks[i]) if fits(i, k)), picks[i])
    return "".join(c[k] for (c, _), k in zip(options, picks))


def print_files(kind: str, start: str, app_dir: Path, extra_pages: list[str], lang: str = LANGUAGE) -> None:
    """Notes (or the page minus the blocks that became files), every app file, then the extra pages, cut to fit.

    When the first extra page would not fit whole, the start page's prose gives way first (its Rules
    stay): the extra page's blocks are what the build copies, the start's prose is what it already is.
    """
    printed = _targets(app_dir, PRINTED_FILES[lang])
    files = "".join(f"=== {p.relative_to(app_dir).as_posix()} ===\n{p.read_text()}\n" for p in printed)
    if kind == "recipe":
        head = f"=== RECIPE.md ({start}) ===\n{recipe_notes(start, lang)}\n"
    else:
        head = (
            f"=== features/{start}.md (its blocks are the app files below) ===\n"
            f"{page_without_laid_down_blocks(start, lang)}\n"
        )
        first = page_path(extra_pages[0]) if extra_pages else None
        budget = OUTPUT_BUDGET - TRAILER_RESERVE
        if (
            first is not None
            and first.is_file()
            and len(head) + len(files) + len(page_text(extra_pages[0], lang)) > budget
        ):
            rules = page_rules(start, lang)
            head = (
                f"=== features/{start}.md: its blocks are the app files below; its prose is left out to fit the "
                f"output (`{print_command(start, lang)}` prints it whole); its Rules: ===\n{rules}\n"
            )
    sys.stdout.write(head + files + fit_pages(extra_pages, len(head) + len(files) + TRAILER_RESERVE, lang))


def print_pages(pages_to_print: list[str], lang: str = LANGUAGE) -> int:
    """`--print`: the pages with their files in the app's language, within the output budget, for an app that
    already exists."""
    missing = [p for p in pages_to_print if not page_path(p).is_file()]
    if missing:
        names = ", ".join(sorted(p.stem for p in FEATURES_DIR.glob("*.md") if p.name != "SKILL.md"))
        raise SystemExit(f"no feature page {missing}; the pages are: {names}")
    sys.stdout.write(fit_pages(pages_to_print, 0, lang))
    return 0


def parse_renames(items: list[str]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for item in items:
        if "=" not in item:
            raise SystemExit(f"--rename takes <placeholder>=<new name>, got {item!r}")
        old, new = item.split("=", 1)
        if not old or not new:
            raise SystemExit(f"--rename takes <placeholder>=<new name>, got {item!r}")
        mapping[old] = new
    return mapping


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "start",
        metavar="RECIPE_OR_PAGE",
        nargs="?",
        help=f"a recipe ({', '.join(recipes())}; Java: {', '.join(recipes('java')) or 'none'}; "
        f"C#: {', '.join(recipes('csharp')) or 'none'}) or a feature page",
    )
    ap.add_argument("--name", help="app name (kebab-case unless the user named it)")
    ap.add_argument("--dir", default=None, help="app directory (default: ./<name>; `.` for the current one)")
    ap.add_argument("--title", default=None, help="app.yaml title (default: from the name)")
    ap.add_argument("--description", default=None, help="app.yaml and project description, up to 256 characters")
    ap.add_argument("--rename", action="append", default=[], metavar="OLD=NEW", help="placeholder to rename")
    ap.add_argument("--page", action="append", default=[], metavar="PAGE", help="feature page to print as well")
    ap.add_argument(
        "--lang",
        choices=LANGUAGES,
        default=None,
        help="the app's language: which recipes and scaffold a start lays down on, which language file a page "
        "prints with (default for --print: java when the current directory holds a pom.xml, csharp when it holds a "
        "a *.csproj under src/, or a *.slnx or *.sln and no main.py, else python)",
    )
    ap.add_argument(
        "--no-sync",
        action="store_true",
        help="do not run `uv sync` (Python), `./mvnw -B -q -DskipTests compile` (Java) or `dotnet build -v q` (C#) "
        "after laying the app down",
    )
    ap.add_argument("--quiet", action="store_true", help="do not print the files afterwards")
    ap.add_argument("--print", nargs="+", default=[], metavar="PAGE", help="print feature pages only (an existing app)")
    a = ap.parse_args(argv)

    if a.print and not a.start:
        return print_pages(a.print, a.lang or detect_language(Path.cwd()))
    if not a.start or not a.name:
        ap.error("RECIPE_OR_PAGE and --name are required to lay an app down (or --print PAGE... alone)")
    lang = a.lang or LANGUAGE
    kind = resolve(a.start, lang)
    if not re.fullmatch(r"[a-z0-9]([-a-z0-9]*[a-z0-9])?", a.name):
        raise SystemExit(f"--name {a.name!r}: app.yaml names are kebab-case ([a-z0-9-])")
    app_dir = Path(a.dir or f"./{a.name}").resolve()
    if (app_dir / "app.yaml").exists():
        raise SystemExit(
            f"{app_dir} already holds an app.yaml: change an existing app in place (features/existing-apps.md)"
        )
    title = a.title or default_title(a.name)
    description = (a.description or f"{title} Kelvin app").strip()
    if len(description) > 256:
        raise SystemExit("--description is longer than 256 characters (the app.yaml limit)")
    mapping = parse_renames(a.rename)

    app_dir.mkdir(parents=True, exist_ok=True)
    if kind == "recipe":
        assemble(a.start, app_dir, a.name, description, lang, title)
    else:
        assemble_page(a.start, app_dir, a.name, title, description, lang)
    counts = rename(app_dir, mapping, lang)
    set_header(app_dir, a.name, title, description)
    unused = [old for old, n in counts.items() if n == 0]
    if unused:
        print(f"warning: no occurrence of {unused} in {a.start}; check the placeholders column", file=sys.stderr)

    if not a.no_sync:  # uv sync, or the Maven compile: the SDK resolves before the model writes code
        sync = subprocess.run(list(SYNC[lang]), cwd=app_dir, capture_output=True, text=True)
        if sync.returncode != 0:
            sys.stderr.write(sync.stdout + sync.stderr + f"\n{' '.join(SYNC[lang])} failed in {app_dir}\n")
            return sync.returncode
    if not a.quiet:
        print_files(kind, a.start, app_dir, a.page, lang)
    print(f"=== laid down {a.start} as {a.name} in {app_dir}; renamed {dict(counts)} ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
