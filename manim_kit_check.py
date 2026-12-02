"""Runs Manim for ``manim-kit render``, checks layouts, and lints scene files.

This file runs inside the tool venv:

    python manim_kit_check.py render ARGS...   same arguments as ``manim render``
    python manim_kit_check.py lint FILE        static checks

``render`` is Manim's own CLI with two additions. An error is reported as the
message, the lines of the scene file that led to it and the LaTeX log lines
(``MANIM_KIT_TRACEBACK=1`` keeps Manim's full traceback). With ``MANIM_KIT_CHECK=1``
each play/wait is recorded, the layout is checked after it, and the settled frames
are tiled into one contact sheet under ``<media>/checks/<file-stem>/``.

Nothing here imports manim at module level, so the tests can import this file on
the host interpreter.

Parts are adapted from manimkit by Thor Whalen (MIT, https://github.com/thorwhalen/manimkit);
the notice is in LICENSE-manimkit.txt.
"""

import ast
import builtins
import difflib
import importlib
import os
import re
import sys
import traceback
from pathlib import Path

EDGE_TOLERANCE = 0.05      # scene units a text may poke past the frame edge
SHAPE_TOLERANCE = 0.15     # the same for shapes
MIN_OPACITY = 0.05         # below this a mobject counts as invisible
SOLID_OPACITY = 0.5        # fill that hides what lies under it
TEXT_OVERLAP = 0.05        # share of the smaller text's glyph area
GLYPH_SHRINK = 0.1         # per side, of a glyph box, before testing for crossing lines
MAX_WARNINGS = 15
MAX_TILES = 12
SHEET_COLUMNS = 3
TILE_WIDTH = 640
CAPTION_HEIGHT = 26

# Names that LLMs and old tutorials use and Manim Community does not define.
OLD_NAMES = {
    "ShowCreation": "Create",
    "TextMobject": "Text or Tex",
    "TexMobject": "MathTex",
    "TexText": "Tex",
    "GraphScene": "a plain Scene with Axes",
    "FadeInFrom": "FadeIn(m, shift=...)",
    "FadeInFromDown": "FadeIn(m, shift=UP)",
    "FadeInFromLarge": "FadeIn(m, scale=...)",
    "FadeOutAndShift": "FadeOut(m, shift=...)",
    "ShowCreationThenDestruction": "ShowPassingFlash(m.copy())",
    "InteractiveScene": "Scene",
}
# Method names of the old API, checked as attribute calls.
OLD_METHODS = {
    "get_graph": "axes.plot(f, x_range=[a, b])",
    "setup_axes": "axes = Axes(...)",
}
TEX_CLASSES = {"Tex", "MathTex", "SingleStringMathTex", "Title"}
# Modules whose star import can be resolved without running the user's code.
STAR_MODULES = {"manim", "manim_voiceover", "numpy", "math"}


# --- lint ----------------------------------------------------------------------------

def _called_name(node):
    f = node.func
    return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""


def suggest(name, known):
    """' — use X' for a name Manim lacks, or '' when nothing is close."""
    if name in OLD_NAMES:
        return f" — use {OLD_NAMES[name]}"
    close = difflib.get_close_matches(name, known, n=3, cutoff=0.7)
    return f" — did you mean {', '.join(close)}?" if close else ""


def _animate_target(node):
    """Source of ``m`` in ``m.animate.a().b()``, or None."""
    while isinstance(node, (ast.Call, ast.Attribute)):
        if isinstance(node, ast.Attribute) and node.attr == "animate":
            return ast.unparse(node.value)
        node = node.func if isinstance(node, ast.Call) else node.value
    return None


