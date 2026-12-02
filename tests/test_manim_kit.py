"""Stdlib-level tests — no manim needed. The render integration test lives in
test_render.py and skips itself when the tool venv has no manim."""

import json
import os
import subprocess
import sys

import pytest

import manim_kit as mk

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "manim_kit.py")


def run(*args, **kw):
    return subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True, **kw)


def test_advertise_is_fast_valid_json():
    out = run("--advertise", timeout=5)
    assert out.returncode == 0
    data = json.loads(out.stdout)
    assert data[0]["alias"] == "manim-kit"
    assert data[0]["skill_name"] == "manim-kit"
    assert data[0]["skill_status"] in {"absent", "current", "stale"}
    assert "CLI" in data[0]["tags"]


@pytest.mark.parametrize("raw,expected", [
    ("pythagoras", "Pythagoras"),
    ("my_cool-scene", "MyCoolScene"),
    ("dir/some_file.py", "SomeFile"),
    ("AlreadyCamel", "AlreadyCamel"),
    ("3d_plot", "Scene3dPlot"),
])
def test_class_name_derivation(raw, expected):
    assert mk._class_name_from(raw) == expected


@pytest.mark.parametrize("template", mk.TEMPLATES)
def test_templates_render_and_parse(template):
    src = mk.render_template(template, "Probe")
    assert "{{SCENE}}" not in src
    compile(src, f"{template}.py", "exec")  # syntactically valid


def test_scene_classes_ast(tmp_path):
    f = tmp_path / "s.py"
    f.write_text(
        "from manim import *\n"
        "class A(Scene):\n    pass\n"
        "class B(ThreeDScene):\n    pass\n"
        "class Helper:\n    pass\n"
        "class C(manim.MovingCameraScene):\n    pass\n"
    )
    assert mk.scene_classes(str(f)) == ["A", "B", "C"]


def test_new_writes_file_and_refuses_overwrite(tmp_path):
    out = run("new", "wave_demo", "--template", "graph", "--dir", str(tmp_path))
    assert out.returncode == 0, out.stderr
    target = tmp_path / "wave_demo.py"
    assert target.is_file()
    assert "class WaveDemo(Scene)" in target.read_text()
    assert "Run: manim-kit render" in out.stdout
    again = run("new", "wave_demo", "--dir", str(tmp_path))
    assert again.returncode != 0
    assert run("new", "wave_demo", "--dir", str(tmp_path), "--force").returncode == 0


def test_list_command(tmp_path):
    run("new", "two", "--dir", str(tmp_path))
    out = run("list", str(tmp_path / "two.py"))
    assert out.stdout.split() == ["Two"]


def test_render_refuses_ambiguous_scene(tmp_path, monkeypatch):
    f = tmp_path / "multi.py"
    f.write_text("from manim import *\nclass A(Scene): pass\nclass B(Scene): pass\n")
    monkeypatch.setattr(mk, "_manim_version", lambda: "0.0-test")
    with pytest.raises(SystemExit):
        mk.main(["render", str(f)])
    with pytest.raises(SystemExit):
        mk.main(["render", str(f), "Nope"])


def test_render_dry_run_builds_manim_command(tmp_path, monkeypatch, capsys):
    f = tmp_path / "one.py"
    f.write_text("from manim import *\nclass Only(Scene): pass\n")
    monkeypatch.setattr(mk, "_manim_version", lambda: "0.0-test")
    rc = mk.main(["render", str(f), "-q", "h", "--format", "gif", "-s", "--dry-run",
                  "--", "--disable_caching"])
    assert rc == 0
    # The manim command is the first line; the voice environment follows it.
    cmd = capsys.readouterr().out.strip().splitlines()[0].split()
    assert cmd[1:3] == [mk.CHECK_SCRIPT, "render"]
    assert cmd[cmd.index("-q") + 1] == "h"
    assert "--format" in cmd and "gif" in cmd and "-s" in cmd
    assert "--disable_caching" in cmd
    assert cmd[-2:] == [str(f), "Only"]  # single scene auto-selected


def test_media_dir_override_resolves_relative_to_scene_dir(tmp_path):
    scene_dir = str(tmp_path)
    assert mk._media_dir_override(scene_dir, []) is None
    assert mk._media_dir_override(scene_dir, ["--media_dir", "out"]) == os.path.join(scene_dir, "out")
    assert mk._media_dir_override(scene_dir, ["--media_dir=/abs/out"]) == "/abs/out"
    # A later occurrence wins, matching argparse.
    assert mk._media_dir_override(scene_dir, ["--media_dir", "a", "--media_dir", "b"]) == os.path.join(scene_dir, "b")


