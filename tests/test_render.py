"""Integration: really render the basic template at -q l inside the tool venv."""

import json
import os
import shutil
import subprocess
import sys

import numpy as np
import pytest

import manim_kit as mk

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "manim_kit.py")

pytestmark = pytest.mark.skipif(
    mk._manim_version() is None, reason="manim not installed in .venv (run: manim-kit setup)"
)


def test_render_basic_template_low_quality(tmp_path):
    subprocess.run([sys.executable, SCRIPT, "new", "smoke", "--dir", str(tmp_path)], check=True)
    out = subprocess.run(
        [sys.executable, SCRIPT, "render", str(tmp_path / "smoke.py"), "-q", "l"],
        capture_output=True, text=True, timeout=600,
    )
    assert out.returncode == 0, out.stderr[-2000:]
    mp4 = tmp_path / "media" / "videos" / "smoke" / "480p15" / "Smoke.mp4"
    assert mp4.is_file(), out.stdout
    assert str(mp4) in out.stdout


def test_sim_template_takes_label_and_readout_from_the_data(tmp_path):
    scene = mk.render_template("sim", "Probe")
    (tmp_path / "probe.py").write_text(scene)
    code = (
        "import sys, numpy as np\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "import probe\n"
        "base = dict(t=np.linspace(0, 0.004, 5), u=np.zeros((5, 4, 4)), t_slow=[0.001, 0.002],\n"
        "            curve_t=np.linspace(0, 0.004, 9), curve_y=np.ones(9))\n"
        "named = probe.Run(dict(base, curve_label=np.array('mean concentration')))\n"
        "plain = probe.Run(base)\n"
        "blank = probe.Run(dict(base, curve_label=np.array('   ')))\n"
        "toy = probe.Run(probe.wave(1.0, steps=20))\n"
        "print(named.curve_label, plain.curve_label, blank.curve_label, toy.curve_label, named.decimals, toy.decimals, sep='|')\n"
    )
    out = subprocess.run([mk.VENV_PYTHON, "-c", code, str(tmp_path)], capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.strip().splitlines()[-1] == "mean concentration|curve|curve|probe behind the slits|4|1"


def test_sim_template_decodes_a_label_saved_as_bytes_and_ignores_none(tmp_path):
    scene = mk.render_template("sim", "Probe")
    (tmp_path / "probe.py").write_text(scene)
    code = (
        "import sys, numpy as np\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "import probe\n"
        "def run(end, **extra):\n"
        "    return probe.Run(dict(t=np.linspace(0, end, 5), u=np.zeros((5, 4, 4)),\n"
        "                          t_slow=[end / 4, end / 2], curve_t=np.linspace(0, end, 9),\n"
        "                          curve_y=np.ones(9), **extra))\n"
        "a = run(1e-6, curve_label=np.array(b'probe'), t_unit=np.array(b's'))\n"
        "b = run(1.0, curve_label=None)\n"
        "c = run(1.0, curve_label=[b'listed'])\n"
        "print(a.curve_label, a.t_name, b.curve_label, c.curve_label, sep='|')\n"
    )
    out = subprocess.run([mk.VENV_PYTHON, "-c", code, str(tmp_path)], capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.strip().splitlines()[-1] == "probe|t [\u00b5s]|curve|listed"


def test_sim_template_scales_short_runs_and_reads_a_one_entry_label(tmp_path):
    scene = mk.render_template("sim", "Probe")
    (tmp_path / "probe.py").write_text(scene)
    code = (
        "import sys, numpy as np\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "import probe\n"
        "def run(end, **extra):\n"
        "    return probe.Run(dict(t=np.linspace(0, end, 5), u=np.zeros((5, 4, 4)),\n"
        "                          t_slow=[end / 4, end / 2], curve_t=np.linspace(0, end, 9),\n"
        "                          curve_y=np.ones(9), **extra))\n"
        "a, b, c = run(5e-8), run(1e-6, t_unit=np.array('s')), run(2e-3)\n"
        "print(a.knots[-1], a.t_name, b.knots[-1], b.t_name, a.curve_t[-1], c.knots[-1], c.t_name, a.decimals,\n"
        "      run(1.0, curve_label=['listed label']).curve_label, run(1.0, curve_label=[]).curve_label, sep='|')\n"
    )
    out = subprocess.run([mk.VENV_PYTHON, "-c", code, str(tmp_path)], capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    line = out.stdout.strip().splitlines()[-1].split("|")
    assert float(line[0]) == pytest.approx(50.0) and line[1] == "t [x1e-9]"
    assert float(line[2]) == pytest.approx(1.0) and line[3] == "t [\u00b5s]"
    assert float(line[4]) == pytest.approx(50.0)
    assert float(line[5]) == pytest.approx(2e-3) and line[6] == "t" and line[7] == "1"     # 2 ms: not scaled
    assert line[8:] == ["listed label", "curve"]


def test_sim_template_scales_the_slow_motion_knots_too(tmp_path):
    scene = mk.render_template("sim", "Probe")
    (tmp_path / "probe.py").write_text(scene)
    code = (
        "import sys, numpy as np\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "import probe\n"
        "r = probe.Run(dict(t=np.linspace(0, 4e-8, 5), u=np.zeros((5, 4, 4)), t_slow=[1e-8, 2e-8],\n"
        "                   curve_t=np.linspace(0, 4e-8, 9), curve_y=np.ones(9)))\n"
        "print(*r.knots, sep='|')\n"
    )
    out = subprocess.run([mk.VENV_PYTHON, "-c", code, str(tmp_path)], capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    assert [float(x) for x in out.stdout.strip().splitlines()[-1].split("|")] == pytest.approx([0, 10, 20, 40])


def test_check_reports_layout_defects_and_writes_a_sheet(tmp_path):
    scene = tmp_path / "bad.py"
    scene.write_text(
        "from manim import *\n"
        "class Bad(Scene):\n"
        "    def construct(self):\n"
        "        a, b = Text('hello'), Text('world').shift(RIGHT * 0.3)\n"
        "        self.play(FadeIn(a), FadeIn(b), run_time=0.2)\n"
        "        self.play(FadeIn(Square().move_to(RIGHT * 7)), run_time=0.2)\n"
    )
    out = subprocess.run([sys.executable, SCRIPT, "render", str(scene), "-q", "l", "--check", "--no-music"],
                         capture_output=True, text=True, timeout=600)
    assert out.returncode == 0, out.stderr[-2000:]
    assert "[overlap]" in out.stdout and "(line 5)" in out.stdout
    assert "[offscreen] Square" in out.stdout
    assert (tmp_path / "media" / "checks" / "bad" / "Bad.png").is_file()


def test_failed_render_prints_the_short_error(tmp_path):
    scene = tmp_path / "boom.py"
    scene.write_text("from manim import *\nclass Boom(Scene):\n    def construct(self):\n"
                     "        self.play(ShowCreation(Circle()))\n")
    out = subprocess.run([sys.executable, SCRIPT, "render", str(scene), "-q", "l", "--no-music"],
                         capture_output=True, text=True, timeout=600)
    assert out.returncode == 1
    assert "boom.py:4: self.play(ShowCreation(Circle()))" in out.stderr
    assert "hint: use Create" in out.stderr


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_render_with_music_adds_an_audio_stream(tmp_path):
    """Render at -q l twice, once silent and once with a locally generated tone."""
    subprocess.run([sys.executable, SCRIPT, "new", "tune", "--dir", str(tmp_path)], check=True)
    scene = str(tmp_path / "tune.py")
    mp4 = tmp_path / "media" / "videos" / "tune" / "480p15" / "Tune.mp4"

    subprocess.run([sys.executable, SCRIPT, "render", scene, "-q", "l", "--no-music"], check=True, timeout=600)
    silent_duration = _duration(mp4)
    assert _codec_types(mp4) == ["video"]

    tone = tmp_path / "tone.mp3"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=220:duration=2",
                    str(tone)], check=True)
    env = {**os.environ, "HOME": str(tmp_path)}  # keep the real ~/.cache out of it
    subprocess.run([sys.executable, SCRIPT, "music", "add", str(tone), "--id", "tone"],
                   check=True, env=env)
    out = subprocess.run([sys.executable, SCRIPT, "render", scene, "-q", "l",
                          "--track", "tone"], capture_output=True, text=True, timeout=600, env=env)

    assert out.returncode == 0, out.stderr[-2000:]
    assert _codec_types(mp4) == ["video", "audio"]
    assert abs(_duration(mp4) - silent_duration) < 0.2  # the 2 s tone was looped, not truncated


def _ffprobe(path, *entries):
    out = subprocess.run(["ffprobe", "-v", "error", *entries, "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True)
    return out.stdout.split()


def _codec_types(path):
    return _ffprobe(path, "-show_entries", "stream=codec_type")


def _duration(path):
    return float(_ffprobe(path, "-show_entries", "format=duration")[0])


# The render test speaks with the free offline backend, never the paid default.
TEST_VOICE = "phonon:Harper"


def _voice_ready():
    """The venv reports Phonon usable: ptts and a model cached."""
    if mk._manim_version() is None:
        return False
    backend = TEST_VOICE.split(":")[0]
    return any(r["backend"] == backend and r["usable"] == "usable" for r in mk._voice_check())


@pytest.mark.skipif(not _voice_ready(),
                    reason="manim-voiceover, ptts or a Phonon model is missing "
                           "(run: manim-kit setup && manim-kit voice setup)")
@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_narrated_render_carries_voice_and_ducked_music(tmp_path):
    """A narrated scene renders, speaks, and keeps the music under the voice."""
    subprocess.run([sys.executable, SCRIPT, "new", "talk", "--template", "narrated",
                    "--dir", str(tmp_path)], check=True)
    scene = str(tmp_path / "talk.py")
    mp4 = tmp_path / "media" / "videos" / "talk" / "480p15" / "Talk.mp4"

    # Silent first: manim itself mixes the voice clips in, so even --no-music
    # leaves an audio stream. That file is the voice-only reference.
    out = subprocess.run([sys.executable, SCRIPT, "render", scene, "-q", "l", "--no-music",
                          "--voice", TEST_VOICE],
                         capture_output=True, text=True, timeout=1800)
    assert out.returncode == 0, out.stderr[-3000:]
    assert _codec_types(mp4) == ["video", "audio"]      # the narration is in there
    voice_only_lufs = _loudness(mp4)

    # The voiceover cache makes the second render cheap: same text, same clips.
    tone = tmp_path / "tone.mp3"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                    "sine=frequency=220:duration=2", str(tone)], check=True)
    env = {**os.environ, "HOME": str(tmp_path)}         # keep the real ~/.cache out of it
    subprocess.run([sys.executable, SCRIPT, "music", "add", str(tone), "--id", "tone"],
                   check=True, env=env)
    out = subprocess.run([sys.executable, SCRIPT, "render", scene, "-q", "l", "--track", "tone",
                          "--voice", TEST_VOICE],
                         capture_output=True, text=True, timeout=1800, env=env)
    assert out.returncode == 0, out.stderr[-3000:]

    assert _codec_types(mp4) == ["video", "audio"]      # one audio stream, not two
    # The bed sits ~18 dB below the voice and is ducked further while it speaks,
    # so mixing it in must not noticeably lift the integrated loudness.
    assert abs(_loudness(mp4) - voice_only_lufs) < 2.0


def _loudness(path):
    """Integrated loudness in LUFS, via ffmpeg's ebur128 filter."""
    out = subprocess.run(["ffmpeg", "-nostats", "-i", str(path), "-filter:a", "ebur128",
                          "-f", "null", "-"], capture_output=True, text=True, check=True)
    after_summary = out.stderr.split("Integrated loudness:")[-1]
    for line in after_summary.splitlines():
        if line.strip().startswith("I:"):
            return float(line.split()[1])
    raise AssertionError(f"no integrated loudness in ffmpeg output for {path}")


def test_sim_template_names_the_right_unit_of_a_short_run(tmp_path):
    scene = mk.render_template("sim", "Probe")
    (tmp_path / "probe.py").write_text(scene)
    code = (
        "import sys, numpy as np\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "import probe\n"
        "def run(end, unit=None):\n"
        "    extra = {} if unit is None else dict(t_unit=np.array(unit))\n"
        "    return probe.Run(dict(t=np.linspace(0, end, 5), u=np.zeros((5, 4, 4)),\n"
        "                          t_slow=[end / 4, end / 2], curve_t=np.linspace(0, end, 9),\n"
        "                          curve_y=np.ones(9), **extra))\n"
        "cases = [(5e-4, 'ms'), (5e-4, '\\u00b5s'), (5e-4, '\\u03bcs'), (5e-4, 'us'), (5e-4, 'ns'),\n"
        "         (5e-4, 'ps'), (5e-4, 'fs'), (5e-8, 'ms'), (5e-4, 'steps'), (5e-4, 'h'), (5e-4, 's'),\n"
        "         (5e-4, None), (2e-3, 'ms'), (2e-3, 'steps')]\n"
        "for end, unit in cases:\n"
        "    r = run(end, unit)\n"
        "    print(r.t_name, r.knots[-1], sep='|')\n"
    )
    out = subprocess.run([mk.VENV_PYTHON, "-c", code, str(tmp_path)], capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    got = [line.split("|") for line in out.stdout.strip().splitlines()[-14:]]
    names = [g[0] for g in got]
    assert names == [
        "t [ns]",              # 5e-4 ms = 500 ns
        "t [ps]",              # 5e-4 us = 500 ps (both micro signs and "us")
        "t [ps]",
        "t [ps]",
        "t [fs]",              # 5e-4 ns = 500 fs
        "t [x1e-6 ps]",        # 5e-4 ps would need atto: show the factor
        "t [x1e-6 fs]",
        "t [ps]",              # 5e-8 ms = 50 ps
        "t [x1e-6 steps]",
        "t [x1e-6 h]",
        "t [\u00b5s]",
        "t [x1e-6]",
        "t",
        "t",
    ]
    assert [float(g[1]) for g in got[:5]] == pytest.approx([500.0, 500.0, 500.0, 500.0, 500.0])
    assert float(got[7][1]) == pytest.approx(50.0)
    assert float(got[12][1]) == pytest.approx(2e-3) and float(got[13][1]) == pytest.approx(2e-3)


READOUT_LAYOUT = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
import probe
from manim import *
from manim.animation.animation import prepare_animation

rows = []


def play(self, *anims, **kw):
    if isinstance(anims[0], FadeOut):
        return
    a = prepare_animation(anims[0])
    a.begin()
    for alpha in (0.0, 0.5, 1.0):
        a.interpolate(alpha)
        self.update_mobjects(0)
        for i in range(len(self.mobjects) // 6):     # img, label, ax, tag, curve, readout
            ax, tag, readout = self.mobjects[6 * i + 2], self.mobjects[6 * i + 3], self.mobjects[6 * i + 5]
            img = self.mobjects[6 * i]
            ref = Text(tag.text, font_size=18)
            rows.append(dict(right=float(readout.get_right()[0] - ax.get_right()[0]),
                             gap=float(max(readout.get_left()[0] - tag.get_right()[0],
                                           tag.get_bottom()[1] - readout.get_top()[1])),
                             tag_left=float(tag.get_left()[0] - ax.get_left()[0]),
                             tag_right=float(ax.get_right()[0] - tag.get_right()[0]),
                             tag_size=float(tag.height / ref.height),
                             tag_upright=bool(tag[0].get_center()[0] < tag[-1].get_center()[0]),
                             off_image=float(readout.get_left()[0] - img.get_right()[0]),
                             above=float(readout.get_bottom()[1] - ax.get_top()[1])))
    a.finish()


Scene.play = play
probe.Probe().construct()
print(json.dumps(rows))
'''


def _readout_rows(tmp_path, runs, shape=(6, 10)):
    (tmp_path / "probe.py").write_text(mk.render_template("sim", "Probe"))
    (tmp_path / "layout.py").write_text(READOUT_LAYOUT)
    data = tmp_path / "data"
    data.mkdir()
    for name, end, extra in runs:
        np.savez(data / f"{name}.npz", t=np.linspace(0, end, 9), u=np.zeros((9, *shape), np.float32),
                 t_slow=[end / 4, end / 2], curve_t=np.linspace(0, end, 50),
                 curve_y=np.sin(np.linspace(0, 9, 50)), **extra)
    env = dict(os.environ, SIM_DATA=str(data), OMP_NUM_THREADS="2")
    low = ["nice", "-n", "19"] if shutil.which("nice") else []
    out = subprocess.run([*low, mk.VENV_PYTHON, str(tmp_path / "layout.py"), str(tmp_path)],
                         capture_output=True, text=True, timeout=600, env=env)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("runs", [
    [("a", 0.9, {}), ("b", 12.0, {})],
    [("a", 1.23e-15, {}), ("b", 5e-16, {})],
    [("a", 1.23e-6, dict(t_unit=np.array("s"))), ("b", 123.0, {})],
    [("a", 0.9, dict(curve_label=np.array("mean tracer concentration behind the second slit of "
                                          "the double slit wall, averaged over the whole run"))),
     ("b", 1.23e-15, dict(curve_label=np.array("long label " * 12)))],
], ids=["normal", "x1e-15", "us", "long-label"])
def test_sim_template_readout_ends_at_the_right_of_the_plot_and_clears_the_labels(tmp_path, runs):
    _check_readout(_readout_rows(tmp_path, runs), len(runs), 0.0)


PROBE = np.array("probe behind the slits")


@pytest.mark.parametrize("runs, shape", [
    ([("a", 5e-4, dict(t_unit=np.array("steps")))], (120, 200)),
    ([("a", 5e-8, dict(curve_label=np.array("probe")))], (120, 200)),
    ([("a", 5e-8, dict(curve_label=PROBE, t_unit=np.array("s")))], (120, 200)),
    ([("a", 120.0, dict(curve_label=PROBE))], (120, 200)),
    ([("a", 1.23e-15, dict(curve_label=PROBE)), ("b", 5e-16, {})], (100, 380)),
], ids=["steps", "probe", "s", "unscaled", "wide-field"])
def test_sim_template_narrow_plot_keeps_the_label_readable_and_the_readout_off_the_image(
        tmp_path, runs, shape):
    _check_readout(_readout_rows(tmp_path, runs, shape), len(runs), 0.5)


def _check_readout(rows, n_runs, min_size):
    assert len(rows) >= 9 * n_runs       # three alphas in each of the film's plays
    for r in rows:
        assert r["right"] == pytest.approx(0.0, abs=1e-3)     # right edge on ax.get_right()
        assert r["gap"] > 0.1                                 # clear of the curve label
        assert r["tag_left"] >= -1e-3                         # the label stays inside the plot
        assert r["above"] > 0                                 # above the axes
        assert r["tag_right"] >= -1e-3                        # and not wider than it
        assert r["tag_upright"] and r["tag_size"] >= min_size   # not flipped, not shrunk away
        assert r["off_image"] > 0                             # the readout stays off the image