def lint_source(source, manim_names=None, star_names=None):
    """Sorted ``(line, message)`` findings for a scene file.

    *manim_names*: every name ``manim`` exports, or None to skip the name checks.
    *star_names*: callable(module) -> names of ``from module import *``, or None for a
    module that cannot be resolved; then bare names are not checked.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [(exc.lineno or 0, f"SyntaxError: {exc.msg}")]

    found = []
    nodes = list(ast.walk(tree))
    for node in nodes:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            modules = [node.module or ""] if isinstance(node, ast.ImportFrom) else [a.name for a in node.names]
            if any(m.split(".")[0] == "manimlib" for m in modules):
                found.append((node.lineno, "manimlib is ManimGL — use `from manim import *`"))
        elif isinstance(node, ast.ClassDef):
            for stmt in node.body:
                if isinstance(stmt, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id == "CONFIG" for t in stmt.targets
                ):
                    found.append((stmt.lineno, "CONFIG dicts are ManimGL — pass constructor arguments"))
        elif isinstance(node, ast.Call):
            name = _called_name(node)
            if isinstance(node.func, ast.Attribute) and name in OLD_METHODS:
                found.append((node.lineno, f"`.{name}()` is the old API — use {OLD_METHODS[name]}"))
            if name == "Code" and any(k.arg == "code" for k in node.keywords):
                found.append((node.lineno, "Code(code=...) was renamed — use code_string= or code_file="))
            if name in TEX_CLASSES:
                for arg in node.args:
                    if not (isinstance(arg, ast.Constant) and isinstance(arg.value, str)):
                        continue
                    if re.search(r"[\a\b\f\t\v\r]", arg.value):
                        found.append((arg.lineno, "TeX string holds a control character — use a raw string r'...'"))
                    if name == "MathTex" and arg.value.lstrip().startswith("$"):
                        found.append((arg.lineno, "MathTex is already math mode — drop the $"))
            if name == "play":
                targets = [t for t in map(_animate_target, node.args) if t]
                for t in sorted({t for t in targets if targets.count(t) > 1}):
                    found.append((node.lineno, f"two .animate on `{t}` in one play: only the last one runs — "
                                               "chain them"))

    if manim_names is not None:
        found += _name_findings(nodes, set(manim_names), star_names or (lambda module: None))
    return sorted(set(found))


def _name_findings(nodes, manim_names, star_names):
    found, defined, aliases = [], set(dir(builtins)) | {"__file__", "__name__", "__doc__"}, set()
    resolvable = True
    for node in nodes:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            defined.add(node.name)
        elif isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            defined.add(node.id)
        elif isinstance(node, ast.arg):
            defined.add(node.arg)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            defined.add(node.name)
        elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
            defined.add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            defined.add(node.rest)
        elif isinstance(node, ast.Import):
            for a in node.names:
                defined.add((a.asname or a.name).split(".")[0])
                if a.name == "manim":
                    aliases.add(a.asname or a.name)
        elif isinstance(node, ast.ImportFrom):
            for a in node.names:
                if a.name == "*":
                    names = manim_names if node.module == "manim" else star_names(node.module)
                    if names is None:
                        resolvable = False
                    else:
                        defined |= set(names)
                    continue
                defined.add(a.asname or a.name)
                if node.module == "manim" and a.name not in manim_names:
                    found.append((node.lineno, f"manim has no `{a.name}`{suggest(a.name, manim_names)}"))
    seen = set()
    for node in nodes:
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if resolvable and node.id not in defined and node.id not in seen:
                seen.add(node.id)
                found.append((node.lineno, f"`{node.id}` is not defined here or by manim"
                                           f"{suggest(node.id, manim_names)}"))
        elif (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
              and node.value.id in aliases and node.attr not in manim_names):
            found.append((node.lineno, f"manim has no `{node.attr}`{suggest(node.attr, manim_names)}"))
    return found


def _star_names(module):
    if module not in STAR_MODULES:
        return None
    try:
        mod = importlib.import_module(module)
    except ImportError:
        return None
    return getattr(mod, "__all__", None) or [n for n in dir(mod) if not n.startswith("_")]


def _import_manim_quietly():
    """Import manim without the banner manim-voiceover prints when SoX is absent."""
    saved = os.dup(1), os.dup(2)
    null = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(null, 1)
        os.dup2(null, 2)
        import manim
        sys.stdout.flush()
        sys.stderr.flush()
    finally:
        for fd, target in zip(saved, (1, 2)):
            os.dup2(fd, target)
            os.close(fd)
        os.close(null)
    return manim


def lint_file(path):
    manim = _import_manim_quietly()
    return lint_source(Path(path).read_text(encoding="utf-8"), dir(manim), _star_names)


# --- errors --------------------------------------------------------------------------

ERROR_HINTS = [
    (r"latex error", "use raw strings; MathTex for math, Tex for text with $...$; no Unicode in TeX"),
    (r"could not be broadcast together|index 2 is out of bounds",
     "manim points are 3D: write [x, y, 0], or axes.c2p(x, y)"),
    (r"zip\(\) argument \d+ is longer",
     "in a LinearTransformationScene register titles and labels with add_foreground_mobject"),
]


def short_error(exc, scene_file, known=()):
    """Lines describing *exc*: message, the scene file's own lines, hint, LaTeX log."""
    scene_file = Path(scene_file).resolve()
    lines = [f"{type(exc).__name__}: {exc}"]
    frames = traceback.extract_tb(exc.__traceback__)
    if isinstance(exc, SyntaxError) and exc.filename:
        lines.append(f"  {Path(exc.filename).name}:{exc.lineno}: {(exc.text or '').strip()}")
    own = [f for f in frames if Path(f.filename).resolve() == scene_file]
    for f in own[-3:]:
        lines.append(f"  {scene_file.name}:{f.lineno}: {(f.line or '').strip()}")
    if frames and (not own or frames[-1] is not own[-1]):
        last = frames[-1]
        lines.append(f"  raised in {Path(last.filename).name}:{last.lineno} {last.name}()")
    hint = next((h for pattern, h in ERROR_HINTS if re.search(pattern, str(exc))), "")
    if isinstance(exc, NameError) and getattr(exc, "name", None):
        hint = suggest(exc.name, list(known)).lstrip(" —")
    if hint:
        lines.append(f"  hint: {hint}")
    return lines + latex_log_lines(str(exc))