def test_media_outputs_follows_media_dir_override(tmp_path):
    scene_dir = tmp_path / "scene"
    scene_dir.mkdir()
    external = tmp_path / "external"
    video_dir = external / "videos" / "probe" / "480p15"
    video_dir.mkdir(parents=True)
    mp4 = video_dir / "Probe.mp4"
    mp4.write_bytes(b"fake")

    assert mk._media_outputs(str(scene_dir), "probe", since=0) == []  # not under scene_dir/media
    found = mk._media_outputs(str(scene_dir), "probe", since=0, media_dir=str(external))
    assert found == [str(mp4)]
    assert mk._newest_output(str(scene_dir), "probe", media_dir=str(external)) == str(mp4)


def test_skill_install_uninstall_roundtrip(tmp_path, monkeypatch):
    skill_dir = tmp_path / "skills" / "manim-kit"
    monkeypatch.setattr(mk, "SKILL_DIR", str(skill_dir))
    monkeypatch.setattr(mk, "SKILL_FILE", str(skill_dir / "SKILL.md"))
    assert mk._skill_status() == "absent"
    mk._install_skill()
    assert mk._skill_status() == "current"
    (skill_dir / "SKILL.md").write_text("old")
    assert mk._skill_status() == "stale"
    mk._install_skill()
    assert (skill_dir / "SKILL.md").read_text() == mk.SKILL_MD_CONTENT
    mk._uninstall_skill()
    assert mk._skill_status() == "absent"
    assert not skill_dir.exists()


def test_skill_frontmatter():
    head = mk.SKILL_MD_CONTENT.splitlines()[:3]
    assert head[0] == "---"
    assert head[1] == "name: manim-kit"
    assert head[2].startswith("description: ")


# --- music -------------------------------------------------------------------------

def test_music_manifest_entries_are_complete():
    tracks = mk.music_manifest()
    assert tracks, "music.json has no tracks"
    ids = [t["id"] for t in tracks]
    assert len(ids) == len(set(ids))
    for t in tracks:
        for key in ("id", "title", "artist", "licence", "credit", "url", "sha256"):
            assert t.get(key), f"{t.get('id')} missing {key}"
        assert len(t["sha256"]) == 64
        assert t["url"].startswith("https://")
        assert t["licence"] in t["credit"]


def test_fetch_track_verifies_and_is_idempotent(tmp_path, monkeypatch):
    import hashlib
    src = tmp_path / "tone.mp3"
    src.write_bytes(b"not really an mp3")
    cache = tmp_path / "cache"
    monkeypatch.setattr(mk, "MUSIC_DIR", str(cache))
    entry = {"id": "probe", "title": "Probe", "url": src.as_uri(),
             "sha256": hashlib.sha256(src.read_bytes()).hexdigest()}

    path = mk.fetch_track(entry)
    assert os.path.isfile(path)
    mtime = os.path.getmtime(path)
    assert mk.fetch_track(entry) == path and os.path.getmtime(path) == mtime  # no re-download

    bad = {**entry, "id": "bad", "sha256": "0" * 64}
    with pytest.raises(RuntimeError, match="checksum mismatch"):
        mk.fetch_track(bad)
    assert not list(cache.glob("bad*"))  # nothing half-written left behind


def test_resolve_track_rejects_unknown_id(tmp_path, monkeypatch):
    monkeypatch.setattr(mk, "MUSIC_DIR", str(tmp_path / "empty"))
    with pytest.raises(RuntimeError, match="unknown track"):
        mk.resolve_track("no-such-track")


def test_mux_command_fades_and_lowers_volume():
    cmd = mk.mux_command("in.mp4", "t.mp3", "out.mp4", duration=30.0, gain=0.12, fade=2.0)
    filters = cmd[cmd.index("-filter:a") + 1]
    assert "afade=t=in:st=0:d=2" in filters
    assert "afade=t=out:st=28.000:d=2" in filters
    assert "volume=0.12" in filters
    assert cmd[cmd.index("-c:v") + 1] == "copy"      # video is never re-encoded
    assert "-shortest" in cmd and "-stream_loop" in cmd


