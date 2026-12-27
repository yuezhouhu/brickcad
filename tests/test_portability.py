"""Every text-mode file access names utf-8 as its encoding, so non-ASCII text reads and writes the same on Windows
as on Linux or macOS whatever code page the console happens to use. This walks the source tree with ast and lists
any text-mode open(), io.open, Path.open, read_text(), write_text(), gzip.open in text mode, NamedTemporaryFile in
text mode or subprocess.run/Popen/check_output with text=True that leaves the encoding to the platform."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _root_name(node):
    """The name a chain of attributes, subscriptions or calls starts from, or None for an expression such as a / b."""
    while True:
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            node = node.value
        elif isinstance(node, ast.Subscript):
            node = node.value
        elif isinstance(node, ast.Call):
            node = node.func
        else:
            return None


def _keyword(call, name):
    for kw in call.keywords:
        if kw.arg == name:
            return kw.value
    return None


def _arg(call, index, name):
    if len(call.args) > index:
        return call.args[index]
    return _keyword(call, name)


def _encoded(call):
    """Whether the call names an encoding; encoding=None is the platform default and does not count."""
    enc = _keyword(call, "encoding")
    return enc is not None and not (isinstance(enc, ast.Constant) and enc.value is None)


def _is_true(node):
    return isinstance(node, ast.Constant) and node.value is True


def _constant(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _text_mode(node):
    """Whether a mode expression is text mode, or None when the mode is not a literal we can read."""
    if node is None:
        return True  # open() and Path.open() default to "r"
    mode = _constant(node)
    if mode is None:
        return None
    return "b" not in mode


def _module_context(tree):
    """Names in one module that point at imported modules or non-file objects, so their .open is not Path.open."""
    modules = {}
    imported = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    modules[alias.asname] = alias.name
                else:
                    first = alias.name.split(".")[0]
                    modules[first] = first
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            for alias in node.names:
                imported[alias.asname or alias.name] = (module, alias.name)
    # Any imported name other than path's own classes and the modules whose open this scan understands is an
    # object of another class (PIL's Image, webbrowser, a Session, ZipFile), never a Path.
    known = {"pathlib", "io", "gzip", "tempfile", "subprocess", "builtins"}
    non_file = {"self", "cls"}
    non_file.update(modules)
    for name, (module, _orig) in imported.items():
        if module not in known:
            non_file.add(name)
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and any(
            isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == "open" for item in node.body
        ):
            non_file.add(node.name)
    # A variable holding the result of using one of those objects, such as zf = ZipFile(...) or im = Image.open(...).
    for _ in range(2):
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                targets, value = node.targets, node.value
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                targets, value = [node.target], node.value
            elif isinstance(node, (ast.With, ast.AsyncWith)):
                for item in node.items:
                    if isinstance(item.optional_vars, ast.Name) and _root_name(item.context_expr) in non_file:
                        non_file.add(item.optional_vars.id)
                continue
            else:
                continue
            if isinstance(value, ast.Call) and _root_name(value.func) in non_file:
                for target in targets:
                    if isinstance(target, ast.Name):
                        non_file.add(target.id)
    return modules, imported, non_file


class _Scan(ast.NodeVisitor):
    def __init__(self, path, modules, imported, non_file):
        self.path = path
        self.modules = modules
        self.imported = imported
        self.non_file = non_file
        self.missing = []

    def _flag(self, node, what):
        self.missing.append(f"{self.path}:{node.lineno} {what}")

    def visit_Call(self, node):
        self._check(node)
        self.generic_visit(node)

    def _kind(self, func):
        """What kind of call this is: open, path (Path.open), gzip, temp (NamedTemporaryFile), proc (subprocess)."""
        if isinstance(func, ast.Name):
            name = func.id
            if name in self.imported:
                module, orig = self.imported[name]
                if orig == "open" and module in ("io", "builtins"):
                    return "open"
                if orig == "open" and module == "gzip":
                    return "gzip"
                if orig == "NamedTemporaryFile" and module == "tempfile":
                    return "temp"
                if orig in ("run", "Popen", "check_output") and module == "subprocess":
                    return "proc"
                return None
            if name == "open":
                return "open"
            if name == "NamedTemporaryFile":
                return "temp"
            if name in ("run", "Popen", "check_output"):
                return "proc"
            return None
        if isinstance(func, ast.Attribute):
            owner = func.value
            if func.attr == "open":
                if isinstance(owner, ast.Name):
                    module = self.modules.get(owner.id)
                    if module == "io":
                        return "open"
                    if module == "gzip":
                        return "gzip"
                    if owner.id in self.non_file:
                        return None
                    return "path"
                if _root_name(owner) in self.non_file:
                    return None
                return "path"
            if func.attr == "NamedTemporaryFile" and self.modules.get(_root_name(owner)) == "tempfile":
                return "temp"
            if func.attr in ("run", "Popen", "check_output") and self.modules.get(_root_name(owner)) == "subprocess":
                return "proc"
            return None
        return None

    def _check(self, call):
        kind = self._kind(call.func)
        if kind in ("open", "path"):
            mode_node = _arg(call, 0 if kind == "path" else 1, "mode")
            text = _text_mode(mode_node)
            if text and not _encoded(call):
                self._flag(call, "Path.open" if kind == "path" else "open")
            return
        if kind == "gzip":
            mode_node = _arg(call, 1, "mode")
            mode = _constant(mode_node)
            if mode is not None and "t" in mode and "b" not in mode and not _encoded(call):
                self._flag(call, "gzip.open")
            return
        if kind == "temp":
            mode_node = _arg(call, 0, "mode")
            if mode_node is None:
                return  # NamedTemporaryFile defaults to "w+b", binary
            mode = _constant(mode_node)
            text = "b" not in mode if mode is not None else _is_true(_keyword(call, "text"))
            if text and not _encoded(call):
                self._flag(call, "NamedTemporaryFile")
            return
        if kind == "proc":
            if _keyword(call, "encoding") is None and (
                _is_true(_keyword(call, "text")) or _is_true(_keyword(call, "universal_newlines"))
            ):
                self._flag(call, "subprocess")
            return
        func = call.func
        if isinstance(func, ast.Attribute) and func.attr in ("read_text", "write_text"):
            if not _encoded(call):
                self._flag(call, func.attr)
        elif isinstance(func, ast.Name) and func.id in ("read_text", "write_text"):
            if not _encoded(call):
                self._flag(call, func.id)


def scan_file(path, root=ROOT):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules, imported, non_file = _module_context(tree)
    scan = _Scan(path.relative_to(root).as_posix(), modules, imported, non_file)
    scan.visit(tree)
    return scan.missing


def scan(paths):
    missing = []
    for tree_path in paths:
        files = [tree_path] if tree_path.is_file() else sorted(tree_path.rglob("*.py"))
        for path in files:
            missing.extend(scan_file(path))
    return sorted(missing)


def test_text_mode_access_names_utf8():
    missing = scan([ROOT / "src" / "brickcad", ROOT / "scripts"])
    assert not missing, "text-mode access without encoding:\n" + "\n".join(missing)