def latex_log_lines(message, limit=12):
    """The '!' lines (and the line after each) of the LaTeX log named in *message*."""
    m = re.search(r"(\S+\.log)", message)
    if not m or not os.path.isfile(m.group(1)):
        return []
    log = Path(m.group(1)).read_text(encoding="utf-8", errors="replace").splitlines()
    out = []
    for i, line in enumerate(log):
        if line.startswith("!"):
            out += [f"  latex: {x.strip()}" for x in log[i:i + 2]]
    return out[:limit]


# --- geometry ------------------------------------------------------------------------
# Boxes are (left, right, bottom, top).

def intersection(a, b):
    w = min(a[1], b[1]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[2], b[2])
    return w * h if w > 0 and h > 0 else 0.0


def area(box):
    return max(box[1] - box[0], 0.0) * max(box[3] - box[2], 0.0)


def contains(outer, inner):
    return outer[0] <= inner[0] and outer[1] >= inner[1] and outer[2] <= inner[2] and outer[3] >= inner[3]


def outside_edges(box, frame, tolerance):
    """Which frame edges *box* crosses, as text; '' if inside or entirely outside."""
    if not intersection(box, frame):
        return ""
    over = {"left": frame[0] - box[0], "right": box[1] - frame[1],
            "bottom": frame[2] - box[2], "top": box[3] - frame[3]}
    return ", ".join(f"{side} by {d:.2f}" for side, d in over.items() if d > tolerance)


def segment_hits_box(p, q, box):
    """Does the segment p-q touch the box? (clip the segment against each side)"""
    lo, hi = 0.0, 1.0
    for start, delta, low, high in ((p[0], q[0] - p[0], box[0], box[1]), (p[1], q[1] - p[1], box[2], box[3])):
        if abs(delta) < 1e-12:
            if not low <= start <= high:
                return False
            continue
        a, b = sorted(((low - start) / delta, (high - start) / delta))
        lo, hi = max(lo, a), min(hi, b)
        if lo > hi:
            return False
    return True