def test_render_dry_run_prints_ffmpeg_line(tmp_path, monkeypatch, capsys):
    f = tmp_path / "one.py"
    f.write_text("from manim import *\nclass Only(Scene): pass\n")
    monkeypatch.setattr(mk, "_manim_version", lambda: "0.0-test")
    monkeypatch.setattr(mk, "resolve_track", lambda tid: ("/tmp/t.mp3", "Credit line"))
    assert mk.main(["render", str(f), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "ffmpeg" in out and "afade" in out and "volume=0.12" in out


def test_render_no_music_dry_run(tmp_path, monkeypatch, capsys):
    f = tmp_path / "one.py"
    f.write_text("from manim import *\nclass Only(Scene): pass\n")
    monkeypatch.setattr(mk, "_manim_version", lambda: "0.0-test")
    assert mk.main(["render", str(f), "--dry-run", "--no-music"]) == 0
    out = capsys.readouterr().out
    assert "ffmpeg" not in out


def test_music_is_ignored_for_last_frame(tmp_path, monkeypatch, capsys):
    f = tmp_path / "one.py"
    f.write_text("from manim import *\nclass Only(Scene): pass\n")
    monkeypatch.setattr(mk, "_manim_version", lambda: "0.0-test")
    assert mk.main(["render", str(f), "--dry-run", "-s"]) == 0
    out = capsys.readouterr().out
    assert "ffmpeg" not in out


def test_music_list_and_add(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(mk, "MUSIC_DIR", str(tmp_path / "cache"))
    assert mk.main(["music", "list"]) == 0
    listing = capsys.readouterr().out
    assert "not fetched" in listing and "cached" not in listing.replace("not fetched", "")

    own = tmp_path / "mine.mp3"
    own.write_bytes(b"x")
    assert mk.main(["music", "add", str(own)]) == 0
    assert mk.main(["music", "list"]) == 0
    assert "your own file" in capsys.readouterr().out


# --- narration ---------------------------------------------------------------------

def test_narrated_template_is_in_the_list_and_compiles():
    assert "narrated" in mk.TEMPLATES
    src = mk.render_template("narrated", "Probe")
    assert "{{SCENE}}" not in src
    assert "class Probe(VoiceoverScene)" in src
    assert "default_service()" in src
    assert "wait_until_bookmark" in src and "bookmark mark=" in src
    compile(src, "narrated.py", "exec")


def test_voice_manifest_default_is_curated():
    manifest = mk.voice_manifest()
    assert manifest, "voice.json is missing"
    specs = [v["spec"] for v in mk.curated_voices()]
    assert manifest["default"] in specs
    assert len(specs) == len(set(specs))
    for entry in mk.curated_voices():
        assert entry["spec"].split(":")[0] in manifest["backends"]
        assert entry["lang"] and entry["note"]


def test_voice_default_prefers_the_environment(monkeypatch):
    monkeypatch.delenv("MANIM_KIT_VOICE", raising=False)
    assert mk.voice_default() == mk.voice_manifest()["default"]
    monkeypatch.setenv("MANIM_KIT_VOICE", "phonon:Trevor")
    assert mk.voice_default() == "phonon:Trevor"


def test_expand_spec_maps_a_language_code():
    assert mk.expand_spec("de") == "gemini-flash-tts:Aoede:de"
    assert mk.expand_spec("en") == "gemini-flash-tts:Aoede"
    assert mk.expand_spec("phonon:Trevor") == "phonon:Trevor"


def test_expand_spec_maps_an_old_kokoro_spec():
    assert mk.expand_spec("kokoro-v1:af_heart") == "phonon:Hadley"
    assert mk.expand_spec("kokoro-v1:bm_george") == "phonon:Edwin"
    assert not mk._valid_spec(mk.expand_spec("kokoro-v1:no_such_voice"))


@pytest.mark.parametrize("spec,ok", [
    ("phonon:Harper", True),
    ("phonon:Annika:de", True),
    ("gemini-flash-tts:Aoede:de", True),
    ("piper:thorsten", False),
    ("phonon", False),
    ("phonon:", False),
    ("phonon:Nobody", False),
    ("phonon:Harper:fr", False),
    ("kokoro-v1:af_sarah", False),   # only valid after expand_spec
])
def test_valid_spec(spec, ok):
    assert mk._valid_spec(spec) is ok


# --- mux with and without a voice track --------------------------------------------

def test_mux_command_without_voice_is_unchanged():
    """A silent render must still get exactly the old, simple command."""
    cmd = mk.mux_command("in.mp4", "t.mp3", "out.mp4", duration=30.0, voice=False)
    assert "-filter_complex" not in cmd
    assert cmd[cmd.index("-filter:a") + 1].endswith("volume=0.12")
    assert cmd[cmd.index("-map") + 1] == "0:v"
    assert "1:a" in cmd                       # the music replaces the audio track
    assert "sidechaincompress" not in " ".join(cmd)


def test_mux_command_with_voice_ducks_the_bed():
    cmd = mk.mux_command("in.mp4", "t.mp3", "out.mp4", duration=30.0, voice=True, duck=True)
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert "volume=0.12" in graph
    assert "afade=t=in:st=0:d=2" in graph and "afade=t=out:st=28.000:d=2" in graph
    assert f"sidechaincompress=threshold={mk.DUCK_THRESHOLD:g}:ratio={mk.DUCK_RATIO:g}" in graph
    assert f"attack={mk.DUCK_ATTACK_MS:g}:release={mk.DUCK_RELEASE_MS:g}" in graph
    assert "[0:a]apad=whole_dur=30.000[voice]" in graph  # voice lasts as long as the video
    assert "[voice]asplit=2[vkey][vout]" in graph        # voice keys the compressor
    assert "amix=inputs=2:duration=first:normalize=0" in graph
    assert cmd[cmd.index("-map") + 1] == "0:v"
    assert "[mix]" in cmd
    assert cmd[cmd.index("-c:v") + 1] == "copy"          # still no re-encode
    assert "-shortest" in cmd and "-stream_loop" in cmd


def test_mux_command_with_voice_and_no_ducking_is_a_flat_bed():
    cmd = mk.mux_command("in.mp4", "t.mp3", "out.mp4", duration=30.0, voice=True, duck=False)
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert "sidechaincompress" not in graph
    assert "asplit" not in graph
    assert "[0:a]apad=whole_dur=30.000[voice]" in graph
    assert "volume=0.12" in graph
    assert "amix=inputs=2:duration=first:normalize=0" in graph   # both tracks still mixed


def test_render_dry_run_reports_the_voice_environment(tmp_path, monkeypatch, capsys):
    f = tmp_path / "one.py"
    f.write_text("from manim import *\nclass Only(VoiceoverScene): pass\n")
    monkeypatch.setattr(mk, "_manim_version", lambda: "0.0-test")
    monkeypatch.setattr(mk, "resolve_track", lambda tid: ("/tmp/t.mp3", "Credit line"))
    monkeypatch.delenv("MANIM_KIT_VOICE", raising=False)
    assert mk.main(["render", str(f), "--dry-run", "--voice", "kokoro-v1:af_heart", "--srt"]) == 0
    out = capsys.readouterr().out

    assert "MANIM_KIT_VOICE=phonon:Hadley" in out   # an old spec is exported already mapped
    assert "MANIM_KIT_SRT=1" in out
    assert f"PYTHONPATH={mk.SCRIPT_DIR}" in out    # so `import manim_kit_voice` resolves
    assert "sidechaincompress" in out             # a narrated render ducks the bed


def test_render_dry_run_no_ducking(tmp_path, monkeypatch, capsys):
    f = tmp_path / "one.py"
    f.write_text("from manim import *\nclass Only(VoiceoverScene): pass\n")
    monkeypatch.setattr(mk, "_manim_version", lambda: "0.0-test")
    monkeypatch.setattr(mk, "resolve_track", lambda tid: ("/tmp/t.mp3", "Credit line"))
    assert mk.main(["render", str(f), "--dry-run", "--voice", "phonon:Harper",
                    "--no-ducking"]) == 0
    out = capsys.readouterr().out
    assert "sidechaincompress" not in out
    assert "amix=inputs=2" in out


def _keyless(monkeypatch):
    import manim_kit_voice
    monkeypatch.setattr(manim_kit_voice, "gemini_key", lambda: None)


def test_keyless_fallback_is_for_the_default_chain_only(monkeypatch):
    _keyless(monkeypatch)
    assert mk.keyless_fallback("", "gemini-flash-tts:Aoede:de") == "phonon:Annika:de"
    assert mk.keyless_fallback("en", "gemini-flash-tts:Aoede") == "phonon:Harper"
    assert mk.keyless_fallback("gemini-flash-tts:Puck", "gemini-flash-tts:Puck") is None
    assert mk.keyless_fallback("", "phonon:Harper") is None
    import manim_kit_voice
    monkeypatch.setattr(manim_kit_voice, "gemini_key", lambda: "k")
    assert mk.keyless_fallback("", "gemini-flash-tts:Aoede:de") is None


def test_render_dry_run_exports_the_fallback_for_a_language_code(tmp_path, monkeypatch, capsys):
    f = tmp_path / "one.py"
    f.write_text("from manim import *\nclass Only(VoiceoverScene): pass\n")
    monkeypatch.setattr(mk, "_manim_version", lambda: "0.0-test")
    monkeypatch.delenv("MANIM_KIT_VOICE", raising=False)
    _keyless(monkeypatch)
    assert mk.main(["render", str(f), "--dry-run", "--no-music", "--voice", "en"]) == 0
    assert "MANIM_KIT_VOICE=phonon:Harper" in capsys.readouterr().out
    # A Gemini voice named in full is exported as it is; the venv raises without a key.
    assert mk.main(["render", str(f), "--dry-run", "--no-music",
                    "--voice", "gemini-flash-tts:Puck"]) == 0
    assert "MANIM_KIT_VOICE=gemini-flash-tts:Puck" in capsys.readouterr().out


def _fake_narrated_render(tmp_path, monkeypatch):
    f = tmp_path / "one.py"
    f.write_text("from manim import *\nclass Only(VoiceoverScene): pass\n")
    monkeypatch.setattr(mk, "_manim_version", lambda: "0.0-test")
    monkeypatch.setattr(mk.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 0))
    monkeypatch.setattr(mk, "_media_outputs", lambda *a, **k: [str(tmp_path / "Only.mp4")])
    monkeypatch.setattr(mk, "has_audio_stream", lambda p: True)
    monkeypatch.delenv("MANIM_KIT_VOICE", raising=False)
    return str(f)


def test_render_summary_credits_phonon_when_the_default_fell_back(tmp_path, monkeypatch, capsys):
    scene = _fake_narrated_render(tmp_path, monkeypatch)
    _keyless(monkeypatch)
    assert mk.main(["render", scene, "--no-music"]) == 0
    out = capsys.readouterr().out
    assert "Voice: phonon:Annika:de" in out
    assert "Phonon by Gradium, CC BY-NC 4.0" in out
    assert "Gemini TTS, paid" not in out


def test_render_summary_names_gemini_when_a_key_exists(tmp_path, monkeypatch, capsys):
    scene = _fake_narrated_render(tmp_path, monkeypatch)
    import manim_kit_voice
    monkeypatch.setattr(manim_kit_voice, "gemini_key", lambda: "k")
    assert mk.main(["render", scene, "--no-music"]) == 0
    out = capsys.readouterr().out
    assert "Voice: gemini-flash-tts:Aoede:de (Gemini TTS, paid" in out
    assert "CC BY-NC" not in out


def test_voice_say_passes_the_fallback_for_the_default(tmp_path, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(mk, "_require_manim", lambda: None)
    monkeypatch.setattr(mk.subprocess, "run",
                        lambda cmd, **k: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0, "", ""))
    monkeypatch.delenv("MANIM_KIT_VOICE", raising=False)
    _keyless(monkeypatch)
    assert mk.main(["voice", "say", "hi", "--out", str(tmp_path / "a.mp3")]) == 0
    assert calls[-1][calls[-1].index("--voice") + 1] == "phonon:Annika:de"
    assert mk.main(["voice", "say", "hi", "--voice", "gemini-flash-tts:Puck",
                    "--out", str(tmp_path / "b.mp3")]) == 0
    assert calls[-1][calls[-1].index("--voice") + 1] == "gemini-flash-tts:Puck"


def test_voice_list_names_the_fallback_without_a_key(monkeypatch, capsys):
    monkeypatch.setattr(mk, "_voice_check", lambda: [])
    monkeypatch.delenv("MANIM_KIT_VOICE", raising=False)
    _keyless(monkeypatch)
    assert mk.main(["voice", "list"]) == 0
    assert "the default speaks as phonon:Annika:de" in capsys.readouterr().out


def test_render_rejects_an_unknown_voice_spec(tmp_path, monkeypatch):
    f = tmp_path / "one.py"
    f.write_text("from manim import *\nclass Only(Scene): pass\n")
    monkeypatch.setattr(mk, "_manim_version", lambda: "0.0-test")
    with pytest.raises(SystemExit):
        mk.main(["render", str(f), "--dry-run", "--voice", "piper:thorsten"])


def test_voice_list_marks_the_default(monkeypatch, capsys):
    monkeypatch.setattr(mk, "_voice_check", lambda: [])
    monkeypatch.delenv("MANIM_KIT_VOICE", raising=False)
    assert mk.main(["voice", "list"]) == 0
    out = capsys.readouterr().out
    default = mk.voice_manifest()["default"]
    assert f" * {default}" in out
    for entry in mk.curated_voices():
        assert entry["spec"] in out
    assert f"Default: {default}" in out