def shrink(box, share):
    dx, dy = (box[1] - box[0]) * share, (box[3] - box[2]) * share
    return (box[0] + dx, box[1] - dx, box[2] + dy, box[3] - dy)


def pick_evenly(items, n):
    if len(items) <= n:
        return list(items)
    return [items[round(i * (len(items) - 1) / (n - 1))] for i in range(n)]


# --- probe ---------------------------------------------------------------------------

class Text:
    """A text on screen: its mobject, glyph boxes, bounding box and draw position."""

    def __init__(self, mob, label, glyphs, order):
        self.mob, self.label, self.glyphs, self.order = mob, label, glyphs, order
        self.box = (min(g[0] for g in glyphs), max(g[1] for g in glyphs),
                    min(g[2] for g in glyphs), max(g[3] for g in glyphs))
        self.family = {id(x) for x in mob.get_family()}


class Probe:
    """Records one scene's plays, layout warnings and settled frames."""

    def __init__(self, scene_file):
        import manim
        self.m = manim
        self.scene_file = str(Path(scene_file).resolve())
        self.timeline, self.warnings, self.frames = [], {}, []
        self.depth = 0
        self.tracker = None
        self.text_types = self._types("Text", "MarkupText", "SingleStringMathTex", "DecimalNumber", "Code")
        # Shapes that are meant to touch text, and grids that run behind everything.
        self.exempt_types = self._types("SurroundingRectangle", "BackgroundRectangle", "Underline", "Cross",
                                        "Brace", "CoordinateSystem", "NumberLine")

    def _types(self, *names):
        return tuple(getattr(self.m, n) for n in names if hasattr(self.m, n))

    # recording
    def user_line(self):
        f = sys._getframe(1)
        while f is not None:
            if os.path.realpath(f.f_code.co_filename) == self.scene_file:
                return f.f_lineno
            f = f.f_back
        return None

    def before(self, scene):
        tracker = getattr(scene, "current_tracker", None)
        if tracker is not None and tracker is not self.tracker:
            self.tracker = tracker
            text = " ".join(str(getattr(tracker, "data", {}).get("input_text", "")).split())
            text = re.sub(r"<bookmark[^>]*>\s*", "", text)
            start = float(scene.renderer.time)
            self.timeline.append((start, start + float(tracker.duration), f'voice "{text[:50]}"', None))

    def after(self, scene, start, args, line):
        names = [describe(a) for a in args]
        waiting = all(n == "Wait" for n in names)
        what = "wait" if waiting else ", ".join(f"{n} x{names.count(n)}" if names.count(n) > 1 else n
                                                for n in dict.fromkeys(names))
        self.timeline.append((start, float(scene.renderer.time), what, line))
        self.check(scene, line)
        self.capture(scene, waiting)

    def capture(self, scene, waiting):
        """Keep the settled frame. A wait replaces the frame before it."""
        from PIL import Image
        renderer = scene.renderer
        if not hasattr(renderer.camera, "pixel_array"):
            return  # OpenGL renderer
        static, pixels = renderer.static_image, renderer.camera.pixel_array.copy()
        try:
            renderer.static_image = None  # otherwise still objects are drawn twice
            renderer.update_frame(scene)
            image = Image.fromarray(renderer.get_frame())
        finally:
            renderer.static_image = static
            renderer.camera.pixel_array = pixels
        if image.mode == "RGBA":  # transparent render
            black = Image.new("RGBA", image.size, "black")
            image = Image.alpha_composite(black, image)
        image = image.convert("RGB")
        image.thumbnail((TILE_WIDTH, TILE_WIDTH))
        if waiting and self.frames:
            self.frames.pop()
        self.frames.append((float(renderer.time), image))

    # layout
    def warn(self, scene, kind, key, message, line):
        if (kind, key) not in self.warnings:
            self.warnings[(kind, key)] = (float(scene.renderer.time), kind, message, line)

    def frame_box(self, scene):
        frame = getattr(scene.camera, "frame", None)
        if frame is not None:
            x, y = frame.get_center()[:2]
            return (x - frame.width / 2, x + frame.width / 2, y - frame.height / 2, y + frame.height / 2)
        w, h = self.m.config.frame_width, self.m.config.frame_height
        return (-w / 2, w / 2, -h / 2, h / 2)

    @staticmethod
    def box_of(mob):
        pts = mob.points
        return (pts[:, 0].min(), pts[:, 0].max(), pts[:, 1].min(), pts[:, 1].max())

    def opacities(self, mob):
        """(fill, stroke) opacity; a stroke of width 0 counts as invisible."""
        if not isinstance(mob, self.m.VMobject):
            return 1.0, 0.0  # images
        stroke = float(mob.get_stroke_opacity()) if float(mob.get_stroke_width()) > 0 else 0.0
        return float(mob.get_fill_opacity()), stroke

    def label(self, mob):
        for attr in ("original_text", "tex_string", "text"):
            s = getattr(mob, attr, None)
            if isinstance(s, str) and s.strip():
                s = " ".join(s.split())
                return f"{type(mob).__name__}({s[:40]!r})"
        if isinstance(mob, self._types("DecimalNumber")):
            return f"{type(mob).__name__}({mob.get_value():g})"
        return type(mob).__name__

    def text_mobjects(self, mob):
        if isinstance(mob, self.text_types):
            return [mob]
        return [t for sub in mob.submobjects for t in self.text_mobjects(sub)]

    def is_visible(self, mob):
        return len(mob.points) > 0 and max(self.opacities(mob)) > MIN_OPACITY

    def check(self, scene, line):
        tops = list(scene.mobjects)
        three_d = isinstance(scene, self._types("ThreeDScene"))
        if three_d:  # only fixed overlays sit where their coordinates say
            fixed = getattr(scene.camera, "fixed_in_frame_mobjects", ())
            tops = [t for t in tops if t in fixed]
        members = sorted((x for t in tops for x in t.get_family()), key=lambda x: x.z_index)
        order = {}
        for i, x in enumerate(members):
            order[id(x)] = i
        frame = self.frame_box(scene)
        zoomed = frame[1] - frame[0] < self.m.config.frame_width * 0.98

        texts, seen = [], set()
        for top in tops:
            for mob in self.text_mobjects(top):
                glyphs = [self.box_of(g) for g in mob.get_family() if self.is_visible(g)]
                if glyphs and id(mob) not in seen:
                    seen.add(id(mob))
                    texts.append(Text(mob, self.label(mob), glyphs, max(order[id(g)] for g in mob.get_family())))
        texts = [t for t in texts if intersection(t.box, frame)]

        if not zoomed:
            self.check_edges(scene, tops, texts, frame, line)
        self.check_text_pairs(scene, texts, line)
        self.check_crossings(scene, tops, texts, members, order, line)

    def check_edges(self, scene, tops, texts, frame, line):
        for t in texts:
            edges = outside_edges(t.box, frame, EDGE_TOLERANCE)
            if edges:
                self.warn(scene, "cut-off", t.label, f"{t.label} leaves the frame ({edges})", line)
        for top in tops:
            parts = [self.box_of(x) for x in top.get_family() if self.is_visible(x)]
            if not parts or self.text_mobjects(top) or isinstance(top, self._types("CoordinateSystem")):
                continue
            box = (min(p[0] for p in parts), max(p[1] for p in parts),
                   min(p[2] for p in parts), max(p[3] for p in parts))
            if box[1] - box[0] >= frame[1] - frame[0] or box[3] - box[2] >= frame[3] - frame[2]:
                continue  # a backdrop
            edges = outside_edges(box, frame, SHAPE_TOLERANCE)
            if edges:
                name = self.label(top)
                self.warn(scene, "offscreen", name, f"{name} leaves the frame ({edges})", line)

    def check_text_pairs(self, scene, texts, line):
        for i, a in enumerate(texts):
            for b in texts[i + 1:]:
                if not intersection(a.box, b.box):
                    continue
                if a.label == b.label and all(abs(x - y) < 0.05 for x, y in zip(a.box, b.box)):
                    continue  # the same text twice in the same place looks like one
                shared = sum(intersection(g, h) for g in a.glyphs for h in b.glyphs)
                smaller = min(sum(map(area, a.glyphs)), sum(map(area, b.glyphs)))
                if smaller > 0 and shared / smaller > TEXT_OVERLAP:
                    key = tuple(sorted((a.label, b.label)))
                    self.warn(scene, "overlap", key, f"{a.label} overlaps {b.label}", line)

    def check_crossings(self, scene, tops, texts, members, order, line):
        exempt = {id(x) for top in tops for x in self._exempt_members(top)}
        text_members = {i for t in texts for i in t.family}
        solids, lines = [], []
        for x in members:
            if id(x) in text_members or not self.is_visible(x):
                continue
            fill, stroke = self.opacities(x)
            if fill >= SOLID_OPACITY:
                solids.append((order[id(x)], self.box_of(x)))
            if id(x) not in exempt and stroke > MIN_OPACITY:
                lines.append((x, order[id(x)], self.box_of(x)))
        for t in texts:
            glyphs = [shrink(g, GLYPH_SHRINK) for g in t.glyphs]
            for x, position, box in lines:
                if not self._touches(box, t.box):
                    continue
                hidden = any(position < p < t.order and contains(b, t.box) for p, b in solids)
                if hidden:
                    continue
                if any(segment_hits_box(p, q, g) for p, q in segments(x) for g in glyphs):
                    owner = type(x).__name__
                    self.warn(scene, "crossed", (t.label, owner), f"{t.label} is crossed by a {owner}", line)

    @staticmethod
    def _touches(a, b):
        return a[0] <= b[1] and a[1] >= b[0] and a[2] <= b[3] and a[3] >= b[2]

    def _exempt_members(self, mob):
        if isinstance(mob, self.exempt_types):
            return mob.get_family()
        return [x for sub in mob.submobjects for x in self._exempt_members(sub)]

    # report
    def report(self, name, sheet):
        out = [f"Check {name}:"]
        out += [f"  {a:6.2f}-{b:6.2f}s  {what}" + (f"  (line {n})" if n else "") for a, b, what, n in self.timeline]
        out.append(f"  length {max((b for _, b, w, _ in self.timeline), default=0.0):.2f}s")
        warnings = sorted(self.warnings.values(), key=lambda w: w[0])
        for t, kind, message, n in warnings[:MAX_WARNINGS]:
            out.append(f"  ⚠️  {t:.2f}s [{kind}] {message}" + (f"  (line {n})" if n else ""))
        if len(warnings) > MAX_WARNINGS:
            out.append(f"  ... and {len(warnings) - MAX_WARNINGS} more warnings")
        if not warnings:
            out.append("  no layout warnings")
        if sheet:
            out.append(f"  contact sheet (look at it): {sheet}")
        return "\n".join(out)

    def write_sheet(self, path):
        from PIL import Image, ImageDraw, ImageFont
        frames = pick_evenly(self.frames, MAX_TILES)
        if not frames:
            return None
        w, h = frames[0][1].size
        columns = min(SHEET_COLUMNS, len(frames))
        rows = -(-len(frames) // columns)
        sheet = Image.new("RGB", (columns * w, rows * (h + CAPTION_HEIGHT)), "white")
        draw = ImageDraw.Draw(sheet)
        font = ImageFont.load_default(size=CAPTION_HEIGHT - 8)
        for i, (t, image) in enumerate(frames):
            x, y = i % columns * w, i // columns * (h + CAPTION_HEIGHT)
            draw.text((x + 6, y + 2), f"{t:.2f}s", fill="black", font=font)
            sheet.paste(image, (x, y + CAPTION_HEIGHT))
        path.parent.mkdir(parents=True, exist_ok=True)
        sheet.save(path)
        return path


def describe(animation):
    """'Create(Circle)' or 'Circle.animate.shift' for one argument of play()."""
    name = type(animation).__name__
    mob = getattr(animation, "mobject", None)
    if name == "Wait" or mob is None:
        return name
    if name == "_AnimationBuilder":
        calls = [getattr(getattr(m, "method", None), "__name__", "?") for m in animation.methods]
        return ".".join([type(mob).__name__, "animate", *calls])
    return f"{name}({type(mob).__name__})"


def segments(mob):
    """Short straight pieces along a VMobject's cubic curves, as (p, q) pairs."""
    pts = mob.points
    ts = (0.0, 0.25, 0.5, 0.75, 1.0)
    for i in range(0, len(pts) - 3, 4):
        a, b, c, d = (p[:2] for p in pts[i:i + 4])
        curve = [(1 - t) ** 3 * a + 3 * (1 - t) ** 2 * t * b + 3 * (1 - t) * t ** 2 * c + t ** 3 * d for t in ts]
        yield from zip(curve, curve[1:])


# --- render --------------------------------------------------------------------------

def install_hooks(check, full_traceback):
    """Wrap Scene.render (errors, report) and, with *check*, Scene.play (probe)."""
    import manim
    from manim import Scene, config
    render, play = Scene.render, Scene.play
    probes = {}

    def checked_play(scene, *args, **kwargs):
        probe = probes.get(id(scene))
        if probe is None or probe.depth:
            return play(scene, *args, **kwargs)
        start, line = float(scene.renderer.time), probe.user_line()
        probe.before(scene)
        probe.depth += 1
        try:
            result = play(scene, *args, **kwargs)
        finally:
            probe.depth -= 1
        try:
            probe.after(scene, start, args, line)
        except Exception as exc:  # a probe bug must not cost the render
            probe.warnings.setdefault(("probe", str(exc)), (start, "probe", f"check failed here: {exc}", line))
        return result

    def hooked_render(scene, *args, **kwargs):
        scene_file = config.input_file
        name = type(scene).__name__
        if check:
            probes[id(scene)] = Probe(scene_file)
        try:
            result = render(scene, *args, **kwargs)
        except Exception as exc:
            if full_traceback:
                raise
            print(f"  ❌ {name} failed", file=sys.stderr)
            print("\n".join("  " + x for x in short_error(exc, scene_file, dir(manim))), file=sys.stderr)
            leave(1)
        probe = probes.pop(id(scene), None)
        if probe:
            sheet = None
            try:
                media = Path(config.get_dir("media_dir"))
                sheet = probe.write_sheet(media.absolute() / "checks" / Path(scene_file).stem / f"{name}.png")
            except Exception as exc:
                print(f"  ⚠️  no contact sheet: {exc}", file=sys.stderr)
            print(probe.report(name, sheet), flush=True)
        return result

    Scene.render = hooked_render
    if check:
        Scene.play = checked_play


def leave(code):
    """Exit at once: after an error inside play, Manim's movie-writer thread may never stop."""
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)


def run_render(args):
    sys.path[0] = os.getcwd()  # what `python -m manim` does
    from manim import config
    from manim.__main__ import main as manim_main
    import manim
    full = os.environ.get("MANIM_KIT_TRACEBACK") == "1"
    install_hooks(os.environ.get("MANIM_KIT_CHECK") == "1", full)
    sys.argv = ["manim", "render", *args]
    try:
        manim_main(prog_name="manim")
    except Exception as exc:  # e.g. the scene file fails at import
        if full:
            raise
        scene_file = config.input_file or next((a for a in args if a.endswith(".py")), "")
        print("  ❌ the scene file could not be loaded", file=sys.stderr)
        print("\n".join("  " + x for x in short_error(exc, scene_file, dir(manim))), file=sys.stderr)
        leave(1)


def run_lint(path):
    issues = lint_file(path)
    for line, message in issues:
        print(f"{os.path.basename(path)}:{line}: {message}")
    if not issues:
        print("no findings")
    return 1 if issues else 0


def main(argv):
    if argv[:1] == ["render"]:
        run_render(argv[1:])
        return 0
    if argv[:1] == ["lint"] and len(argv) == 2:
        return run_lint(argv[1])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):  # cp1252 pipes on Windows
        _stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main(sys.argv[1:]))
